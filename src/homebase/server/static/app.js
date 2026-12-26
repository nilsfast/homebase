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

export const toast = (message, undo) => window.showToast(message, undo);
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
    const detail = data?.detail;
    const text = detail && typeof detail === "object" ? Object.values(detail).join(", ") : detail;
    throw Object.assign(new Error(text || `The server answered ${response.status}.`), { status: response.status, data });
}

let schemaPromise;
export const getSchema = () =>
    (schemaPromise ??= api("/api/schema").catch((error) => { schemaPromise = null; throw error; }));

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
    if (/^\/(inventory|document|search)\b|^\/$/.test(url)) {
        const a = h("a", { href: url, "hx-get": url, "hx-target": "#main-content", "hx-swap": "innerHTML", "hx-push-url": "true", hidden: true });
        document.body.append(a);
        htmx.process(a);
        a.click();
        a.remove();
    } else location.href = url;
}

export async function createRecord(kind, name) {
    const schema = await getSchema();
    const { id } = await api(`/api/inventory/${kind}`, {
        method: "POST",
        body: { [schema.entities[kind].display_field]: name },
    });
    await loadLinks();
    return links.get(`homebase://${kind}/${id}`);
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
 */
export function pick({ placeholder = "Search…", items, extra, onPick, multi = false }) {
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

    function draw(keep = false) {
        const query = input.value.trim();
        const words = query.toLowerCase().split(/\s+/).filter(Boolean);
        shown = items
            .map((item, i) => ({ item, i, rank: rank(item, words) }))
            .filter((x) => x.rank > 0)
            .sort((a, b) => (words.length ? b.rank - a.rank : 0) || a.i - b.i)
            .slice(0, 60)
            .map((x) => x.item);
        shown.push(...(extra?.(query) || []));
        if (!keep) active = 0;
        active = Math.min(active, Math.max(shown.length - 1, 0));
        let group;
        list.replaceChildren(...shown.flatMap((item, i) => {
            const row = h("li", {
                id: `${id}-${i}`, role: "option", class: item.danger ? "danger" : null,
                "aria-selected": String(multi ? !!item.selected : i === active),
                onclick: () => choose(i),
                onmousemove: () => { if (active !== i) { active = i; mark(); } },
            },
                item.icon && icon(item.icon, item.color),
                h("span", { class: "picker-name" }, item.name),
                item.hint && h("span", { class: "picker-hint" }, item.hint),
                multi && item.selected && icon("check"));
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

    input.addEventListener("input", () => draw());
    dialog.addEventListener("keydown", (e) => {
        if (e.isComposing) return;
        const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
        if (step) {
            active = (active + step + shown.length) % Math.max(shown.length, 1);
            mark();
        } else if (e.key === "Enter") choose(active);
        else return;
        e.preventDefault();
    });
    dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
    dialog.addEventListener("close", () => { dialog.remove(); before?.isConnected && before.focus({ preventScroll: true }); });
    document.body.append(dialog);
    draw();
    dialog.showModal();
    input.focus();
    return dialog;
}

export const linkItems = (all = pickable()) =>
    all.map((l) => ({ name: l.name, hint: l.kind, icon: l.icon, color: l.color, link: l.link, url: l.url }));

/** "Create service “foo”" rows for a typed name that does not exist yet. */
export function createItems(schema, query, done) {
    if (query.length < 2 || pickable().some((l) => l.name.toLowerCase() === query.toLowerCase())) return [];
    return Object.values(schema.entities).filter((e) => !e.junction).map((e) => ({
        name: `Create ${e.label.toLowerCase()} “${query}”`, icon: "plus",
        run: () => createRecord(e.name, query).then(done, (error) => toast(`Could not create it: ${error.message}`)),
    }));
}

/* ── Command palette (Ctrl+K) ────────────── */

export async function openPalette() {
    if (document.querySelector("dialog[open]")) return;
    try {
        const [schema] = await Promise.all([getSchema(), loadLinks()]);
        const kinds = Object.values(schema.entities).filter((e) => !e.junction);
        const go = (url) => () => navigate(url);
        pick({
            placeholder: "Jump to a record, document or action…",
            items: [
                { name: "New document", icon: "file-plus", group: "Actions", run: go("/document/new") },
                ...kinds.map((e) => ({ name: `New ${e.label.toLowerCase()}`, icon: "plus", group: "Actions", run: go(`/inventory/${e.name}/new`) })),
                { name: "Start page", icon: "house", group: "Go to", run: go("/") },
                { name: "Documents", icon: "book-open", color: 8, group: "Go to", run: go("/document/") },
                { name: "Family handbook", icon: "heart-handshake", color: 1, group: "Go to", run: go("/handbook") },
                ...kinds.map((e) => ({ name: e.plural, icon: e.icon, color: e.color_id, group: "Go to", run: go(`/inventory/${e.name}`) })),
                ...linkItems().map((l) => ({ ...l, group: "Records and documents", run: go(l.url) })),
            ],
            extra: (query) => query ? [
                { name: `Search everywhere for “${query}”`, icon: "search", run: go(`/search?q=${encodeURIComponent(query)}`) },
                ...createItems(schema, query, (link) => navigate(link.url)),
            ] : [],
        });
    } catch (error) { toast(error.message); }
}

document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "k" && !e.defaultPrevented) {
        e.preventDefault();
        openPalette();
    }
});
document.getElementById("palette-button")?.addEventListener("click", openPalette);
document.querySelectorAll("[data-keys]").forEach((el) => { el.textContent = keys(el.dataset.keys); });

/* ── Record fields, edited where they are shown ── */

const TYPES = { number: "number", date: "date", datetime: "datetime-local", url: "url", email: "email" };

customElements.define("hb-field", class extends HTMLElement {
    connectedCallback() {
        if (this.ready) return;
        this.ready = true;
        this.addEventListener("click", (e) => {
            if (this.editing || e.target.closest("a") || getSelection().toString()) return;
            this.edit();
        });
    }

    get url() { return `/api/inventory/${this.dataset.entity}/${this.dataset.id}`; }

    async edit() {
        if (this.editing) return;
        this.editing = true;
        this.shown = [...this.childNodes];
        try {
            const [schema, record] = await Promise.all([getSchema(), api(this.url)]);
            this.def = schema.entities[this.dataset.entity].fields[this.dataset.name];
            this.old = record[this.dataset.name] ?? null;
            this.classList.add("editing");
            await this[{ boolean: "editBoolean", enum: "editEnum", relation: "editRelation", markdown: "editMarkdown" }[this.def.type] || "editText"](schema);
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
    }

    /** Saves one field. On refusal the input stays, with the reason below it. */
    async save(value, undo = true) {
        const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
        const old = this.old;
        if (same(value, old)) return this.stop();
        try {
            await api(this.url, { method: "PUT", body: { [this.dataset.name]: value } });
        } catch (error) {
            if (!this.querySelector("input, textarea, .field-editor")) {
                this.stop();
                return toast(error.message);
            }
            const hint = this.querySelector(".form-error") || this.appendChild(h("p", { class: "form-error", role: "alert" }));
            hint.textContent = error.message;
            return;
        }
        this.old = value;
        await refreshRecord();
        toast(`${this.def.label} saved`, undo && (() => { this.old = value; this.save(old, false); }));
    }

    editBoolean() { return this.save(this.old !== true); }

    editEnum() {
        this.stop();
        pick({
            placeholder: this.def.label,
            items: [
                ...this.def.options.map((o) => ({ name: o, icon: o === this.old ? "check" : "circle", value: o })),
                ...(this.old != null && !this.def.required ? [{ name: "Clear", icon: "eraser", value: null }] : []),
            ],
            onPick: (item) => this.save(item.value),
        });
    }

    async editRelation(schema) {
        this.stop();
        await loadLinks();
        const { target, many } = this.def;
        const toLink = (v) => (target === "*" ? v : `homebase://${target}/${v}`);
        const toValue = (link) => (target === "*" ? link : Number(link.split("/").pop()));
        const old = (this.old == null ? [] : [this.old].flat()).map(toLink);
        const items = linkItems(pickable().filter((l) =>
            target === "*" ? !l.link.startsWith("homebase://document/") : l.link.startsWith(`homebase://${target}/`)));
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
            : type === "list" ? this.old.join("\n")
            : type === "json" ? JSON.stringify(this.old, null, 2)
            : type === "datetime" ? String(this.old).replace(" ", "T").slice(0, 16)
            : Array.isArray(this.old) ? this.old.join(", ") : String(this.old);
        const input = h(long ? "textarea" : "input", { "aria-label": label, type: long ? null : TYPES[type] || "text", step: type === "number" ? "any" : null, rows: long ? 4 : null });
        input.value = text;
        const hint = { tags: "Separate with commas", list: "One per line", json: "JSON" }[type];
        this.replaceChildren(input, ...(hint ? [h("small", { class: "form-hint" }, hint)] : []));
        const read = () => {
            const raw = input.value.trim();
            if (input.validity.badInput) throw new Error("This is not complete yet.");
            if (raw === text.trim()) return this.old;
            if (!raw) return null;
            if (type === "number") return Number(raw);
            if (type === "json") { try { return JSON.parse(raw); } catch { throw new Error("This is not valid JSON."); } }
            if (type === "tags") return raw.split(",").map((s) => s.trim()).filter(Boolean);
            if (type === "list") return raw.split("\n").map((s) => s.trim()).filter(Boolean).map((s) =>
                this.def.item_type === "number" ? Number(s) : this.def.item_type === "boolean" ? { true: true, false: false }[s.toLowerCase()] ?? s : s);
            return raw;
        };
        const done = () => {
            if (!this.editing) return;
            try { this.save(read()); } catch (error) {
                (this.querySelector(".form-error") || this.appendChild(h("p", { class: "form-error", role: "alert" }))).textContent = error.message;
            }
        };
        input.addEventListener("keydown", (e) => {
            if (e.key === "Escape") { this.stop(); this.querySelector("button")?.focus(); }
            else if (e.key === "Enter" && !e.isComposing && (!long || e.ctrlKey || e.metaKey)) { e.preventDefault(); done(); }
        });
        input.addEventListener("blur", done);
        input.focus();
        if (!TYPES[type] && !long) input.select();
    }

    async editMarkdown() {
        const { createEditor } = await import("./editor.js");
        let text = this.old || "";
        const box = h("div", { class: "field-editor" });
        this.replaceChildren(box, h("small", { class: "form-hint" }, `Saves when you click elsewhere. ${keys("Esc")} cancels.`));
        const view = await createEditor({
            parent: box, doc: text, label: this.def.label, blocks: false,
            placeholder: "Write something, or type / for commands",
            onChange: (value) => { text = value; },
            onEscape: () => { view.destroy(); this.stop(); this.querySelector("button")?.focus(); },
            onBlur: () => {
                if (!this.editing || !box.isConnected) return;
                this.save(text.trim() ? text : null);
            },
        });
        view.focus();
        view.dispatch({ selection: { anchor: view.state.doc.length } });
    }
});

/** After a save, show the page's record again without losing scroll or focus. */
async function refreshRecord() {
    const html = await (await fetch(location.pathname, { headers: { "HX-Request": "true" } })).text();
    const page = new DOMParser().parseFromString(html, "text/html");
    for (const part of document.querySelectorAll("#main-content [data-refresh]")) {
        const fresh = page.querySelector(`[data-refresh="${CSS.escape(part.dataset.refresh)}"]`);
        if (!fresh) continue;
        part.classList.remove("editing");
        part.editing = false;
        part.replaceChildren(...document.importNode(fresh, true).childNodes);
        htmx.process(part);
    }
    lucide.createIcons();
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
