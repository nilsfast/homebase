// The settings pages: the schema as forms and as YAML text, and checkpoints.
import { actions, api, h, icon, navigate, pick, pickColumns, refreshPage, schemaChanged, toast } from "./app.js";
import { askForGood } from "./list.js";

/* ── Checkpoints ─────────────────────────── */

const CHECKPOINTS = "/api/settings/checkpoints";
const rows = () => [...document.querySelectorAll(".checkpoint-row")];

Object.assign(actions, {
    "checkpoint-new": async (el) => {
        const input = el.form.elements.name;
        el.disabled = true;
        try {
            await api(CHECKPOINTS, { method: "POST", body: { name: input.value } });
            input.value = "";
            await refreshPage();
            toast("Checkpoint made");
        } catch (error) { toast(`Not made: ${error.message}`); }
        el.disabled = false;
        input.focus();
    },
    // No question first: the state before is kept, and the next page offers Undo.
    "checkpoint-restore": async (el) => {
        if (el.disabled) return;
        el.disabled = true;
        try {
            const { before, schema_restored } = await api(`${CHECKPOINTS}/${el.dataset.id}/restore`, { method: "POST" });
            // Everything changed, the side bar included: load the whole page.
            location.assign(`/settings/checkpoints?restored=${before}${schema_restored ? "" : "&schema_kept=1"}`);
        } catch (error) {
            toast(`Not restored: ${error.message}`);
            el.disabled = false;
        }
    },
    "checkpoint-delete": (el) => {
        const { id, when } = el.dataset;
        const at = rows().indexOf(el.closest(".checkpoint-row"));
        askForGood(`Delete the checkpoint of ${when}?`, "This earlier state is removed. Your present data stays. This cannot be undone.", async () => {
            try {
                await api(`${CHECKPOINTS}/${id}`, { method: "DELETE" });
                toast("Checkpoint deleted for good");
            } catch (error) { toast(`Not deleted: ${error.message}`); }
            await refreshPage();
            const left = rows();
            (left[Math.min(at, left.length - 1)]?.querySelector("button") || document.getElementById("main-content")).focus();
        });
    },
});

/* ── The schema as text ──────────────────── */

const DRAFT = "homebase-schema-draft"; // {text, version}: unsaved, in this tab
const SCHEMA = "/api/settings/schema";

