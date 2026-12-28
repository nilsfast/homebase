// The Checks page. After a task is done, the keyboard is on the next one.
import { actions, api, pick, refreshPage, toast } from "./app.js";

async function save(url, field, value, message, undo) {
    try {
        await api(url, { method: "PUT", body: { [field]: value } });
        await refreshPage();
        toast(message, undo);
    } catch (error) { toast(`Not saved: ${error.message}`); }
}

/** "Mark as reviewed": today, by the clock of whoever reviewed it. */
actions.reviewed = ({ dataset: { url, name, old } }) => {
    const today = new Date().toLocaleDateString("sv"); // YYYY-MM-DD
    return save(url, "last_reviewed", today, `${name} reviewed`,
        () => save(url, "last_reviewed", old || null, `${name}: review undone`));
};

/** "Renew": today, or the stored date plus a month, quarter, half year or year. */
actions.renew = ({ dataset: { url, field, label, name, old, choices } }) => pick({
    placeholder: `${label}: from ${old}`,
    items: JSON.parse(choices).map((c) => ({ ...c, icon: c.name === "Today" ? "calendar-check" : "calendar-plus" })),
    onPick: (item) => save(url, field, item.value, `${name}: ${item.hint}`,
        () => save(url, field, old, `${name}: date restored`)),
});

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
