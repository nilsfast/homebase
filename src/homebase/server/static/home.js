// The start page's work list. After a row is done, the keyboard is on the next one.
import { actions, copy } from "./app.js";

actions.copy = (el) => copy(el.dataset.text);

customElements.define("hb-todo", class extends HTMLElement {
    // The same object as listener each time, so nothing piles up.
    connectedCallback() {
        this.addEventListener("focusin", this);
        this.addEventListener("hb:saving", this);
        document.addEventListener("hb:refreshed", this);
    }

    disconnectedCallback() { document.removeEventListener("hb:refreshed", this); }

    get rows() { return [...this.querySelectorAll(".todo")]; }

    handleEvent(e) {
        if (e.type === "focusin") this.at = this.rows.indexOf(e.target.closest(".todo"));
        else if (e.type === "hb:saving") {
            const { message } = e.target.dataset;
            if (message) e.detail.message = () => message;
        } else if (this.at >= 0 && document.activeElement === document.body) {
            const rows = this.rows;
            const row = rows[Math.min(this.at, rows.length - 1)];
            const next = row ? row.querySelector("hb-field, button") || row.querySelector("a") : this.querySelector(".home-done");
            next?.focus({ preventScroll: true });
        }
    }
});