customElements.define("hb-yaml", class extends HTMLElement {
    async connectedCallback() {
        const cm = await import("./codemirror.js"); // only this page needs it
        if (!this.isConnected || this.view) return;
        const part = (name) => this.querySelector(`.yaml-${name}`);
        const writable = "writable" in this.dataset;
        [this.status, this.box, this.saveButton, this.discard, this.unsaved] = ["status", "conflict", "save", "discard", "unsaved"].map(part);
        this.saved = part("text").textContent; // the file, as loaded
        this.version = this.dataset.version;
        this.text = this.saved;
        this.asked = 0;
        this.error = this.conflict = false;
        let draft = null;
        try { draft = writable && JSON.parse(sessionStorage.getItem(DRAFT)); } catch { /* no draft */ }
        if (draft && draft.text !== this.saved) this.text = draft.text;

        const t = cm.tags;
        const highlight = cm.HighlightStyle.define([
            { tag: [t.comment, t.meta], color: "var(--text-dim)" },
            { tag: [t.atom, t.propertyName], color: "var(--accent)" }, // the keys
            { tag: t.string, color: "var(--good)" },
            { tag: t.number, color: "var(--warn)" },
            { tag: [t.keyword, t.bool], color: "color-mix(in srgb, var(--accent) 50%, var(--bad))" },
        ]);
        part("mount").replaceChildren();
        this.view = new cm.EditorView({
            parent: part("mount"),
            state: cm.EditorState.create({
                doc: this.text,
                extensions: [
                    cm.history(), cm.search({ top: true }), cm.EditorView.lineWrapping,
                    // The cursor is not scrolled to where the Save bar lies over it.
                    cm.EditorView.scrollMargins.of(() => {
                        const foot = part("foot"); // with the phone's bar below it
                        return foot && { bottom: foot.offsetHeight + (parseFloat(getComputedStyle(foot).bottom) || 0) };
                    }),
                    cm.LanguageDescription.matchLanguageName(cm.codeLanguages, "yaml").support,
                    cm.syntaxHighlighting(highlight),
                    cm.EditorState.readOnly.of(!writable),
                    cm.EditorView.contentAttributes.of({ "aria-label": "schema.yaml", "aria-describedby": "yaml-help", spellcheck: "false", autocapitalize: "off", autocorrect: "off" }),
                    // Esc then Tab leaves the editor: CodeMirror does that by itself.
                    // ponytail: Tab indents by two spaces; the bundle has no indentUnit.
                    cm.keymap.of([{ key: "Tab", run: cm.indentMore, shift: cm.indentLess }, ...cm.searchKeymap, ...cm.historyKeymap, ...cm.defaultKeymap]),
                    cm.EditorView.updateListener.of((update) => { if (update.docChanged) this.typed(update.state.doc.toString()); }),
                ],
            }),
        });
        part("text").hidden = true;
        if (!writable) return;
        this.addEventListener("keydown", this); // the same listener each time
        this.saveButton.onclick = () => this.save();
        this.discard.onclick = () => { this.set(this.saved); this.view.focus(); };
        if (this.text !== this.saved && draft.version !== this.version) {
            const current = { text: this.saved, version: this.version };
            this.version = draft.version;
            this.conflicted(current);
        }
        this.update();
        this.check();
    }

    disconnectedCallback() {
        clearTimeout(this.timer);
        this.view?.destroy();
        this.view = null;
    }

    handleEvent(e) {
        if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "s") {
            e.preventDefault();
            this.save();
        }
    }

    set(text) {
        if (this.view) this.view.dispatch({ changes: { from: 0, to: this.view.state.doc.length, insert: text } });
        else this.text = text;
    }

    /** Keeps the draft and the buttons in step with the text. */
    update() {
        const changed = this.text !== this.saved;
        try {
            if (changed) sessionStorage.setItem(DRAFT, JSON.stringify({ text: this.text, version: this.version }));
            else sessionStorage.removeItem(DRAFT);
        } catch { /* not remembered */ }
        this.saveButton.disabled = !changed || this.error || this.conflict || this.saving;
        this.discard.hidden = this.unsaved.hidden = !changed;
    }

    say(lines, bad = false) {
        this.status.dataset.kind = bad ? "bad" : "";
        // Unchanged text is not read out again.
        if (this.status.textContent !== lines.join("")) this.status.replaceChildren(...lines.map((line) => h("p", {}, line)));
    }

    typed(text) {
        this.text = text;
        if (!this.saveButton) return;
        this.error = false;
        this.asked++; // an answer under way is about older text
        this.update();
        clearTimeout(this.timer);
        this.timer = setTimeout(() => this.check(), 500);
    }

    async check() {
        const mine = ++this.asked;
        try {
            const { error, effects } = await api(`${SCHEMA}/check`, { method: "POST", body: { text: this.text } });
            if (mine !== this.asked) return;
            this.error = !!error;
            this.say(error ? [error] : effects.length ? effects : ["No problems found"], !!error);
        } catch (error) {
            if (mine !== this.asked) return;
            this.say([`Not checked: ${error.message}`], true);
        }
        this.update();
    }

    async save() {
        if (this.saveButton.disabled) return;
        const { text } = this;
        clearTimeout(this.timer);
        this.asked++;
        this.saving = true;
        this.update();
        try {
            const { version, previous, effects } = await api(SCHEMA, { method: "PUT", body: { text, version: this.version } });
            [this.saved, this.version] = [text, version];
            this.say(["Saved", ...effects]);
            schemaChanged();
            toast("Schema saved", () => this.undo(previous, text, version));
        } catch (error) {
            if (error.status === 409) this.conflicted(error.data);
            else {
                this.error = error.status === 422;
                this.say([`Not saved: ${error.message}`], true);
            }
        }
        this.saving = false;
        this.update();
    }

    async undo(previous, undone, version) {
        try {
            const result = await api(SCHEMA, { method: "PUT", body: { text: previous, version } });
            // Typed on since saving: keep that, only the file goes back.
            const untouched = this.text === undone;
            [this.saved, this.version] = [previous, result.version];
            if (untouched) this.set(previous);
            this.update();
            schemaChanged();
            toast("Schema change undone");
            // Another visit of this page shows the text that was undone.
            if (!this.isConnected && location.pathname === "/settings/yaml") location.reload();
        } catch (error) { toast(`Not undone: ${error.message}`); }
    }

    /** The file is not the one this text started from: the person chooses. */
    conflicted({ text, version }) {
        const settle = (load) => {
            [this.saved, this.version] = [text, version];
            this.conflict = false;
            this.box.hidden = true;
            if (load) this.set(text);
            this.update();
            this.view.focus();
        };
        this.conflict = true;
        this.box.replaceChildren(h("div", {},
            h("p", {}, "schema.yaml was changed since you started editing, so nothing was saved."),
            h("button", { type: "button", class: "btn btn-sm", onclick: () => settle(true) }, "Load the current file (your text is lost)"), " ",
            h("button", { type: "button", class: "btn btn-sm", onclick: () => settle(false) }, "Keep my text, to save over the file")));
        this.box.hidden = false;
    }
});

/* ── The schema as forms ─────────────────── */

const clone = (value) => JSON.parse(JSON.stringify(value));
/** data-key as this script writes it: the server's JSON has spaces and escapes. */
const keyOf = (el) => el?.dataset.key && JSON.stringify(JSON.parse(el.dataset.key));
const at = (data, path) => path.reduce((node, key) => node?.[key], data);
/** `name: string` is short for `name: {type: string}`. */
const definition = (raw) => (typeof raw === "string" || raw == null ? { type: raw || "string" } : clone(raw));
const set = (path, value) => ({ op: "set", path, value });
const remove = (path) => ({ op: "remove", path });
/** The change that leaves `path` with `value`; no value removes the key. */
const put = (data, path, value) => (JSON.stringify(at(data, path)) === JSON.stringify(value) ? [] : value === undefined ? [remove(path)] : [set(path, value)]);

