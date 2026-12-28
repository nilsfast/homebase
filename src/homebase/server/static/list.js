// List pages: the filter bar, moving between cells, deleting a row, "Recently deleted".
// askForGood is also used by static/settings.js.
import { actions, api, copy, count, deleteWithUndo, documentsChanged, getSchema, h, navigate, pickColumns, pickFilter, pickFilterValue, refreshPage, toast } from "./app.js";

/* ── Filter bar: the state is the address, so Back works ── */

/** After the next page swap, put the focus on the element with this id. */
function focusAfterSwap(id) {
    document.addEventListener("htmx:afterSettle", () => document.getElementById(id)?.focus({ preventScroll: true }), { once: true });
}

function show(changes, focus) {
    const params = new URLSearchParams(location.search);
    for (const [name, value] of Object.entries(changes)) {
        if (value === "" || value == null) params.delete(name);
        else params.set(name, value);
    }
    params.delete("offset");
    if (!params.get("q")) params.delete("q");
    const query = params.toString();
    focusAfterSwap(focus);
    navigate(location.pathname + (query ? `?${query}` : ""));
}

const entityOf = async (el) => (await getSchema()).entities[el.closest("[data-kind]").dataset.kind];
const withEntity = (run) => (el) => entityOf(el).then((entity) => run(el, entity)).catch((error) => toast(error.message));

Object.assign(actions, {
    "add-filter": withEntity((el, entity) => pickFilter(entity, (name, value) => show({ [name]: value }, `chip-${name}`), el.dataset.taken.split(",").filter(Boolean))),
    "filter-value": withEntity((el, entity) => pickFilterValue(entity, el.dataset.name, (value) => show({ [el.dataset.name]: value }, el.id))),
    columns: withEntity((el, entity) => pickColumns(entity, el.dataset.columns.split(","), (columns) => show({ _show: columns.join(",") }, el.id))),
    "copy-table": (el) => copy(el.dataset.line, "Copied. Paste it into a document"),
    pin: async (el) => {
        const { url } = el.dataset;
        try {
            await api(url, { method: "PUT", body: { pinned: el.getAttribute("aria-pressed") !== "true" } });
        } catch (error) { return toast(error.message); }
        documentsChanged();
        await refreshPage();
        document.querySelector(`.row-pin[data-url="${CSS.escape(url)}"]`)?.focus();
    },
    "delete-row": (el) => {
        const row = el.closest("tr, li");
        const at = [...row.parentElement.children].indexOf(row);
        deleteWithUndo(el.dataset.url, el.dataset.name, async () => {
            await refreshPage();
            const buttons = document.querySelectorAll("#main-content .row-delete");
            (buttons[Math.min(at, buttons.length - 1)] || document.querySelector("#main-content .btn"))?.focus();
        });
    },
});

// Sort headings, × and the toggle are links; the focus stays in the bar.
document.addEventListener("click", (e) => {
    const link = e.target.closest?.("a[data-focus]");
    if (link && !e.ctrlKey && !e.metaKey && !e.shiftKey) focusAfterSwap(link.dataset.focus);
}, true);

/* ── Cells, like a spreadsheet ───────────── */

const STEPS = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };

document.addEventListener("keydown", (e) => {
    const step = STEPS[e.key];
    if (!step || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.target.matches("input, textarea, select, [contenteditable]")) return;
    const td = e.target.closest(".list-table td");
    if (!td) return;
    e.preventDefault();
    // Enter was pressed and the cell is still opening: do not walk away under it.
    if (td.querySelector("hb-field")?.editing) return;
    let row = td.parentElement;
    let at = td.cellIndex;
    if (step[0]) row = step[0] > 0 ? row.nextElementSibling : row.previousElementSibling;
    else at += step[1];
    row?.cells[at]?.querySelector("[data-cell]")?.focus();
});

// A cell keeps its width while its input is open, so the table does not jump.
document.addEventListener("focusin", (e) => {
    if (e.target.matches?.(".list-table hb-field") && !e.target.editing) e.target.style.width = `${e.target.offsetWidth}px`;
});
document.addEventListener("focusout", (e) => {
    const cell = e.target.closest?.(".list-table hb-field");
    if (cell && !cell.editing && !cell.contains(e.relatedTarget)) cell.style.width = "";
});

// The saved value may not match the filter any more: say so and keep the keyboard in the table.
document.addEventListener("hb:saving", (e) => {
    const td = e.target.closest(".list-table td");
    if (!td) return;
    const row = td.parentElement;
    const { row: id, rowName } = row.dataset;
    const at = [...row.parentElement.children].indexOf(row);
    const label = td.closest("table").tHead.rows[0].cells[td.cellIndex].textContent.trim();
    const column = td.cellIndex;
    e.detail.message = () => {
        if (document.querySelector(`.list-table tr[data-row="${id}"]`)) return "";
        if (document.activeElement === document.body) {
            const rows = document.querySelectorAll(".list-table tbody tr");
            const next = rows[Math.min(at, rows.length - 1)]?.cells[column]?.querySelector("[data-cell]");
            (next || document.getElementById("add-filter"))?.focus();
        }
        return `${rowName}: ${label} saved. It no longer matches the filter`;
    };
});

