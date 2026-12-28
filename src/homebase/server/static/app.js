// Shared by every page: command palette, pickers, editing a record in place.
// Plain ES module, no build step. The document editor is in editor.js.

/* ── Small helpers ───────────────────────── */

/** h("a", {class: "x", href: url, onclick: fn}, "text", node) builds DOM; text is never HTML. */
export function h(tag, props = {}, ...children) {
    const el = document.createElement(tag);
    for (const [key, value] of Object.entries(props)) {
        if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
        else if (value === true) el.setAttribute(key, "");
        else if (value !== false && value != null) el.setAttribute(key, value);
    }
    el.append(...children.flat().filter((c) => c != null && c !== false));
    return el;
}

export function icon(name, color) {
    const key = String(name).replace(/(^|-)(\w)/g, (_, dash, c) => c.toUpperCase());
    const svg = lucide.createElement(lucide.icons[key] || lucide.icons.Box);
    svg.setAttribute("aria-hidden", "true");
    svg.classList.add("icon");
    if (color) svg.classList.add("icon-box", `bg-rb-${color}`);
    return svg;
}

export const button = (label, iconName, onclick, props = {}) =>
    h("button", { type: "button", class: "icon-button", title: label, "aria-label": label, onclick, ...props }, icon(iconName));

export const toast = (message, undo, label) => window.showToast(message, undo, label);
const isMac = /Mac|iPhone|iPad/.test(navigator.platform);
export const keys = (text) => (isMac ? text.replace("Ctrl", "⌘").replace("Alt", "⌥").replaceAll("+", " ") : text);

