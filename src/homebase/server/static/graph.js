// The graph page. The server draws it; this adds zooming, dragging and
// "what stops working without it?". Scrolling moves the picture, so touch,
// wheel and arrow keys work by themselves.
import { h, navigate } from "./app.js";

const SMALLEST = 0.2, LARGEST = 2;
const READABLE = 0.9; // the first view never goes below this; it scrolls instead

/** Everything reachable from `start`, as [direct, further along]. */
function reach(start, steps) {
    const seen = new Set([start]);
    const rounds = [];
    for (let at = [start]; at.length; ) {
        at = at.flatMap((key) => steps.get(key) || []).filter((key) => !seen.has(key) && seen.add(key));
        rounds.push(at);
    }
    return [rounds[0], rounds.slice(1).flat()];
}

customElements.define("hb-graph", class extends HTMLElement {
    // Listeners sit on this element and what is in it, and go away with it.
    connectedCallback() {
        this.view = this.querySelector(".graph-view");
        if (!this.view) return;
        this.svg = this.view.querySelector("svg");
        this.panel = this.querySelector(".graph-panel");
        const { width, height } = this.svg.viewBox.baseVal;
        this.size = { width, height };
        this.nodes = new Map([...this.svg.querySelectorAll("[data-key]")].map((el) => [el.dataset.key, el]));
        this.needs = new Map();
        this.neededBy = new Map([...this.nodes.keys()].map((key) => [key, []]));
        for (const [key, el] of this.nodes) {
            const needs = el.dataset.needs.split(" ").filter((k) => this.nodes.has(k));
            this.needs.set(key, needs);
            for (const other of needs) this.neededBy.get(other).push(key);
        }
        for (const type of ["click", "keydown", "dragstart"]) this.addEventListener(type, this);
        for (const type of ["pointerdown", "pointermove", "pointerup", "pointercancel", "focusin"]) this.view.addEventListener(type, this);
        for (const type of ["wheel", "touchstart", "touchmove"]) this.view.addEventListener(type, this, { passive: false });
        this.select(null); // Back may bring an old highlight along
        this.zoom(Math.min(Math.max(this.fitting(), READABLE), 1));
    }

    handleEvent(e) { this[`on${e.type}`](e); }

    /* ── Zoom and move ── */

    fitting() {
        return Math.min(this.view.clientWidth / this.size.width, this.view.clientHeight / this.size.height);
    }

    /** Zoom, keeping the point (x, y) of the view where it is. */
    zoom(scale, x = this.view.clientWidth / 2, y = this.view.clientHeight / 2) {
        const old = this.scale || 1;
        this.scale = Math.min(Math.max(scale, Math.min(SMALLEST, this.fitting())), LARGEST);
        const left = (this.view.scrollLeft + x) * (this.scale / old) - x;
        const top = (this.view.scrollTop + y) * (this.scale / old) - y;
        this.svg.setAttribute("width", this.size.width * this.scale);
        this.svg.setAttribute("height", this.size.height * this.scale);
        this.view.scrollTo(left, top);
    }

    step(way) {
        if (way === "fit") this.zoom(Math.min(this.fitting(), 1));
        else this.zoom(this.scale * (way === "in" ? 1.25 : 0.8));
    }

    at(e) {
        const box = this.view.getBoundingClientRect();
        return [e.clientX - box.left, e.clientY - box.top];
    }

    onwheel(e) {
        // Also what pinching on a touchpad sends. A plain wheel scrolls.
        if (!e.ctrlKey && !e.metaKey) return;
        e.preventDefault();
        const pixels = e.deltaMode ? e.deltaY * 16 : e.deltaY;
        this.zoom(this.scale * Math.exp(-Math.min(Math.max(pixels, -60), 60) / 200), ...this.at(e));
    }

    pinch({ touches: [a, b] }) {
        const middle = { clientX: (a.clientX + b.clientX) / 2, clientY: (a.clientY + b.clientY) / 2 };
        return { apart: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY) || 1, point: this.at(middle) };
    }

    ontouchstart(e) {
        if (e.touches.length === 2) this.pinched = { ...this.pinch(e), scale: this.scale };
    }

    ontouchmove(e) {
        if (e.touches.length !== 2 || !this.pinched) return;
        e.preventDefault();
        const { apart, point } = this.pinch(e);
        const [x, y] = this.pinched.point;
        this.view.scrollBy(x - point[0], y - point[1]);
        this.pinched.point = point;
        this.zoom(this.pinched.scale * (apart / this.pinched.apart), ...point);
    }

    onpointerdown(e) {
        this.dragged = false;
        // Focus arrives before the click; remember what was selected until now.
        this.before = this.selected;
        this.pressed = true;
        if (e.pointerType === "mouse" && e.button === 0) this.from = { x: e.clientX, y: e.clientY, left: this.view.scrollLeft, top: this.view.scrollTop };
    }

    onpointermove(e) {
        if (!this.from) return;
        const x = e.clientX - this.from.x, y = e.clientY - this.from.y;
        if (!this.dragged && Math.hypot(x, y) < 5) return;
        if (!this.dragged) this.view.setPointerCapture(e.pointerId);
        this.dragged = true;
        this.view.classList.add("dragging");
        this.view.scrollTo(this.from.left - x, this.from.top - y);
    }

    onpointerup() {
        this.from = null;
        this.pressed = false;
        this.view.classList.remove("dragging");
    }

    onpointercancel() { this.onpointerup(); }

    ondragstart(e) { e.preventDefault(); }

    /* ── Select ── */

    onfocusin(e) {
        // By keyboard. With a pointer the click decides, after a possible drag.
        const node = e.target.closest("[data-key]");
        if (node && !this.pressed) this.select(node.dataset.key);
    }

    onclick(e) {
        const zoom = e.target.closest("[data-zoom]");
        if (zoom) return this.step(zoom.dataset.zoom);
        const jump = e.target.closest("[data-jump]");
        if (jump) return this.show(jump.dataset.jump);
        if (!this.view.contains(e.target)) return;
        const node = e.target.closest("[data-key]");
        if (this.dragged) {
            this.dragged = false;
            return e.preventDefault();
        }
        if (!node) return this.select(null);
        if (e.ctrlKey || e.metaKey || e.shiftKey) return;
        e.preventDefault();
        // Enter opens; a pointer selects first and opens the second time.
        if (e.detail === 0 || this.before === node.dataset.key) navigate(node.getAttribute("href"));
        else this.select(node.dataset.key);
    }

    onkeydown(e) {
        if (e.ctrlKey || e.metaKey || e.altKey) return;
        const way = { "+": "in", "=": "in", "-": "out", 0: "fit" }[e.key];
        if (way) this.step(way);
        else if (e.key === "Escape" && this.selected) {
            if (this.panel.contains(document.activeElement)) this.view.focus({ preventScroll: true });
            this.select(null);
        } else return;
        e.preventDefault();
    }

    show(key) {
        this.select(key);
        const node = this.nodes.get(key);
        node.focus({ preventScroll: true });
        const [box, view] = [node.getBoundingClientRect(), this.view.getBoundingClientRect()];
        // Above the middle: the panel covers the lower part.
        this.view.scrollBy(box.x + box.width / 2 - view.x - view.width / 2, box.y - view.y - view.height / 4);
    }

    select(key) {
        this.selected = key;
        const [needs, needsFurther] = key ? reach(key, this.needs) : [[], []];
        const [stops, stopsFurther] = key ? reach(key, this.neededBy) : [[], []];
        const up = new Set([...needs, ...needsFurther]), down = new Set([...stops, ...stopsFurther]);
        this.svg.classList.toggle("selecting", !!key);
        for (const [k, el] of this.nodes) {
            el.classList.toggle("selected", k === key);
            el.classList.toggle("needed", up.has(k));
            el.classList.toggle("stops", down.has(k));
        }
        const within = (set, line) => [line.dataset.from, line.dataset.to].every((k) => k === key || set.has(k));
        for (const line of this.svg.querySelectorAll(".graph-line")) {
            const follows = key && !("tie" in line.dataset);
            const tied = key && !follows && [line.dataset.from, line.dataset.to].includes(key);
            line.classList.toggle("needed", !!(tied || (follows && within(up, line))));
            line.classList.toggle("stops", !!(follows && within(down, line)));
        }
        this.panel.hidden = !key;
        if (key) this.describe(this.nodes.get(key), needs, needsFurther, stops, stopsFurther);
    }

    describe(node, needs, needsFurther, stops, stopsFurther) {
        const names = (keys) => keys.map((k) => h("button", { type: "button", class: "graph-jump", "data-jump": k }, this.nodes.get(k).dataset.name));
        const row = (label, keys, cls) => keys.length > 0 && h("p", { class: cls }, h("strong", {}, label), " ", names(keys));
        const { name, notes, more } = node.dataset;
        const total = stops.length + stopsFurther.length;
        this.panel.replaceChildren(...[
            h("div", { class: "graph-panel-head" },
                h("strong", {}, name, notes && h("span", { class: "graph-label" }, ` ${notes}`)),
                h("a", { class: "btn btn-sm", href: node.getAttribute("href") }, "Open"),
                h("button", { type: "button", class: "btn btn-sm btn-ghost", title: "Clear (Esc)", onclick: () => this.select(null) }, "Clear")),
            more && h("p", { class: "stops" }, h("strong", {}, "Also stops, not in this picture:"), ` ${more}`),
            total ? row(`Stops working without it (${total}):`, stops, "stops") : !more && h("p", {}, "Nothing else is known to need it."),
            row("and after that:", stopsFurther, "stops"),
            row(`Needs (${needs.length + needsFurther.length}):`, needs, "needed"),
            row("which need:", needsFurther, "needed"),
        ].filter(Boolean));
    }
});
