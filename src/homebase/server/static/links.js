// The connections of a record as a tree that opens to the right: a record, its
// kinds of connection with their number, the records behind one of them, and so on.
import { api, h, icon, navigate, toast } from "./app.js";

const MOST = 12; // records shown before "Show all"
const SVG = "http://www.w3.org/2000/svg";
const known = (record) => `${record.type}/${record.id}`;

customElements.define("hb-links", class extends HTMLElement {
    connectedCallback() {
        const start = JSON.parse(this.dataset.start);
        if (!start.groups.length) return;
        this.loaded = new Map([[known(start), start]]);
        this.start = start;
        this.path = []; // what is open: a group (number), a record ("type/id"), a group, …
        this.past = [];
        this.future = [];
        this.all = new Set(); // columns that show everything
        this.canvas = h("div", { class: "links-canvas" });
        this.view = h("div", { class: "links-view", tabindex: "0", role: "group", "aria-label": `Connections of ${start.name}` }, this.canvas);
        this.back = h("button", { type: "button", class: "icon-button", title: "Back", "aria-label": "Back", onclick: () => this.step(this.past, this.future) }, icon("chevron-left"));
        this.forward = h("button", { type: "button", class: "icon-button", title: "Forward", "aria-label": "Forward", onclick: () => this.step(this.future, this.past) }, icon("chevron-right"));
        this.replaceChildren(h("div", { class: "links-steps" }, this.back, this.forward), this.view);
        this.watch = new ResizeObserver(() => this.connect());
        this.watch.observe(this.canvas);
        this.draw();
    }

    disconnectedCallback() { this.watch?.disconnect(); }

    step(from, to) {
        if (!from.length) return;
        to.push(this.path);
        this.path = from.pop();
        this.draw();
    }

    /** Open one thing of a column, which closes what was open there; again closes it. */
    async open(level, value) {
        const closing = this.path[level] === value;
        const path = [...this.path.slice(0, level), ...(closing ? [] : [value])];
        const before = this.path;
        if (typeof value === "string" && !this.loaded.has(value)) {
            try { this.loaded.set(value, await api(`/api/connections/${value}`)); } catch (error) { return toast(error.message); }
            if (this.path !== before) return; // something else was clicked meanwhile
        }
        this.past.push(before);
        this.future = [];
        this.path = path;
        this.draw(!closing);
    }

    draw(opened = false) {
        const focus = this.contains(document.activeElement) && document.activeElement.dataset.at;
        const columns = [h("div", { class: "links-column" }, this.record(this.start))];
        let groups = this.start.groups, records;
        for (let level = 0; level <= this.path.length; level++) {
            const chosen = this.path[level];
            if (level % 2 === 0) {
                columns.push(h("div", { class: "links-column" }, groups.length
                    ? groups.map((g, i) => h("button", {
                        type: "button", class: `links-pill links-c${g.color}`, "data-at": `${level}:${i}`, "aria-expanded": String(chosen === i),
                        onclick: () => this.open(level, i),
                    }, h("small", {}, g.label), " ", g.count))
                    : h("span", { class: "links-none" }, "No connections")));
                records = groups[chosen]?.records;
            } else {
                // The way here stays visible, also behind "Show all".
                const shut = records.length > MOST && !this.all.has(this.path.slice(0, level).join());
                const shown = shut ? records.filter((r, i) => i < MOST || known(r) === chosen) : records;
                columns.push(h("div", { class: "links-column" },
                    shown.map((r) => this.record(r, level, chosen === known(r))),
                    shut && h("button", { type: "button", class: "links-more", "data-at": `${level}:more`, onclick: () => { this.all.add(this.path.slice(0, level).join()); this.draw(); } }, `Show all ${records.length}`)));
                groups = this.loaded.get(chosen)?.groups;
            }
        }
        this.lines = document.createElementNS(SVG, "svg");
        this.lines.setAttribute("aria-hidden", "true");
        this.canvas.replaceChildren(this.lines, ...columns);
        this.back.disabled = !this.past.length;
        this.forward.disabled = !this.future.length;
        window.lucide?.createIcons();
        this.connect();
        if (focus) this.querySelector(`[data-at="${CSS.escape(focus)}"]`)?.focus({ preventScroll: true });
        if (opened) this.view.scrollTo({ left: this.view.scrollWidth, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    }

    /** A record: its name opens its connections, its icon the page. */
    record(r, level, open) {
        const name = [r.name, r.notes && h("small", {}, ` ${r.notes}`)];
        return h("span", { class: `links-record links-c${r.color}`, "data-open": open ? "" : null },
            h("a", {
                href: r.url, title: `Open ${r.name}`, "aria-label": `Open ${r.name}`,
                onclick: (e) => {
                    if (e.ctrlKey || e.metaKey || e.shiftKey) return;
                    e.preventDefault();
                    navigate(r.url);
                },
            }, icon(r.icon, r.color)),
            level == null ? h("strong", {}, name)
                : h("button", { type: "button", "data-at": `${level}:${known(r)}`, "aria-expanded": String(open), onclick: () => this.open(level, known(r)) }, name));
    }

    /** Curves from what is open in each column to everything in the next. */
    connect() {
        const at = this.canvas.getBoundingClientRect();
        const columns = [...this.canvas.querySelectorAll(".links-column")];
        const isOpen = (el) => el.matches("[data-open], [aria-expanded=true]");
        const paths = [];
        columns.slice(1).forEach((column, i) => {
            const from = i ? [...columns[i].children].find(isOpen) : columns[0].firstChild;
            if (!from) return;
            const a = from.getBoundingClientRect();
            const edge = columns[i].getBoundingClientRect().right - at.left; // clear of wider neighbours
            for (const el of column.children) {
                const b = el.getBoundingClientRect();
                const [x1, y1, x2, y2] = [a.right - at.left, a.top + a.height / 2 - at.top, b.left - at.left, b.top + b.height / 2 - at.top];
                const path = document.createElementNS(SVG, "path");
                path.setAttribute("d", `M${x1} ${y1}H${edge}C${(edge + x2) / 2} ${y1} ${(edge + x2) / 2} ${y2} ${x2} ${y2}`);
                if (isOpen(el)) path.setAttribute("class", `open ${[...el.classList].at(-1)}`);
                paths.push(path);
            }
        });
        // Open ones last, on top of the others.
        this.lines.replaceChildren(...paths.sort((a, b) => a.classList.length - b.classList.length));
    }
});