/** fetch for the JSON API. A refused request throws an Error people can read. */
export async function api(url, { method = "GET", body, ...rest } = {}) {
    const response = await fetch(url, {
        method,
        ...(body !== undefined && { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
        ...rest,
    });
    const data = await response.json().catch(() => null);
    if (response.ok) return data;
    // The session ended. Later, so it is not replaced by the caller's own toast.
    if (response.status === 401) setTimeout(() => toast("Logged out", () => window.open("/login", "_blank"), "Log in"));
    const detail = data?.detail;
    const text = detail && typeof detail === "object" ? Object.values(detail).join(", ") : detail;
    throw Object.assign(new Error(text || `The server answered ${response.status}.`), { status: response.status, data });
}

let schemaPromise;
export const getSchema = () =>
    (schemaPromise ??= api("/api/schema").catch((error) => { schemaPromise = null; throw error; }));
/** The schema was saved: ask again, and reload the side bar's record types. */
export function schemaChanged() {
    schemaPromise = null;
    document.dispatchEvent(new Event("hb:schema"));
}

// Names of all records and documents, by homebase:// link.
export const links = new Map();
export async function loadLinks() {
    const all = await api("/api/links");
    links.clear();
    for (const link of all) links.set(link.link, link);
    return all;
}
export const pickable = () => [...links.values()].filter((l) => !l.junction);

/** Open a page of the app like a click on a link would. */
export function navigate(url) {
    if (/^\/(inventory|document|search|deleted|timeline|graph|settings)\b|^\/$/.test(url)) {
        const a = h("a", { href: url, "hx-get": url, "hx-target": "#main-content", "hx-swap": "innerHTML", "hx-push-url": "true", hidden: true });
        document.body.append(a);
        htmx.process(a);
        a.click();
        a.remove();
    } else location.href = url;
}

/** The side bar rows marked data-page or data-pinned, for the lists that also lead there. */
export const sidebarPages = (rows = "[data-page]") => [...document.querySelectorAll(`.sidebar ${rows}`)].map((a) => ({
    name: a.querySelector(".nav-item-name").textContent,
    icon: a.querySelector("[data-lucide]").dataset.lucide,
    run: () => navigate(a.getAttribute("href")),
}));

/** Makes a record from its name. If the schema wants more, the short dialog asks. */
export async function createRecord(kind, name) {
    const schema = await getSchema();
    const { display_field: title, fields } = schema.entities[kind];
    if (Object.entries(fields).some(([n, f]) => n !== title && f.required && f.default == null)) {
        return new Promise((done) => newRecord(kind, { [title]: name }, done));
    }
    const { id } = await api(`/api/inventory/${kind}`, { method: "POST", body: { [title]: name } });
    count(kind, 1);
    await loadLinks();
    return links.get(`homebase://${kind}/${id}`);
}

/** The side bar is not part of the page htmx swaps, so its number is kept here. */
export function count(kind, by) {
    const el = document.getElementById(`count-${kind}`);
    // "Recently deleted" (_trash) shows no number when there is nothing in it.
    if (el) el.textContent = Number(el.textContent) + by || (kind === "_trash" ? "" : 0);
}

/** The side bar's documents are loaded again (parts/sidebar_documents.html). */
export const documentsChanged = () => document.dispatchEvent(new Event("hb:documents"));

/** The short "new record" dialog: the form of /inventory/<kind>/new. `done` gets the new link. */
export async function newRecord(kind, prefill = {}, done) {
    const query = new URLSearchParams(prefill).toString();
    const url = `/inventory/${kind}/new${query ? `?${query}` : ""}`;
    // An assessment asks many questions: its form is a page, not a dialog.
    const assessment = (await getSchema().catch(() => null))?.entities[kind]?.assessment;
    if (document.querySelector("dialog[open]")) return;
    // The full form is already open: two forms would share their field ids.
    if (assessment || document.getElementById("form-errors")) return navigate(url);
    const before = document.activeElement;
    const body = h("div");
    const dialog = h("dialog", { class: "picker new-record", "aria-label": "New record" }, body);
    dialog.addEventListener("close", () => { dialog.remove(); before?.isConnected && before.focus({ preventScroll: true }); });
    // The only link in the form is Cancel.
    dialog.addEventListener("click", (e) => {
        if (e.target !== dialog && !e.target.closest("a")) return;
        e.preventDefault();
        e.stopPropagation();
        dialog.close();
    }, true);
    let busy = false;
    dialog.addEventListener("keydown", (e) => {
        if (e.key !== "Enter" || e.isComposing || !e.target.matches("input, select")) return;
        e.preventDefault();
        if (busy) return;
        busy = true;
        window.submitForm().finally(() => { busy = false; });
    });
    dialog.addEventListener("hb:created", async (e) => {
        e.preventDefault();
        dialog.close();
        count(kind, 1);
        try {
            await loadLinks();
            const link = links.get(`homebase://${kind}/${e.detail.id}`);
            if (done) return done(link);
            // A junction is only a connection: stay where it was made.
            if (link.junction) { await refreshPage(); return toast("Linked"); }
            navigate(link.url);
            toast(`${link.kind} saved`);
        } catch (error) { toast(error.message); }
    });
    document.body.append(dialog);
    const title = document.title;
    await htmx.ajax("GET", url, { target: body, swap: "innerHTML" }).catch(() => {});
    document.title = title; // the fragment brings its own page title
    if (!body.querySelector("#form-errors")) {
        dialog.remove();
        location.href = url;
        return;
    }
    dialog.showModal();
    body.querySelector("input, select, textarea")?.focus();
}

/** DELETE, then a message with Undo. `after` shows what comes next; without it the page refreshes. */
export async function deleteWithUndo(apiUrl, name, after, verb = "deleted") {
    const page = apiUrl.replace(/^\/api/, "");
    const kind = apiUrl.match(/^\/api\/inventory\/([^/]+)/)?.[1];
    const onItsPage = location.pathname.replace(/\/$/, "") === page;
    try {
        await api(apiUrl, { method: "DELETE" });
    } catch (error) { return toast(`Not deleted: ${error.message}`); }
    count(kind, -1);
    count("_trash", 1);
    if (!kind) documentsChanged();
    if (after) await after();
    else if (onItsPage) navigate(page.replace(/\/\d+$/, "") + (kind ? "" : "/"));
    else await refreshPage();
    toast(`${name} ${verb}`, async () => {
        try {
            await api(`${apiUrl}/restore`, { method: "POST" });
        } catch (error) { return toast(`Not restored: ${error.message}`); }
        count(kind, 1);
        count("_trash", -1);
        if (!kind) documentsChanged();
        if (onItsPage) navigate(page);
        else refreshPage();
    });
}

export async function copy(text, done = "Copied") {
    try { await navigator.clipboard.writeText(text); toast(done); } catch {
        // The clipboard API needs https or localhost; homelabs are often plain http.
        const before = document.activeElement;
        const area = h("textarea", { class: "visually-hidden" });
        area.value = text;
        document.body.append(area);
        area.select();
        const copied = document.execCommand("copy");
        area.remove();
        before?.focus({ preventScroll: true });
        toast(copied ? done : "The browser did not allow copying");
    }
}

/* ── Picker: one keyboard-friendly list for every choice in the app ── */

/** Best matches first: names that start with the text, then words that do, then the rest. */
export function rank(item, words) {
    const name = item.name.toLowerCase();
    const all = `${name} ${(item.hint || "").toLowerCase()} ${item.keywords || ""}`;
    if (!words.every((w) => all.includes(w))) return -1;
    if (!words.length) return 1;
    return name.startsWith(words[0]) ? 3 : name.split(/\W+/).some((part) => part.startsWith(words[0])) ? 2 : 1;
}

/**
 * Show a searchable list. Items: {name, hint, icon, color, group, keywords, danger, run, selected}.
 * extra(query) may add items that depend on the typed text, such as "Create …".
 * With `multi`, choosing toggles an item and the list stays open.
 * `await search(query)` gives more items while typing, found where the list cannot look.
 */
export function pick({ placeholder = "Search…", items, extra, onPick, multi = false, search, query: initial = "" }) {
    const id = "picker-list";
    const before = document.activeElement;
    const list = h("ul", { id, role: "listbox", "aria-label": placeholder, "aria-multiselectable": multi ? "true" : null });
    const input = h("input", {
        type: "text", placeholder, role: "combobox", "aria-expanded": "true", "aria-controls": id,
        "aria-label": placeholder, autocomplete: "off", spellcheck: "false",
    });
    const dialog = h("dialog", { class: "picker" }, input, list);
    let shown = [];
    let active = 0;
    let moved = false; // the selection was chosen by hand: keep it when results arrive
    let found = [], foundFor = null, timer, asked = 0;
    const same = (a, b) => (a.link ? a.link === b.link : a.name === b.name);

    function draw(keep = false) {
        const query = input.value.trim();
        const words = query.toLowerCase().split(/\s+/).filter(Boolean);
        const selected = shown[active];
        const hits = new Map(found.map((f) => [f.link, f]));
        const pool = items.map((item) => (hits.has(item.link) ? { ...item, hint: hits.get(item.link).hint } : item));
        pool.push(...found.filter((f) => !items.some((item) => item.link === f.link)));
        shown = pool
            // What the server found for exactly this text stays, wherever it matched.
            .map((item, i) => ({ item, i, rank: query === foundFor && hits.has(item.link) ? Math.max(rank(item, words), 1) : rank(item, words) }))
            .filter((x) => x.rank > 0)
            .sort((a, b) => (words.length ? b.rank - a.rank : 0) || a.i - b.i)
            .slice(0, 60)
            .map((x) => x.item);
        shown.push(...(extra?.(query) || []));
        if (!keep) [active, moved] = [0, false];
        else if (search) active = moved && selected ? Math.max(shown.findIndex((item) => same(item, selected)), 0) : 0;
        active = Math.min(active, Math.max(shown.length - 1, 0));
        let group;
        list.replaceChildren(...shown.flatMap((item, i) => {
            const row = h("li", {
                id: `${id}-${i}`, role: "option", class: item.danger ? "danger" : null,
                "aria-selected": String(multi ? !!item.selected : i === active),
                "aria-checked": !multi && item.selected != null ? String(item.selected) : null,
                onclick: () => choose(i),
                onmousemove: () => { if (active !== i) { active = i; moved = true; mark(); } },
            },
                item.icon && icon(item.icon, item.color),
                h("span", { class: "picker-name" }, item.name),
                item.hint && h("span", { class: "picker-hint" }, item.hint),
                item.selected && icon("check"));
            const head = !words.length && item.group !== group && item.group && h("li", { role: "presentation", class: "picker-group" }, item.group);
            group = item.group;
            return [head, row].filter(Boolean);
        }));
        if (!shown.length) list.append(h("li", { role: "presentation", class: "picker-empty" }, "Nothing found"));
        mark();
    }

    function mark() {
        list.querySelectorAll("[role=option]").forEach((row, i) => {
            row.classList.toggle("active", i === active);
            if (!multi) row.setAttribute("aria-selected", String(i === active));
        });
        input.setAttribute("aria-activedescendant", shown.length ? `${id}-${active}` : "");
        document.getElementById(`${id}-${active}`)?.scrollIntoView({ block: "nearest" });
    }

    function choose(i) {
        const item = shown[i];
        if (!item) return;
        if (multi) {
            item.selected = !item.selected;
            onPick(items.filter((x) => x.selected), item);
            draw(true);
            return;
        }
        dialog.close();
        if (item.run) item.run(item);
        else onPick?.(item);
    }

    function ask() {
        clearTimeout(timer);
        const query = input.value.trim();
        const mine = ++asked;
        if (!query) { found = []; return; }
        timer = setTimeout(async () => {
            try {
                const answer = await search(query);
                if (mine !== asked || !dialog.open) return; // typed on: this is stale
                [found, foundFor] = [answer, query];
                draw(true);
            } catch { /* the names already listed still work */ }
        }, 200);
    }

    input.addEventListener("input", () => { if (search) ask(); draw(); });
    dialog.addEventListener("keydown", (e) => {
        if (e.isComposing) return;
        const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
        if (step) {
            active = (active + step + shown.length) % Math.max(shown.length, 1);
            moved = true;
            mark();
        } else if (e.key === "Enter") choose(active);
        else return;
        e.preventDefault();
    });
    dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
    dialog.addEventListener("close", () => { dialog.remove(); before?.isConnected && before.focus({ preventScroll: true }); });
    document.body.append(dialog);
    input.value = initial;
    draw();
    dialog.showModal();
    input.focus();
    if (search && initial) ask();
    return dialog;
}

export const linkItems = (all = pickable()) =>
    all.map((l) => ({ name: l.name, hint: l.kind, icon: l.icon, color: l.color, link: l.link, url: l.url }));

/** "New service “foo”" rows for a typed name that does not exist yet. */
export function createItems(schema, query, done) {
    if (query.length < 2 || pickable().some((l) => l.name.toLowerCase() === query.toLowerCase())) return [];
    return Object.values(schema.entities).filter((e) => !e.junction).map((e) => ({
        name: `New ${e.label.toLowerCase()} “${query}”`, icon: "plus",
        run: () => createRecord(e.name, query).then(done, (error) => toast(`Not saved: ${error.message}`)),
    }));
}

/* ── Choosing filters and columns ────────── */

/** A filter value as people read it. */
export const shown = (field, value) => typeof value === "boolean" ? (value ? "Yes" : "No")
    : field?.type === "relation" ? [value].flat().map((v) => links.get(field.target === "*" ? v : `homebase://${field.target}/${v}`)?.name || v).join(", ")
    : [value].flat().join(", ");

/** Which columns: done(fieldNames), only if they changed. `entity` is from getSchema(). */
export function pickColumns(entity, columns, done) {
    const chosen = columns.length ? columns : entity.list_columns.filter((c) => c in entity.fields);
    let picked = chosen;
    pick({
        placeholder: `Columns of ${entity.plural}`, multi: true,
        items: [...chosen, ...Object.keys(entity.fields).filter((f) => !chosen.includes(f))]
            .map((f) => ({ name: entity.fields[f].label, icon: "minus", field: f, selected: chosen.includes(f) })),
        onPick: (_all, item) => { picked = item.selected ? [...picked, item.field] : picked.filter((f) => f !== item.field); },
    }).addEventListener("close", () => { if (picked !== chosen) done(picked); });
}

export async function pickFilterValue(entity, name, done) {
    const field = entity.fields[name];
    if (field.type === "relation" && !links.size) await loadLinks();
    const options = field.type === "boolean" ? [["Yes", true], ["No", false]]
        : field.type === "enum" ? field.options.map((o) => [o, o])
        : field.type === "relation" ? pickable().filter((l) => field.target === "*" || l.link.startsWith(`homebase://${field.target}/`))
            .map((l) => [l.name, field.target === "*" ? l.link : Number(l.link.split("/").pop())])
        : [];
    pick({
        placeholder: `${field.label} is…`,
        items: options.map(([label, value]) => ({ name: label, icon: "circle", value })),
        extra: (q) => (options.length || !q ? [] : [{ name: `${field.label} is “${q}”`, icon: "check", value: q }]),
        onPick: (i) => done(i.value),
    });
}

/** Choose a field, then its value: done(fieldName, value). `taken` fields are not offered. */
export function pickFilter(entity, done, taken = []) {
    pick({
        placeholder: "Filter by…",
        items: Object.entries(entity.fields).filter(([n, f]) => !taken.includes(n) && f.type !== "json").map(([n, f]) => ({ name: f.label, icon: "list-filter", field: n })),
        onPick: (i) => pickFilterValue(entity, i.field, (value) => done(i.field, value)),
    });
}

/** Choose a record; done gets the {{connections …}} line that draws its links. */
export async function pickConnections(done) {
    await loadLinks();
    pick({
        placeholder: "Connections of which record?", items: linkItems(pickable().filter((l) => !l.link.startsWith("homebase://document/"))),
        onPick: (record) => done(`{{connections ${record.link.replace("homebase://", "")}}}`),
    });
}

/** Choose a record, then one of its fields; done gets the {{value …}} line. */
export async function pickValue(done) {
    const [schema] = await Promise.all([getSchema(), loadLinks()]);
    pick({
        placeholder: "Value of which record?", items: linkItems(pickable().filter((l) => !l.link.startsWith("homebase://document/"))),
        onPick: (record) => {
            const [kind] = record.link.replace("homebase://", "").split("/");
            pick({
                placeholder: `Which value of ${record.name}?`,
                items: Object.entries(schema.entities[kind].fields).map(([name, f]) => ({ name: f.label, icon: "tag", field: name })),
                onPick: async (f) => {
                    const item = JSON.stringify({ type: "field", ref: record.link, field: f.field });
                    try { done((await api(`/api/block?${new URLSearchParams({ item })}`)).line); } catch (error) { toast(error.message); }
                },
            });
        },
    });
}

/* ── Command palette (Ctrl+K) ────────────── */

let opening = false;
export async function openPalette(query = "") {
    if (opening || document.querySelector("dialog[open]")) return;
    opening = true;
    // Typing does not wait for the names to arrive.
    const early = (e) => {
        if (e.ctrlKey || e.metaKey || e.altKey) return;
        if (e.key.length === 1) query += e.key;
        else if (e.key === "Backspace") query = query.slice(0, -1);
        else return;
        e.preventDefault();
    };
    document.addEventListener("keydown", early, true);
    try {
        const [schema] = await Promise.all([getSchema(), loadLinks()]);
        const kinds = Object.values(schema.entities).filter((e) => !e.junction);
        const go = (url) => () => navigate(url);
        pick({
            placeholder: "Search or type an action…",
            query,
            items: [
                { name: "New document", icon: "file-plus", group: "Actions", run: go("/document/new") },
                ...kinds.map((e) => ({ name: `New ${e.label.toLowerCase()}`, icon: "plus", group: "Actions", run: () => newRecord(e.name) })),
                { name: "Start page", icon: "house", group: "Go to", run: go("/") },
                { name: "Documents", icon: "book-open", color: 8, group: "Go to", run: go("/document/") },
                { name: "Handbook", icon: "heart-handshake", color: 1, group: "Go to", run: go("/handbook") },
                ...sidebarPages().map((p) => ({ ...p, group: "Go to" })),
                ...kinds.map((e) => ({ name: e.plural, icon: e.icon, color: e.color_id, group: "Go to", run: go(`/inventory/${e.name}`) })),
                ...linkItems().map((l) => ({ ...l, group: "Records and documents", run: go(l.url) })),
            ],
            search: async (q) => (await api(`/api/search?${new URLSearchParams({ q })}`))
                .filter((l) => !l.junction)
                .map((l) => ({ ...linkItems([l])[0], hint: l.match || l.kind, run: go(l.url) })),
            extra: (q) => q ? [
                { name: `See all results for “${q}”`, icon: "search", run: go(`/search?q=${encodeURIComponent(q)}`) },
                ...createItems(schema, q, (link) => navigate(link.url)),
            ] : [],
        });
    } catch (error) { toast(error.message); } finally {
        opening = false;
        document.removeEventListener("keydown", early, true);
    }
}

/* ── The … menu of a record page ── */

function recordMenu({ kind, id, name, label, warning, next, tags }) {
    const link = `homebase://${kind}/${id}`;
    pick({
        placeholder: `${label}…`,
        items: [
            ...(tags ? [{ name: "Tags…", icon: "tags", run: () => editTags() }] : []),
            { name: "New document about this", icon: "file-plus", run: () => navigate(`/document/new?related=${encodeURIComponent(link)}`) },
            { name: "Copy link for documents", icon: "link", run: () => copy(`<${link}>`) },
            { name: `Delete ${label.toLowerCase()}`, hint: warning, icon: "trash-2", danger: true,
                run: () => deleteWithUndo(`/api/inventory/${kind}/${id}`, name, () => navigate(next)) },
        ],
    });
}

/** Save one field of a record from outside its <hb-field>. */
async function saveValue(url, field, value, label, undo) {
    try {
        await api(url, { method: "PUT", body: { [field]: value } });
        await refreshPage();
        toast(`${label} saved`, undo);
    } catch (error) { toast(`Not saved: ${error.message}`); }
}

/** Set and remove the tags of the record on this page, one choice at a time. */
async function editTags() {
    const { kind, id, label, tags } = document.querySelector("#main-content .record-menu").dataset;
    const url = `/api/inventory/${kind}/${id}`;
    let fields, record;
    try {
        [{ entities: { [kind]: { fields } } }, record] = await Promise.all([getSchema(), api(url)]);
    } catch (error) { return toast(error.message); }
    const items = JSON.parse(tags).flatMap((field) => {
        const def = fields[field];
        const old = record[field] ?? null;
        const set = ![null, false, ""].includes(old);
        const item = (name, value, selected) => ({ name, field, icon: "tag", selected, value: selected ? null : value, old, label: def.label });
        if (def.type === "boolean") return [item(def.label, true, set)];
        const rows = def.options.map((o) => item(`${def.label}: ${o}`, o, o === old));
        // A value from before the options changed: listed, so it can be removed.
        if (set && !def.options.includes(old)) {
            rows.forEach((row) => { row.final = true; }); // it could not be saved again
            rows.unshift({ ...item(`${def.label}: ${shown(def, old)}`, old, true), final: true });
        }
        return rows;
    });
    const save = async (field, value, label, undo) => {
        await saveValue(url, field, value, label, undo);
        // The badge that was used is gone or new: keep the keyboard next to it.
        if (document.activeElement === document.body) {
            const next = (at) => document.querySelector(`#main-content ${at}`);
            (next('[aria-label="Edit tags"]') || next(".record-menu"))?.focus({ preventScroll: true });
        }
    };
    pick({
        placeholder: `Tags of this ${label.toLowerCase()}`,
        items: [...items, { name: "Manage tags", icon: "settings", run: () => navigate("/settings/tags") }],
        onPick: (i) => save(i.field, i.value, i.label, i.final ? undefined : () => save(i.field, i.old, i.label)),
    });
}

/* ── Buttons in templates: data-action="…" ── */

/** Point another record at this one, e.g. choose a predecessor: its successor is this record.
 *  `type` is the type of this record, if it is not the same as `kind`. */
async function linkFrom({ kind, field, id, label, type = kind }) {
    let def;
    try {
        await loadLinks();
        def = (await getSchema()).entities[kind].fields[field];
    } catch (error) { return toast(error.message); }
    const save = (url, value, undo) => saveValue(url, field, value, label, undo);
    pick({
        placeholder: `Choose: ${label}`,
        items: linkItems(pickable().filter((l) => l.link.startsWith(`homebase://${kind}/`) && l.link !== `homebase://${type}/${id}`)),
        onPick: async (item) => {
            const url = `/api/inventory/${kind}/${item.link.split("/").pop()}`;
            try {
                const old = (await api(url))[field] ?? null;
                const link = def.target === "*" ? `homebase://${type}/${id}` : Number(id);
                await save(url, def.many ? [...(old || []), link] : link, () => save(url, old));
            } catch (error) { toast(error.message); }
        },
    });
}

export const actions = {
    new: (el) => newRecord(el.dataset.kind, JSON.parse(el.dataset.prefill || "{}")),
    delete: (el) => deleteWithUndo(el.dataset.url, el.dataset.name, el.dataset.next && (() => navigate(el.dataset.next)), el.dataset.verb),
    copy: (el) => copy(el.dataset.text),
    "link-from": (el) => linkFrom(el.dataset),
    "record-menu": (el) => recordMenu(el.dataset),
    "edit-tags": () => editTags(),
    palette: (el) => openPalette(el.dataset.query ?? el.value ?? ""),
};
// Capturing, so htmx does not also follow a link that has an action.
document.addEventListener("click", (e) => {
    const el = e.target.closest?.("[data-action]");
    if (!el || e.ctrlKey || e.metaKey || e.shiftKey || !Object.hasOwn(actions, el.dataset.action)) return;
    e.preventDefault();
    e.stopPropagation();
    actions[el.dataset.action](el, e);
}, true);

document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "k" && !e.defaultPrevented) {
        e.preventDefault();
        openPalette();
    }
});
// The search field in the top bar: typing on it opens the palette with that text.
document.addEventListener("keydown", (e) => {
    if (e.key.length !== 1 || e.key === " " || e.ctrlKey || e.metaKey || e.altKey || !e.target.matches?.(".search-field")) return;
    e.preventDefault();
    openPalette(e.key);
});
document.querySelectorAll("[data-keys]").forEach((el) => { el.textContent = keys(el.dataset.keys); });

