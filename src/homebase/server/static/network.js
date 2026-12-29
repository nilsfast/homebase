// The network graph: the nodes and lines come from the server, d3-force says where
// they go. Zooming, moving and selecting are those of the other graph.
import { forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY } from "./d3-force.js";
import { Graph } from "./graph.js";

const SIDE = 90, ABOVE = 50, BELOW = 80; // room around the middle of a node, for its name
const CLEAR = 60; // between a node and a line that is not its own
const LABEL_W = 90, LABEL_H = 18;

/** A d3 force. A line that runs under a node looks like a link to it, so nodes and
    lines that are not theirs push each other away, and so do the labels. */
function keepClear(links, spots) {
    const push = (link, x, y) => {
        for (const end of [link.source, link.target]) { end.vx += x; end.vy += y; }
    };
    return () => {
        links.forEach((link, i) => {
            const { source: a, target: b } = link, ex = b.x - a.x, ey = b.y - a.y;
            for (const spot of spots) {
                if (spot === a || spot === b) continue;
                const t = ((spot.x - a.x) * ex + (spot.y - a.y) * ey) / (ex * ex + ey * ey || 1);
                if (t <= 0 || t >= 1) continue;
                const x = spot.x - a.x - t * ex, y = spot.y - a.y - t * ey, off = Math.hypot(x, y) || 1;
                if (off >= CLEAR) continue;
                const much = 0.3 * (CLEAR - off) / off;
                spot.vx += x * much;
                spot.vy += y * much;
                push(link, -x * much / 2, -y * much / 2);
            }
            for (const other of links.slice(0, i)) {
                const x = (a.x + b.x - other.source.x - other.target.x) / 2, y = (a.y + b.y - other.source.y - other.target.y) / 2;
                if (Math.abs(x) >= LABEL_W || Math.abs(y) >= LABEL_H) continue;
                const much = 0.3 * (LABEL_H - Math.abs(y)) * (y < 0 ? -1 : 1);
                push(link, 0, much);
                push(other, 0, -much);
            }
        });
    };
}

customElements.define("hb-network", class extends Graph {
    connectedCallback() {
        const svg = this.querySelector(".graph-view > svg");
        if (!svg) return;
        this.spots = new Map([...svg.querySelectorAll("[data-key]")].map((el) => [el.dataset.key, { el }]));
        // A line and its label have the same two ends.
        this.lines = [...svg.querySelectorAll(".graph-line")].map((el) => ({
            el, source: this.spots.get(el.dataset.by), target: this.spots.get(el.dataset.needed),
        }));
        const spots = [...this.spots.values()];
        const links = this.lines.filter(({ el }) => el.localName === "line").map(({ source, target }) => ({ source, target }));
        // d3 uses no real chance: the same inventory gives the same picture.
        this.springs = forceSimulation(spots)
            .force("link", forceLink(links).distance(180))
            .force("push", forceManyBody().strength(-1500))
            .force("collide", forceCollide(56))
            .force("clear", keepClear(links, spots))
            .force("x", forceX().strength(0.05))
            .force("y", forceY().strength(0.09)) // screens are wide
            .stop()
            .tick(300);
        this.springs.on("tick", () => this.draw()).on("end", () => this.frame());
        this.draw();
        const box = this.bounds();
        svg.setAttribute("viewBox", box.join(" "));
        super.connectedCallback();
        this.zoom(Math.min(Math.max(this.fitting(), 0.6), 1));
        this.view.scrollTo((this.view.scrollWidth - this.view.clientWidth) / 2, (this.view.scrollHeight - this.view.clientHeight) / 2);
    }

    disconnectedCallback() { this.springs?.stop(); }

    draw() {
        for (const { el, x, y } of this.spots.values()) el.setAttribute("transform", `translate(${x.toFixed(1)} ${y.toFixed(1)})`);
        for (const { el, source: a, target: b } of this.lines) {
            const at = el.localName === "line" ? { x1: a.x, y1: a.y, x2: b.x, y2: b.y } : { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 + 4 };
            for (const [name, value] of Object.entries(at)) el.setAttribute(name, value.toFixed(1));
        }
    }

    /** x, y, width and height of everything. */
    bounds() {
        const spots = [...this.spots.values()], xs = spots.map((s) => s.x), ys = spots.map((s) => s.y);
        const x = Math.min(...xs) - SIDE, y = Math.min(...ys) - ABOVE;
        return [x, y, Math.max(...xs) + SIDE - x, Math.max(...ys) + BELOW - y].map(Math.round);
    }

    /** Fit the picture around the nodes after they moved, which stay where they are on screen. */
    frame() {
        const before = this.svg.getScreenCTM(), [x, y, width, height] = this.bounds();
        this.svg.setAttribute("viewBox", `${x} ${y} ${width} ${height}`);
        this.size = { width, height };
        this.svg.setAttribute("width", width * this.scale);
        this.svg.setAttribute("height", height * this.scale);
        const after = this.svg.getScreenCTM();
        this.view.scrollBy(after.e - before.e, after.f - before.f);
    }

    /* ── Drag a node; the springs pull the others along ── */

    /** Where the pointer is, in units of the picture. */
    place(e) { return new DOMPoint(e.clientX, e.clientY).matrixTransform(this.svg.getScreenCTM().inverse()); }

    onpointerdown(e) {
        super.onpointerdown(e);
        const node = e.target.closest("[data-key]");
        if (!node || e.button !== 0 || !e.isPrimary) return;
        this.from = null; // not the whole picture
        this.held = { spot: this.spots.get(node.dataset.key), x: e.clientX, y: e.clientY };
    }

    onpointermove(e) {
        if (!this.held) return super.onpointermove(e);
        if (!e.isPrimary) return;
        const { spot, x, y } = this.held;
        if (!this.dragged) {
            if (Math.hypot(e.clientX - x, e.clientY - y) < 5) return;
            this.dragged = true;
            this.view.setPointerCapture(e.pointerId);
            this.view.classList.add("dragging");
            this.springs.alphaTarget(0.3).restart();
        }
        ({ x: spot.fx, y: spot.fy } = this.place(e));
    }

    onpointerup() {
        super.onpointerup();
        if (!this.held) return;
        this.held.spot.fx = this.held.spot.fy = null;
        this.held = null;
        this.springs.alphaTarget(0);
    }
});
