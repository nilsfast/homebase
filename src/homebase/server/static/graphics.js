// The charts of the start page, changed where they are: the same settings bar as
// in documents, plus moving, removing and adding. Without this script they are
// only shown.
import { api, getSchema, h, icon, keys, loadLinks, navigate, pick, pickValue, toast } from "./app.js";
import { blockBar, datedItems, entityItems } from "./blockbar.js";

customElements.define("hb-graphics", class extends HTMLElement {
    connectedCallback() {
        if (this.ready) return;
        this.ready = true;
        this.grid = this.querySelector(".graphics-grid");
        // Going back restores the page with the controls of last time.
        this.querySelectorAll(".cm-block-bar, .graphics-add").forEach((el) => el.remove());
        this.append(h("button", { type: "button", class: "bar-chip graphics-add", onclick: () => this.add() }, icon("plus"), "Add graphic"));
        this.addEventListener("click", (e) => {
            const link = e.target.closest(".cm-block-body a[href^='/']");
            if (!link || e.ctrlKey || e.metaKey || e.shiftKey) return;
            e.preventDefault();
            navigate(link.getAttribute("href"));
        });
        // Its bar stays visible while a menu of it is open.
        this.addEventListener("focusin", (e) => {
            const current = e.target.closest(".graphic");
            this.sections.forEach((s) => s.classList.toggle("current", s === current));
        });
        this.addEventListener("keydown", (e) => {
            const section = e.target.closest(".graphic");
            const step = { ArrowUp: -1, ArrowDown: 1 }[e.key];
            if (!section || !step || !e.altKey) return;
            e.preventDefault();
            this.move(this.sections.indexOf(section), step);
        });
        // Names of linked records, for the filter chips.
        loadLinks().catch(() => {}).then(() => this.sections.forEach((s) => this.decorate(s)));
    }

    get sections() { return [...this.grid.children]; }
    get lines() { return this.sections.map((s) => s.dataset.line); }

    decorate(section) {
        const at = () => this.sections.indexOf(section);
        section.querySelector(":scope > .cm-block-bar")?.remove();
        section.prepend(blockBar(JSON.parse(section.dataset.item || "null"), {
            as: { ...section.querySelector(".chart")?.dataset },
            change: async (next) => {
                try {
                    const { line } = await api(`/api/block?${new URLSearchParams({ item: JSON.stringify(next) })}`);
                    this.replace(at(), line);
                } catch (error) { toast(error.message); }
            },
            record: () => pickValue((line) => this.replace(at(), line)),
            source: () => this.editLine(at()),
            actions: [
                { name: "Move up", icon: "arrow-up", hint: keys("Alt+↑"), run: () => this.move(at(), -1) },
                { name: "Move down", icon: "arrow-down", hint: keys("Alt+↓"), run: () => this.move(at(), 1) },
                { name: "Delete graphic", icon: "trash-2", danger: true, run: () => this.drop(at()) },
            ],
        }));
    }

    draw({ custom, blocks }) {
        // Focus stays on the same button of the same place after a redraw.
        const place = this.sections.indexOf(document.activeElement?.closest(".graphic"));
        const id = document.activeElement?.dataset.id;
        this.toggleAttribute("custom", custom);
        this.grid.replaceChildren(...blocks.map((block) => {
            const body = h("div", { class: "cm-block-body" });
            body.innerHTML = block.html; // rendered and escaped by the server
            return h("section", { class: `graphic cm-block size-${block.size}`, "data-line": block.line, "data-item": JSON.stringify(block.item) }, body);
        }));
        this.sections.forEach((s) => this.decorate(s));
        if (place >= 0 && id) this.focusButton(place, id);
    }

    focusButton(place, id) {
        // The chips arrive once the schema is there.
        getSchema().then(() => setTimeout(() => this.sections[place]?.querySelector(`[data-id="${CSS.escape(id)}"]`)?.focus()));
    }

    async save(lines) {
        try {
            this.draw(await api("/api/graphics", { method: "PUT", body: { lines } }));
            return true;
        } catch (error) {
            toast(error.message);
            return false;
        }
    }

    replace(index, line) { return this.save(this.lines.with(index, line)); }

    async move(index, step) {
        const lines = this.lines;
        const to = index + step;
        if (to < 0 || to >= lines.length) return;
        [lines[index], lines[to]] = [lines[to], lines[index]];
        const id = document.activeElement?.dataset.id || "more";
        if (await this.save(lines)) this.focusButton(to, id);
    }

    async drop(index) {
        // Undo of a change to the suggestions goes back to the suggestions.
        const before = this.hasAttribute("custom") ? this.lines : null;
        const name = this.sections[index]?.querySelector("figcaption")?.textContent || "Graphic";
        if (await this.save(this.lines.toSpliced(index, 1))) toast(`${name} deleted`, () => this.save(before));
    }

    editLine(index) {
        const dialog = pick({
            placeholder: "A command such as {{chart service}}", items: [],
            extra: (q) => (q ? [{ name: "Use this line", icon: "check", run: () => this.replace(index, q) }] : []),
        });
        const input = dialog.querySelector("input");
        input.value = this.lines[index];
        input.dispatchEvent(new Event("input"));
    }

    async add() {
        try {
            const schema = await getSchema();
            const append = async (line) => {
                if (await this.save([...this.lines, line])) this.sections.at(-1)?.scrollIntoView({ block: "nearest" });
            };
            const kinds = entityItems(schema);
            const reset = async () => {
                const before = this.lines;
                if (await this.save(null)) toast("Suggested graphics restored", () => this.save(before));
            };
            pick({
                placeholder: "What should be added?",
                items: [
                    ...kinds.map((e) => ({ ...e, name: `Chart of ${e.name.toLowerCase()}`, group: "Chart", run: () => append(`{{chart ${e.entity}}}`) })),
                    ...datedItems(schema).map((e) => ({ ...e, name: `Lifecycle of ${e.name.toLowerCase()}`, group: "Chart", run: () => append(`{{chart ${e.entity} as:lifecycle size:large}}`) })),
                    ...kinds.map((e) => ({ ...e, name: `Table of ${e.name.toLowerCase()}`, group: "Table", run: () => append(`{{table ${e.entity}}}`) })),
                    { name: "Value of a record", icon: "tag", group: "Value", run: () => pickValue(append) },
                    ...(this.hasAttribute("custom") ? [{ name: "Back to the suggested graphics", icon: "rotate-ccw", group: "Start over", run: reset }] : []),
                ],
            });
        } catch (error) { toast(error.message); }
    }
});