// Adding a note to a timeline (parts/timeline.html).
document.addEventListener("submit", async (e) => {
    const form = e.target;
    if (!form.matches(".note-form")) return;
    e.preventDefault();
    const input = form.querySelector("input");
    const text = input.value.trim();
    if (!text || input.readOnly) return;
    input.readOnly = true; // a second Enter must not add it twice
    try {
        await api("/api/note", { method: "POST", body: { text, record: form.dataset.record } });
        form.reset();
        toast("Note added");
        await refreshPage();
    } catch (error) { toast(`Not saved: ${error.message}`); } finally { input.readOnly = false; }
});

/* ── Record fields, edited where they are shown ── */

// After a schema change a stored value may not fit its field any more.
const asText = (value) => (value !== null && typeof value === "object" ? JSON.stringify(value) : String(value));
const TYPES = { number: "number", date: "date", datetime: "datetime-local", url: "url", email: "email" };

/** The same field again, in this page or in a freshly fetched one. */
const fieldKey = (field) => "hb-field" + ["entity", "id", "name"].map((k) => `[data-${k}="${CSS.escape(field.dataset[k])}"]`).join("");
// Is a mouse button or finger down right now?
let pressing = false;
document.addEventListener("pointerdown", () => { pressing = true; }, true);
for (const type of ["pointerup", "pointercancel"]) document.addEventListener(type, () => { pressing = false; }, true);
// Set when a refresh left a part alone because somebody was typing in it.
let stale = false;