/** "IP Address" → ip_address. */
const internalName = (label) => label.normalize("NFC").toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, "_").replace(/^[_\p{N}]+|_+$/gu, "");
/** The other way round from icon() in app.js: HardDrive → hard-drive. */
const iconName = (key) => key.replace(/([a-z])([A-Z0-9])|([0-9A-Z])([A-Z][a-z])/g, (_, a, b, c, d) => `${a || c}-${b || d}`)
    .replace(/([a-z])([A-Z0-9])/g, "$1-$2").toLowerCase();

const TYPE_OPTIONS = ["options", "target", "many", "related_name", "min", "max", "min_length", "max_length", "pattern", "item_type", "display", "default"];
const lines = (text) => text.split("\n").map((s) => s.trim()).filter(Boolean);
const typed = (type, text) => (type === "number" ? Number(text) : type === "boolean" ? { true: true, false: false }[text.toLowerCase()] ?? text : text);

/* ── Short dialogs ── */

let dialogs = 0;
/** A labelled control of a dialog; the label text stays reachable for the caller. */
const row = (label, control, hint) => h("label", { class: "set-control" }, h("span", {}, label), control, hint && h("small", { class: "form-hint" }, hint));
const choice = (options, value) => {
    const el = h("select", {}, ...options.map(([v, text]) => h("option", { value: v }, text)));
    if (value !== undefined) el.value = value;
    return el;
};
const field = (props = {}) => h("input", { type: "text", autocomplete: "off", required: true, ...props });

/** Ask for a few values. `submit` returns why it did not work, and the dialog stays. */
function ask(title, rows, verb, submit, closed) {
    const before = document.activeElement;
    const error = h("p", { class: "form-error", role: "alert", id: `set-dialog-${++dialogs}`, hidden: true });
    const ok = h("button", { class: "btn btn-primary" }, verb);
    const form = h("form", {}, h("h2", {}, title), ...rows, error,
        h("div", { class: "confirm-actions" }, h("button", { type: "button", class: "btn", onclick: () => dialog.close() }, "Cancel"), ok));
    const dialog = h("dialog", { class: "picker confirm set-dialog", "aria-label": title }, form);
    let done = false;
    // The browser does this for inputs only.
    form.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && e.target.matches("select, input[type=checkbox]")) { e.preventDefault(); form.requestSubmit(); }
    });
    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (ok.disabled) return;
        ok.disabled = true;
        const why = await submit();
        ok.disabled = false;
        if (!why) { done = true; return dialog.close(); }
        error.textContent = why;
        error.hidden = false;
    });
    dialog.addEventListener("close", () => {
        dialog.remove();
        if (!done) closed?.();
        if (before?.isConnected) before.focus({ preventScroll: true });
    });
    document.body.append(dialog);
    dialog.showModal();
    form.querySelector("input, select, textarea")?.focus();
}

/** Label and the internal name suggested from it. */
function naming(what = "Label") {
    const label = field();
    const name = field({ pattern: "\\p{L}[\\p{L}\\p{N}_\\-]*", title: "Letters, digits, _ and -, starting with a letter" });
    let edited = false;
    label.addEventListener("input", () => { if (!edited) name.value = internalName(label.value); });
    name.addEventListener("input", () => { edited = !!name.value; });
    return { label, name, rows: [row(what, label), row("Internal name", name, "Used in the file and the API. It cannot be changed here later.")] };
}

/** Options or a target, for the types that cannot do without. */
function typeExtras(types, type, current = {}) {
    const options = h("textarea", { rows: 4 });
    options.value = (current.options || []).join("\n");
    const target = choice([["*", "Any record type"], ...Object.entries(types).map(([n, t]) => [n, t.label])], current.target);
    const many = h("input", { type: "checkbox" });
    const rows = {
        enum: [row("Options", options, "One per line")],
        relation: [row("Target", target), h("label", { class: "set-check" }, many, h("span", {}, "Many: several links"))],
    };
    const box = h("div");
    const show = () => {
        box.replaceChildren(...(rows[type.value] || []));
        options.required = type.value === "enum";
    };
    type.addEventListener?.("change", show);
    show();
    return {
        box,
        value: () => (type.value === "enum" ? { options: lines(options.value) }
            : type.value === "relation" ? { target: target.value, ...(many.checked && { many: true }) } : {}),
    };
}

/* ── The page ── */

const TOO_LATE = "Too late to undo: something was saved since. Checkpoints has the earlier states.";

// What repeats a value of a control: the heading and the lines of closed rows.
// (The side bar loads itself again, see schemaChanged.)
const REPEATED = "[data-refresh=settings-head], [data-refresh^='summary:']";

// "New type" is in the side bar, also on pages without forms: it goes to the overview first.
let wantsNewType = false;
actions["new-type"] = () => {
    const page = document.querySelector("hb-settings[data-writable]");
    if (page) return page.newType();
    if (document.querySelector("hb-settings")) return toast("schema.yaml is read-only");
    wantsNewType = true;
    navigate("/settings");
};

