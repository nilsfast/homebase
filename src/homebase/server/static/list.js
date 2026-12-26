// List pages: the filter bar, moving between cells, and deleting a row.
import { actions, copy, deleteWithUndo, getSchema, navigate, pickColumns, pickFilter, pickFilterValue, refreshPage, toast } from "./app.js";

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