customElements.define("hb-field", class extends HTMLElement {
    connectedCallback() {
        if (this.ready) return;
        this.ready = true;
        this.tabIndex = 0;
        this.addEventListener("click", (e) => {
            if (this.editing || e.target.closest("a") || getSelection().toString()) return;
            this.edit();
        });
        this.addEventListener("keydown", (e) => {
            if (e.key !== "Enter" || e.target !== this || this.editing) return;
            e.preventDefault();
            this.edit();
        });
    }

    get url() { return `/api/inventory/${this.dataset.entity}/${this.dataset.id}`; }

    async edit() {
        if (this.editing) return;
        this.editing = true;
        this.classList.add("editing");
        this.shown = [...this.childNodes];
        try {
            const [schema, record] = await Promise.all([getSchema(), api(this.url)]);
            this.def = schema.entities[this.dataset.entity].fields[this.dataset.name];
            this.old = record[this.dataset.name] ?? null;
            // data-short: one line is enough here (the work list of the start page).
            const full = this.def.type === "markdown" && !("short" in this.dataset) && "editMarkdown";
            await this[full || { boolean: "editChoice", enum: "editChoice", relation: "editRelation" }[this.def.type] || "editText"](schema);
        } catch (error) {
            this.stop();
            toast(error.message);
        }
    }

    stop() {
        // First the flag: removing a focused input fires blur, which would save.
        const editing = this.editing;
        this.editing = false;
        this.classList.remove("editing");
        if (editing) this.replaceChildren(...this.shown);
        if (editing && stale) { stale = false; refreshPage(); }
    }

    fail(message) {
        const hint = this.querySelector(".form-error") || this.appendChild(h("p", { class: "form-error", role: "alert" }));
        hint.textContent = message;
    }

    /** Saves one field; true if it is saved. On refusal the input stays, with the reason below it. */
    async save(value, undo = true) {
        const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
        const old = this.old;
        if (same(value, old)) {
            const had = this.contains(document.activeElement);
            this.stop();
            if (had) this.focus({ preventScroll: true });
            return true;
        }
        // A page may word the message itself, e.g. when the row leaves a filtered list.
        const saving = new CustomEvent("hb:saving", { bubbles: true, detail: {} });
        this.dispatchEvent(saving);
        this.saving = true;
        try {
            await api(this.url, { method: "PUT", body: { [this.dataset.name]: value } });
        } catch (error) {
            if (this.querySelector("input, textarea, .field-editor")) this.fail(error.message);
            else { this.stop(); toast(error.message); }
            return false;
        } finally { this.saving = false; }
        this.old = value;
        const focused = this.contains(document.activeElement);
        this.stop();
        if (focused) this.focus({ preventScroll: true });
        await refreshPage();
        toast(saving.detail.message?.() || `${this.def.label} saved`, undo && (() => { this.old = value; this.save(old, false); }));
        return true;
    }

    editChoice() {
        this.stop();
        const { type, label, options, required } = this.def;
        const choices = type === "boolean" ? [["Yes", true], ["No", false]] : options.map((o) => [o, o]);
        pick({
            placeholder: label,
            items: [
                ...choices.map(([name, value]) => ({ name, value, icon: value === this.old ? "check" : "circle" })),
                ...(this.old != null && !required ? [{ name: type === "boolean" ? "Not answered" : "Clear", icon: "eraser", value: null }] : []),
            ],
            onPick: (item) => this.save(item.value),
        });
    }

    async editRelation({ entities }) {
        this.stop();
        await loadLinks();
        const { target, many } = this.def;
        // Assessments cannot be assessed (junctions are never offered).
        const subject = this.dataset.name === entities[this.dataset.entity].assessment?.subject;
        const toLink = (v) => (target === "*" ? v : `homebase://${target}/${v}`);
        const values = this.old == null ? [] : [this.old].flat();
        const old = values.map(toLink);
        // What is stored stays as it is, also if it is no id of the target.
        const stored = new Map(values.map((v) => [toLink(v), v]));
        const toValue = (link) => (stored.has(link) ? stored.get(link) : target === "*" ? link : Number(link.split("/").pop()));
        const items = linkItems(pickable().filter((l) =>
            target === "*"
                ? !l.link.startsWith("homebase://document/") && !(subject && entities[l.link.split("/")[2]]?.assessment)
                : l.link.startsWith(`homebase://${target}/`)));
        // Links to deleted records stay until someone unticks them.
        for (const link of old) if (!items.some((i) => i.link === link)) items.unshift({ name: "Deleted record", hint: link, icon: "unlink", link });
        items.forEach((i) => { i.selected = old.includes(i.link); });
        items.sort((a, b) => b.selected - a.selected);
        if (!many) {
            if (old.length && !this.def.required) items.push({ name: "Clear", icon: "eraser", link: null });
            pick({ placeholder: `Choose: ${this.def.label}`, items, onPick: (i) => this.save(i.link && toValue(i.link)) });
            return;
        }
        let chosen = this.old;
        pick({ placeholder: `Choose: ${this.def.label}`, items, multi: true, onPick: (picked) => { chosen = picked.map((i) => toValue(i.link)); } })
            .addEventListener("close", () => this.save(chosen?.length ? chosen : null));
    }

    editText() {
        const { type, label } = this.def;
        const long = type === "list" || type === "json";
        const text = this.old == null ? ""
            : type === "list" ? [this.old].flat().map(asText).join("\n")
            : type === "json" ? JSON.stringify(this.old, null, 2)
            : type === "datetime" ? String(this.old).replace(" ", "T").slice(0, 16)
            : Array.isArray(this.old) ? this.old.map(asText).join(", ") : asText(this.old);
        const input = h(long ? "textarea" : "input", { "aria-label": label, type: long ? null : TYPES[type] || "text", step: type === "number" ? "any" : null, rows: long ? 4 : null });
        input.value = text;
        const initial = input.value; // empty if a date or number input refuses the text
        const hint = text && !initial ? `Does not fit this field: ${text}` : { tags: "Separate with commas", list: "One per line", json: "JSON" }[type];
        this.replaceChildren(input, ...(hint ? [h("small", { class: "form-hint" }, hint)] : []));
        const read = () => {
            const raw = input.value.trim();
            if (input.validity.badInput) throw new Error("This is not complete yet.");
            if (raw === initial.trim()) return this.old; // untouched: never clears a value
            if (!raw) return null;
            if (type === "number") return Number(raw);
            if (type === "json") { try { return JSON.parse(raw); } catch { throw new Error("This is not valid JSON."); } }
            if (type === "tags") return raw.split(",").map((s) => s.trim()).filter(Boolean);
            if (type === "list") return raw.split("\n").map((s) => s.trim()).filter(Boolean).map((s) =>
                this.def.item_type === "number" ? Number(s) : this.def.item_type === "boolean" ? { true: true, false: false }[s.toLowerCase()] ?? s : s);
            return raw;
        };
        const done = async () => {
            if (!this.editing || this.saving) return false;
            try { return await this.save(read()); } catch (error) { this.fail(error.message); return false; }
        };
        input.addEventListener("keydown", (e) => {
            if (e.key === "Escape") { e.preventDefault(); this.stop(); this.focus(); }
            else if (e.key === "Tab") { e.preventDefault(); this.tabOn(e.shiftKey ? -1 : 1, done); }
            else if (e.key === "Enter" && !e.isComposing && (!long || e.ctrlKey || e.metaKey)) { e.preventDefault(); done(); }
        });
        // Closing the input can move the layout; wait until a click elsewhere has landed.
        input.addEventListener("blur", () => (pressing ? addEventListener("pointerup", () => setTimeout(done), { once: true }) : done()));
        input.focus();
        if (!TYPES[type] && !long) input.select();
    }

    /** Tab saves and goes on: text fields open, choices only get the focus. */
    async tabOn(step, done) {
        const fields = [...document.querySelectorAll("#main-content hb-field")];
        const next = fields[fields.indexOf(this) + step];
        const key = next && fieldKey(next);
        if (!(await done())) return;
        const target = key && document.querySelector(`#main-content ${key}`);
        if (!target) return this.focus();
        target.focus();
        const type = (await getSchema()).entities[target.dataset.entity].fields[target.dataset.name].type;
        if (!["boolean", "enum", "relation"].includes(type)) target.edit();
    }

    async editMarkdown() {
        const { createEditor } = await import("./editor.js");
        const initial = this.old == null ? "" : asText(this.old);
        let text = initial;
        const box = h("div", { class: "field-editor" });
        this.replaceChildren(box, h("small", { class: "form-hint" }, `Saves when you click elsewhere. ${keys("Esc")} cancels.`));
        const view = await createEditor({
            parent: box, doc: text, label: this.def.label, blocks: false,
            placeholder: "Write something, or type / for commands",
            onChange: (value) => { text = value; },
            onEscape: () => { view.destroy(); this.stop(); this.focus(); },
            onBlur: () => {
                if (!this.editing || this.saving || !box.isConnected) return;
                this.save(text === initial ? this.old : text.trim() ? text : null);
            },
        });
        view.focus();
        view.dispatch({ selection: { anchor: view.state.doc.length } });
    }
});