customElements.define("hb-settings", class extends HTMLElement {
    connectedCallback() {
        const form = this.querySelector(".set-form");
        if (!form) return; // the file cannot be read
        this.form = form;
        this.effects = this.querySelector(".set-effects");
        this.chain = Promise.resolve();
        this.pending = this.generation = this.errors = 0;
        this.read();
        if (!("writable" in this.dataset)) return;
        form.disabled = false;
        // The same listeners each time, so a reconnect adds none.
        for (const type of ["change", "click", "focusout", "keydown", "pointerdown", "dragstart", "dragover", "drop", "dragend"]) this.addEventListener(type, this);
        if (wantsNewType) { wantsNewType = false; this.newType(); }
    }

    handleEvent(e) {
        if (e.type === "change") return this.changed(e.target);
        if (e.type === "pointerdown" || e.type.startsWith("drag") || e.type === "drop") return this.drag(e);
        if (e.type === "keydown") {
            // In a closed list each arrow key or letter would save the next
            // choice, and passing a type drops the options of the one before.
            // An open list has these keys to itself.
            if (CSS.supports("selector(:open)") && e.target.matches("select[data-path]:not(:open)") && !e.ctrlKey && !e.metaKey && !e.altKey
                && (/^(Arrow|Page|Home$|End$)/.test(e.key) || /^\S$/u.test(e.key))) {
                e.preventDefault();
                e.target.showPicker();
            }
            return;
        }
        if (e.type === "focusout") {
            // A value put back after a redraw gets no change event from the browser.
            const el = e.target;
            if (el.dataset.restored !== undefined) return this.changed(el);
            if (this.wanted) setTimeout(() => this.settle());
            return;
        }
        const el = e.target.closest("[data-op]");
        if (el && !el.disabled) this.ops[el.dataset.op].call(this, el, el.dataset.path && JSON.parse(el.dataset.path));
    }

    /** Native drag and drop. A row is picked up at its handle, a tile anywhere. */
    drag(e) {
        if (e.type === "pointerdown") {
            const row = e.target.closest(".set-drag:not(.set-tile)");
            if (row) row.draggable = !!e.target.closest(".set-handle") && !this.form.disabled;
            return;
        }
        const target = e.target.closest?.(".set-drag");
        if (e.type === "dragstart") {
            if (!target?.draggable || this.form.disabled) return;
            this.dragged = target;
            e.dataTransfer.effectAllowed = "move";
            return e.dataTransfer.setData("text/plain", ""); // Firefox drags nothing without
        }
        for (const el of this.querySelectorAll("[data-drop]")) delete el.dataset.drop;
        const from = this.dragged;
        if (e.type === "dragend") { this.dragged = null; return; }
        if (!from || !target || target === from || target.parentElement !== from.parentElement) return;
        e.preventDefault();
        const items = [...from.parentElement.querySelectorAll(":scope > .set-drag")];
        const by = items.indexOf(target) - items.indexOf(from);
        if (e.type === "dragover") { target.dataset.drop = by < 0 ? "before" : "after"; return; }
        // The file is changed one place at a time.
        const step = { op: "move", path: JSON.parse(from.dataset.move), by: Math.sign(by) };
        this.save(() => Array(Math.abs(by)).fill(step), "Moved");
    }

    read() {
        const state = this.querySelector(".settings-state");
        if (!state) return;
        ({ version: this.version, data: this.data, types: this.types } = JSON.parse(state.textContent));
    }

    /* ── Saving: one request after the other ── */

    /** `build` gives the changes when their turn has come. Resolves to "" or the reason. */
    save(build, message, { control, redraw = true, focus, then } = {}) {
        const generation = this.generation;
        this.pending++;
        const run = async () => {
            if (generation !== this.generation) return "The file was changed meanwhile.";
            let changes, result;
            try {
                changes = build();
                if (!changes.length) return this.clear(control), "";
                result = await api("/api/settings/schema", { method: "PATCH", body: { changes, version: this.version } });
            } catch (error) {
                if (error.status === 409) {
                    this.generation++; // what is queued was chosen on the old file
                    toast("Not saved: schema.yaml was changed meanwhile. The page shows the file as it is now.");
                    await this.redraw();
                    return "schema.yaml was changed meanwhile. Try again.";
                }
                this.fail(control, `Not saved: ${error.message}`);
                return error.message;
            }
            const { previous, version } = result;
            ({ version: this.version, data: this.data, types: this.types } = result);
            this.clear(control);
            this.say(result.effects);
            schemaChanged();
            toast(message, () => this.undo(previous, version));
            then?.();
            if (redraw) this.wanted = { focus };
            return "";
        };
        const done = this.chain.then(run).finally(() => { this.pending--; });
        this.chain = done.then(() => this.settle()).catch((error) => toast(error.message));
        return done;
    }

    undo(previous, saved) {
        this.chain = this.chain.then(async () => {
            if (this.version !== saved) return toast(TOO_LATE);
            try {
                await api("/api/settings/schema", { method: "PUT", body: { text: previous, version: saved } });
            } catch (error) { return toast(error.status === 409 ? TOO_LATE : `Not undone: ${error.message}`); }
            schemaChanged();
            // The page may be another by now, or show a type that is gone again.
            const page = document.querySelector("hb-settings");
            if (!page) await refreshPage();
            else if (!(await fetch(location.pathname)).ok) navigate("/settings");
            else {
                page.say([]);
                await page.redraw();
            }
            toast("Schema change undone");
        }).catch((error) => toast(error.message));
    }

    /** What the change does to stored records stays until the next save. */
    say(effects) {
        this.effects.hidden = !effects.length;
        this.effects.replaceChildren(h("div", {}, ...effects.map((line) => h("p", {}, line))),
            h("button", { type: "button", class: "btn btn-sm", onclick: () => { this.effects.hidden = true; } }, "Dismiss"));
    }

    fail(control, message) {
        if (!control) return; // a dialog shows it itself
        if (!control.isConnected) return toast(message);
        this.clear(control);
        if (control.type === "checkbox") control.checked = !control.checked; // not saved: show what is
        const id = `set-error-${++this.errors}`;
        control.closest(".fact, .set-row, section").append(h("small", { class: "form-error", role: "alert", id }, message));
        control.setAttribute("aria-invalid", "true");
        control.setAttribute("aria-describedby", id);
    }

    clear(control) {
        const id = control?.getAttribute("aria-describedby");
        if (!id) return;
        document.getElementById(id)?.remove();
        control.removeAttribute("aria-describedby");
        control.removeAttribute("aria-invalid");
    }

    /* ── Redrawing: only after structural changes ── */

    unsaved(el) {
        return this.contains(el) && el.matches("input:not([type=checkbox]), textarea") && el.value !== (el.dataset.sent ?? el.defaultValue);
    }

    async settle() {
        // Not while something is being typed: its own save comes first.
        if (!this.wanted || this.pending || this.unsaved(document.activeElement)) return;
        const { focus } = this.wanted;
        this.wanted = null;
        await this.redraw(focus);
    }

    async redraw(focus) {
        if (!this.isConnected) return;
        const active = this.contains(document.activeElement) ? document.activeElement : null;
        const key = focus || keyOf(active);
        const open = [...this.querySelectorAll("details[open]")].map((d) => d.dataset.detail);
        // Removed rows are found again by their place in the list.
        const gone = active?.closest(".set-row");
        const place = gone && { list: gone.parentElement.dataset.list, i: [...gone.parentElement.children].indexOf(gone) };
        let kept;
        const keep = (e) => { if (e.target.dataset.key) kept = { key: keyOf(e.target), value: e.target.value }; };
        this.addEventListener("input", keep);
        await refreshPage();
        this.removeEventListener("input", keep);
        this.read();
        for (const d of this.querySelectorAll("details[data-detail]")) if (open.includes(d.dataset.detail)) d.open = true;
        const find = (k) => k && [...this.querySelectorAll("[data-key]")].find((el) => keyOf(el) === k);
        // Typed while the page was being fetched.
        const lost = kept && find(kept.key);
        if (lost && lost.type !== "checkbox" && lost.value !== kept.value) {
            lost.value = kept.value;
            lost.dataset.restored = "";
        }
        // The person went somewhere else meanwhile: leave them there.
        if (document.activeElement !== document.body) return;
        let target = find(lost ? kept.key : key);
        if (target?.disabled) target = target.closest(".set-actions").querySelector("button:not(:disabled)");
        if (!target && place) {
            const list = this.querySelector(`[data-list="${CSS.escape(place.list)}"]`);
            target = list?.children[Math.min(place.i, list.children.length - 1)]?.querySelector("summary, input, select, a, button:not(:disabled)")
                || list?.nextElementSibling;
        }
        for (let d = target?.closest("details"); d; d = d.parentElement.closest("details")) if (!target.matches("summary")) d.open = true;
        target?.focus({ preventScroll: !!find(key) });
    }

    /* ── Controls with data-path ── */

    changed(el) {
        delete el.dataset.restored;
        if (!el.dataset.path) return;
        const path = JSON.parse(el.dataset.path);
        const { kind = "", what } = el.dataset;
        if (kind === "type") return this.changeType(el, path);
        if (kind === "section") return this.changeSection(el, path);
        this.clear(el);
        el.dataset.sent = el.value;
        if (el.validity.badInput) return this.fail(el, "This is not complete yet.");
        let value, build;
        try {
            const text = el.value;
            if (el.type === "checkbox") value = el.checked;
            else if (text.trim() === "") value = undefined;
            else if (el.type === "number" || kind === "number") value = Number(text);
            else if (kind === "boolean") value = text === "true";
            else if (kind === "lines") value = lines(text);
            else if (kind === "json") value = JSON.parse(text);
            else if (kind === "items") value = lines(text).map((s) => typed(at(this.data, path.slice(0, -1))?.item_type, s));
            else if (kind === "relation") {
                const ids = text.split(",").map((s) => s.trim()).filter(Boolean).map((s) => (/^\d+$/.test(s) ? Number(s) : s));
                value = at(this.data, path.slice(0, -1))?.many ? ids : ids.length === 1 ? ids[0] : text;
            } else value = text;
            if (Number.isNaN(value)) return this.fail(el, "This is not a number.");
        } catch { return this.fail(el, "This is not valid JSON."); }

        // Sets of checkboxes are one list in the file.
        if (kind === "ready" || kind === "documentation") {
            const list = path.slice(0, -1);
            const item = path.at(-1);
            build = () => {
                const old = at(this.data, list) ?? (kind === "documentation" ? this.checked(list) : []);
                const next = el.checked ? [...old.filter((v) => v !== item), item] : old.filter((v) => v !== item);
                return put(this.data, list, next.length || kind === "ready" ? next : undefined);
            };
        } else if (path[1] === "coverage") {
            build = () => this.rules((rules) => {
                const [, , i, key, name] = path;
                const rule = rules[i];
                if (key === "where") {
                    const old = rule.where[name];
                    rule.where[name] = typeof old === "number" && value !== undefined ? Number(value) : value;
                    if (value === undefined) delete rule.where[name];
                } else if (value === undefined) delete rule[key];
                else rule[key] = value;
                if (kind === "coverage-entity") {
                    delete rule.where; // conditions on the fields of the other type
                    rule.linked_by = this.linksTo(value)[0]?.[0] ?? rule.linked_by;
                }
            });
        } else if (kind === "collector-entity") {
            build = () => {
                const base = path.slice(0, -1);
                const col = at(this.data, base);
                const fields = this.types[value].fields;
                return [
                    set(path, value),
                    ...Object.entries(col.fields || {}).filter(([, f]) => !(f in fields)).map(([fact]) => remove([...base, "fields", fact])),
                    ...(col.host_field && !(col.host_field in fields) ? [remove([...base, "host_field"])] : []),
                    ...(col.documentation?.some((f) => !(f in fields)) ? [remove([...base, "documentation"])] : []),
                ];
            };
        } else if (kind === "assessment") {
            build = () => {
                const type = path.slice(0, -1);
                const raw = at(this.data, type);
                if (value) return put(this.data, path, { of: "*" });
                if (!raw.assessment) return [];
                // Without a layout of its own the type would be left with no fields.
                const bare = !["information", "enabled_sections", "sections", "fields"].some((k) => k in raw);
                return [remove([...type, "assessment"]), ...(bare ? [set([...type, "information"], {})] : [])];
            };
        } else build = () => put(this.data, path, value);

        // Redraw when other controls depend on this one.
        const redraw = ["ready", "coverage-entity", "collector-entity", "lines", "assessment"].includes(kind)
            || ["target", "many", "item_type"].includes(path.at(-1));
        this.save(build, `${what} saved`, { control: el, redraw, then: () => { if (!redraw) refreshPage(REPEATED); } });
    }

    /** The boxes that are ticked now, for a list the file does not have yet. */
    checked(list) {
        return [...this.querySelectorAll("input[data-kind=documentation]")].filter((box) => box.defaultChecked)
            .map((box) => JSON.parse(box.dataset.path))
            .filter((path) => JSON.stringify(path.slice(0, -1)) === JSON.stringify(list)).map((path) => path.at(-1));
    }

    rules(change) {
        const rules = clone(this.data.checks?.coverage || []);
        change(rules);
        return put(this.data, ["checks", "coverage"], rules.length ? rules : undefined);
    }

    /** The relations that can point to records of this type: [value, text]. */
    linksTo(kind) {
        return Object.entries(this.types).flatMap(([name, t]) => Object.entries(t.fields)
            .filter(([, f]) => f.type === "relation" && (f.target === "*" || f.target === kind))
            .map(([n, f]) => [`${name}.${n}`, `${t.label}: ${f.label}`]));
    }

    changeType(el, path) {
        const old = [...el.options].find((o) => o.defaultSelected)?.value;
        const current = definition(at(this.data, path));
        const next = () => {
            const kept = definition(at(this.data, path));
            for (const key of TYPE_OPTIONS) delete kept[key];
            return { ...kept, type: el.value };
        };
        this.clear(el);
        const run = (extra, control) => this.save(() => [set(path, { ...next(), ...extra })], "Type saved", { control });
        if (el.value !== "enum" && el.value !== "relation") return run({}, el);
        // Nothing is saved before the type has what it needs.
        const extras = typeExtras(this.types, { value: el.value }, current);
        ask(`Change the type of “${current.label || path.at(-1)}”`, [extras.box], "Change type",
            () => run(extras.value()), () => { el.value = old; });
    }

    changeSection(el, path) {
        const name = path.at(-1);
        const to = [...JSON.parse(el.value), name];
        this.save(() => [remove(path), { op: "add", path: to, value: definition(at(this.data, path)) }],
            "Field moved", { control: el, focus: JSON.stringify(["section", to]) });
    }

    /* ── Buttons with data-op ── */

    get ops() {
        const move = (by) => (el, path) => this.save(() => [{ op: "move", path, by }], "Moved", { control: el, focus: keyOf(el) });
        const removed = (what) => `${what} removed`;
        const named = (path) => at(this.data, path)?.label || path.at(-1);
        return {
            up: move(-1),
            down: move(1),
            remove: (el, path) => this.save(() => [remove(path)], removed(named(path)), { control: el }),
            "remove-type": (el, path) => this.save(() => [remove(path)], removed(this.types[path[1]].label),
                { control: el, redraw: false, then: () => navigate("/settings") }),
            "remove-rule": (el, path) => this.save(() => this.rules((rules) => rules.splice(path[2], 1)), removed("Rule"), { control: el }),
            "remove-where": (el, [, , i, , name]) => this.save(() => this.rules((rules) => {
                delete rules[i].where[name];
                if (!Object.keys(rules[i].where).length) delete rules[i].where;
            }), removed("Condition"), { control: el }),
            "auto-columns": (el, path) => this.save(() => put(this.data, path), "List columns saved",
                { control: el, focus: JSON.stringify(["columns", path]) }),
            columns: (el, path) => {
                const type = this.types[path[1]];
                pickColumns(type, [at(this.data, path) ?? []].flat(), (columns) =>
                    this.save(() => put(this.data, path, columns.length ? columns : undefined), "List columns saved", { control: el, focus: keyOf(el) }));
            },
            icon: (el, path) => pick({
                placeholder: "Icon…",
                items: [
                    { name: "Default (box)", icon: "box", value: undefined },
                    ...Object.keys(lucide.icons).map(iconName).map((name) => ({ name, icon: name, value: name })),
                ],
                onPick: (i) => this.save(() => put(this.data, path, i.value), "Icon saved", { control: el, focus: keyOf(el) }),
            }),
            color: (el, path) => pick({
                placeholder: "Colour…",
                items: [
                    { name: "Automatic", icon: "circle-dashed", value: undefined },
                    ...Array.from({ length: 12 }, (_, i) => ({ name: `Colour ${i + 1}`, icon: "square", color: i + 1, value: i + 1 })),
                ],
                onPick: (i) => this.save(() => put(this.data, path, i.value), "Colour saved", { control: el, focus: keyOf(el) }),
            }),
            "new-field": (el, base) => this.newField(el, base),
            "type-menu": (el, path) => pick({
                placeholder: `${this.types[path[1]].plural}…`,
                items: this.moves(el, path, "Move earlier", "Move later"),
            }),
            "section-menu": (el, path) => pick({
                placeholder: `${named(path)}…`,
                items: [
                    { name: "Rename", icon: "pencil", run: () => this.rename(el, path) },
                    ...this.moves(el, path, "Move up", "Move down"),
                    {
                        name: "Remove section", icon: "trash-2", danger: true,
                        run: () => this.save(() => [remove(path)], removed(named(path)),
                            { control: el, focus: JSON.stringify(["new-section", path.slice(0, -1)]) }),
                    },
                ],
            }),
            "new-section": (el, path) => {
                const { label, name, rows } = naming("Section label");
                ask("New section", rows, "New section", () => this.save(
                    () => [{ op: "add", path: [...path, name.value], value: { label: label.value.trim(), fields: {} } }],
                    "Section added", { focus: JSON.stringify(["new-field", [...path, name.value, "fields"]]) }));
            },
            "new-tag": (el, path) => {
                const { label, name, rows } = naming();
                const values = h("textarea", { rows: 3 });
                ask("New tag", [...rows, row("Values", values, "Optional, one per line: High, Medium, Low")], "New tag", () => this.save(
                    () => {
                        const options = lines(values.value);
                        return [{ op: "add", path: [...path, name.value], value: { label: label.value.trim(), ...(options.length && { options }) } }];
                    },
                    "Tag added", { focus: JSON.stringify(["", [...path, name.value, "label"]]) }));
            },
            "new-rule": () => {
                const label = field({ required: false });
                const linkable = Object.entries(this.types).filter(([n]) => this.linksTo(n).length).map(([n, t]) => [n, t.label]);
                if (!linkable.length) return toast("A rule needs a relation field that can point to a record type.");
                const kind = choice(linkable);
                const link = choice(this.linksTo(kind.value));
                kind.addEventListener("change", () => link.replaceChildren(...choice(this.linksTo(kind.value)).childNodes));
                ask("New coverage rule", [row("Label (optional)", label), row("Record type", kind), row("Linked by", link, "The relation these records should be linked from")],
                    "New rule", () => this.save(() => this.rules((rules) => rules.push({
                        ...(label.value.trim() && { label: label.value.trim() }), entity: kind.value, linked_by: link.value,
                    })), "Rule added", { focus: JSON.stringify(["", ["checks", "coverage", this.data.checks?.coverage?.length || 0, "label"]]) }));
            },
            "new-where": (el, [, , i]) => this.newWhere(i),
            "new-collector": (el, path) => {
                const kinds = Object.entries(this.types).filter(([, t]) => !t.junction);
                const kind = choice(kinds.map(([n, t]) => [n, t.label]), kinds.find(([n]) => n === "service")?.[0]);
                ask("Set up the docker collector", [row("Record type", kind, "Each container becomes a record of this type")], "Set up",
                    () => this.save(() => [{ op: "add", path, value: { entity: kind.value, fields: { name: this.types[kind.value].display_field } } }],
                        "Collector added", { focus: JSON.stringify(["", [...path, "entity"]]) }));
            },
        };
    }

    /** The two entries of a menu that move what `el` belongs to. */
    moves(el, path, up, down) {
        const move = (name, glyph, by) => ({ name, icon: glyph, run: () => this.save(() => [{ op: "move", path, by }], "Moved", { control: el, focus: keyOf(el) }) });
        return [el.dataset.first !== "1" && move(up, "arrow-up", -1), el.dataset.last !== "1" && move(down, "arrow-down", 1)].filter(Boolean);
    }

    rename(el, path) {
        const label = field({ value: at(this.data, path)?.label || "", required: false });
        ask("Rename section", [row("Section label", label)], "Rename", () => this.save(
            () => put(this.data, [...path, "label"], label.value.trim() || undefined), "Section label saved", { focus: keyOf(el) }));
    }

    newField(el, base) {
        const { label, name, rows } = naming();
        const type = choice(Object.entries(JSON.parse(this.form.dataset.typeNames)), "string");
        const extras = typeExtras(this.types, type);
        const required = h("input", { type: "checkbox" });
        ask("New field", [...rows, row("Type", type), extras.box, h("label", { class: "set-check" }, required, h("span", {}, "Required"))], "New field",
            () => this.save(() => [{
                op: "add", path: [...base, name.value],
                value: { type: type.value, label: label.value.trim(), ...(required.checked && { required: true }), ...extras.value() },
            }], "Field added", { focus: JSON.stringify(["", [...base, name.value, "label"]]) }));
    }

    newType() {
        const { label, name, rows } = naming();
        const plural = field({ required: false });
        const glyph = h("button", { type: "button", class: "btn" });
        let chosen = "box";
        const show = () => glyph.replaceChildren(icon(chosen), ` ${chosen}`);
        glyph.addEventListener("click", () => pick({
            placeholder: "Icon…", items: Object.keys(lucide.icons).map(iconName).map((n) => ({ name: n, icon: n })),
            onPick: (i) => { chosen = i.name; show(); },
        }));
        show();
        const what = choice([["plain", "Ordinary"], ["junction", "Connects two types"], ["assessment", "Assesses another record"]]);
        const kinds = Object.entries(this.types).filter(([, t]) => !t.junction).map(([n, t]) => [n, t.label]);
        const left = choice(kinds), right = choice(kinds, kinds[1]?.[0]);
        const sides = h("div", { hidden: true }, row("Left", left), row("Right", right));
        const of = choice([["*", "Any record type"], ...Object.entries(this.types).filter(([, t]) => !t.junction && !t.assessment).map(([n, t]) => [n, t.label])]);
        const every = field({ type: "number", min: 1, step: 1, required: false });
        const assesses = h("div", { hidden: true }, row("Assesses", of), row("Repeat every … days (optional)", every));
        what.addEventListener("change", () => {
            sides.hidden = what.value !== "junction";
            assesses.hidden = what.value !== "assessment";
            if (assesses.hidden) every.value = ""; // a hidden, invalid number would block the dialog
        });
        ask("New record type", [...rows, row("Plural (optional)", plural), h("div", { class: "set-control" }, h("span", {}, "Icon"), glyph),
            row("Kind", what), sides, assesses], "New record type", async () => {
            if (what.value === "junction" && left.value === right.value) return "Choose two different types.";
            const value = {
                label: label.value.trim(), ...(plural.value.trim() && { plural: plural.value.trim() }), icon: chosen,
                ...(what.value === "junction" ? {
                    junction: { left: left.value, right: right.value },
                    fields: Object.fromEntries([left.value, right.value].map((t) => [t, { type: "relation", target: t, required: true }])),
                } : what.value === "assessment" ? {
                    assessment: { of: of.value, ...(every.value && { every: Number(every.value) }) },
                    information: {},
                } : { information: {} }),
            };
            const made = name.value;
            return this.save(() => [{ op: "add", path: ["entities", made], value }], "Record type added",
                { redraw: false, then: () => navigate(`/settings/type/${encodeURIComponent(made)}`) });
        });
    }

    newWhere(i) {
        const rule = this.data.checks.coverage[i];
        const fields = this.types[rule.entity].fields;
        const names = Object.keys(fields).filter((n) => !(n in (rule.where || {})) && !["relation", "json", "tags", "list"].includes(fields[n].type));
        const which = choice(names.map((n) => [n, fields[n].label]));
        const box = h("div");
        let value;
        const show = () => {
            const f = fields[which.value];
            value = f.type === "enum" ? choice(f.options.map((o) => [o, o]))
                : f.type === "boolean" ? choice([["true", "Yes"], ["false", "No"]])
                : field({ type: f.type === "number" ? "number" : "text", step: f.type === "number" ? "any" : null });
            box.replaceChildren(row("Value", value));
        };
        which.addEventListener("change", show);
        show();
        ask("Add a condition", [row("Only records where", which), box], "Add condition", () => this.save(
            () => this.rules((rules) => { (rules[i].where ??= {})[which.value] = typed(fields[which.value].type, value.value); }),
            "Condition added", { focus: JSON.stringify(["", ["checks", "coverage", i, "where", which.value]]) }));
    }
});