/* ── Documents: filter as you type ───────── */

function filterDocuments() {
    const input = document.getElementById("doc-filter");
    if (!input) return;
    const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
    for (const row of document.querySelectorAll(".doc-row")) {
        const text = row.textContent.toLowerCase();
        row.hidden = !words.every((word) => text.includes(word));
    }
}
document.addEventListener("input", (e) => { if (e.target.id === "doc-filter") filterDocuments(); });
document.addEventListener("hb:refreshed", filterDocuments);

/* ── Recently deleted ────────────────────── */

/** Show the page again and put the focus where the row at `at` was. */
async function afterRemoval(at) {
    await refreshPage();
    const rows = document.querySelectorAll(".deleted-row");
    const next = rows[Math.min(at, rows.length - 1)]?.querySelector("button");
    (next || document.getElementById("main-content")).focus();
}
const rowIndex = (el) => [...document.querySelectorAll(".deleted-row")].indexOf(el.closest(".deleted-row"));

/** The one question in the app: this cannot be undone. The safe answer has the focus. */
export function askForGood(title, text, yes, label = "Delete for good") {
    const before = document.activeElement;
    const dialog = h("dialog", { class: "picker confirm", "aria-label": title },
        h("form", { method: "dialog" },
            h("h2", {}, title),
            h("p", {}, text),
            h("div", { class: "confirm-actions" },
                h("button", { class: "btn", autofocus: true }, "Keep"),
                h("button", { class: "btn btn-danger", value: "yes" }, label))));
    dialog.addEventListener("close", () => {
        dialog.remove();
        before?.isConnected && before.focus({ preventScroll: true });
        if (dialog.returnValue === "yes") yes();
    });
    document.body.append(dialog);
    dialog.showModal();
}

async function purge(url, at, message) {
    try {
        const { purged } = await api(url, { method: "DELETE" });
        count("_trash", -purged);
        toast(message);
    } catch (error) { toast(`Not deleted: ${error.message}`); }
    await afterRemoval(at);
}

Object.assign(actions, {
    restore: async (el) => {
        const { url, name, kind, open } = el.dataset;
        const at = rowIndex(el);
        if (el.disabled) return;
        el.disabled = true;
        try {
            await api(`${url}/restore`, { method: "POST" });
            count(kind, 1);
            count("_trash", -1);
            documentsChanged();
            toast(`${name} restored`, () => navigate(open), "Open");
        } catch (error) { toast(`Not restored: ${error.message}`); }
        await afterRemoval(at);
    },
    purge: (el) => {
        const { url, name, type } = el.dataset;
        const at = rowIndex(el);
        askForGood(`Delete ${name} for good?`, `The ${type} “${name}” is removed from Recently deleted. This cannot be undone. Checkpoints and backups made earlier still contain it.`,
            () => purge(url, at, `${name} deleted for good`));
    },
    "empty-trash": (el) => {
        const names = [...document.querySelectorAll(".deleted-row .doc-row-title")].map((n) => n.textContent);
        const lost = names.slice(0, 6).join(", ") + (names.length > 6 ? ` and ${names.length - 6} more` : "");
        const things = names.length === 1 ? "1 thing" : `${names.length} things`;
        askForGood(`Delete ${things} for good?`, `${lost}. This cannot be undone. Checkpoints and backups made earlier still contain them.`,
            () => purge(`/api/deleted?before=${el.dataset.before}`, 0, `${things} deleted for good`));
    },
});

/* ── Settings, "Access" ── */

async function access(url, options, done) {
    try {
        const answer = await api(url, options);
        if (done) toast(done);
        await refreshPage();
        return answer;
    } catch (error) { toast(error.message); }
}

document.addEventListener("submit", async (e) => {
    const form = e.target.closest("form[data-access]");
    if (!form) return;
    e.preventDefault();
    const problem = form.querySelector(".form-error");
    problem.textContent = "";
    try {
        const answer = await api(form.dataset.access, { method: "POST", body: Object.fromEntries(new FormData(form)) });
        form.reset();
        if (answer.token) {
            const box = form.parentElement.querySelector(".token-new");
            box.querySelector("code").textContent = answer.token;
            box.hidden = false;
        } else toast(form.dataset.done);
        await refreshPage();
    } catch (error) { problem.textContent = error.message; }
});

Object.assign(actions, {
    "remove-reader": () => access("/api/access/reader", { method: "DELETE" }, "Reader password removed"),
    "logout-everywhere": async () => {
        if (await access("/api/access/logout-everywhere", { method: "POST" })) location.href = "/login";
    },
    "copy-token": (el) => copy(el.parentElement.querySelector("code").textContent),
    revoke: (el) => askForGood(`Revoke ${el.dataset.name}?`, "Whatever uses this token is refused from now on. This cannot be undone.",
        () => access(`/api/access/tokens/${el.dataset.id}`, { method: "DELETE" }, "Token revoked"), "Revoke"),
});