let latest = 0;

/** After a save, show the page's [data-refresh] parts and fields again without losing scroll or focus.
 *  only: the selector of the parts to show again. */
export async function refreshPage(only = "[data-refresh], hb-field") {
    const mine = ++latest;
    const url = location.pathname + location.search;
    let page;
    try {
        const response = await fetch(url, { headers: { "HX-Request": "true" } });
        if (!response.ok) return;
        page = new DOMParser().parseFromString(await response.text(), "text/html");
    } catch { return; }
    // A newer refresh or another page took over meanwhile.
    const main = document.getElementById("main-content");
    if (!main || mine !== latest || url !== location.pathname + location.search) return;

    const focused = document.activeElement?.closest("#main-content hb-field");
    const key = focused && fieldKey(focused);
    const swap = (part, fresh) => {
        part.replaceChildren(...(fresh ? document.importNode(fresh, true).childNodes : []));
        htmx.process(part);
    };
    const parts = [...main.querySelectorAll(only)];
    for (const part of parts) {
        // Inside another part: that one brings it along.
        if (parts.some((other) => other !== part && other.contains(part))) continue;
        const fields = [part, ...part.querySelectorAll("hb-field")].filter((el) => el.matches("hb-field"));
        if (fields.some((f) => f.editing)) {
            stale = true;
            for (const field of fields) {
                const fresh = !field.editing && page.querySelector(fieldKey(field));
                if (fresh) swap(field, fresh);
            }
            continue;
        }
        const region = part.dataset.refresh;
        const fresh = page.querySelector(region != null ? `[data-refresh="${CSS.escape(region)}"]` : fieldKey(part));
        // A region that is gone is emptied; a field that left a filtered list keeps what it shows.
        if (fresh || region != null) swap(part, fresh);
    }
    lucide.createIcons();
    document.title = page.querySelector("title")?.textContent.trim() || document.title; // a renamed record
    if (key && document.activeElement === document.body) main.querySelector(key)?.focus({ preventScroll: true });
    document.dispatchEvent(new CustomEvent("hb:refreshed"));
}

/* ── The document page loads the editor only when needed ── */

customElements.define("hb-document", class extends HTMLElement {
    async connectedCallback() {
        try {
            const { mountDocument } = await import("./editor.js");
            if (this.isConnected && !this.unmount) this.unmount = mountDocument(this);
        } catch (error) {
            console.error(error);
            toast("The editor could not be loaded. Reload the page to try again.");
        }
    }
    disconnectedCallback() {
        this.unmount?.();
        this.unmount = null;
    }
});
