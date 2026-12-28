// The frame around every page: side bar and the phone's bottom bar.
import { actions, getSchema, keys, navigate, newRecord, pick, sidebarPages } from "./app.js";

function toggleSidebar() {
    const root = document.documentElement;
    const hide = root.dataset.sidebar !== "hidden";
    if (hide) root.dataset.sidebar = "hidden";
    else delete root.dataset.sidebar;
    try { localStorage.setItem("homebase-sidebar", hide ? "hidden" : "shown"); } catch { /* not remembered */ }
    // The button that was used is gone now; the keyboard goes on from its counterpart.
    if (document.activeElement === document.body || document.activeElement?.closest(".sidebar, .sidebar-show")) {
        document.querySelector(hide ? ".sidebar-show" : ".sidebar-hide").focus();
    }
}

/** "light", "dark" or "" for what the system says. Kept in this browser. */
function setTheme(theme) {
    const root = document.documentElement;
    if (theme) root.dataset.theme = theme;
    else delete root.dataset.theme;
    try {
        if (theme) localStorage.setItem("homebase-theme", theme);
        else localStorage.removeItem("homebase-theme");
    } catch { /* not remembered */ }
    showTheme();
}
const themes = [...document.querySelectorAll(".theme-switch button")];
function showTheme() {
    for (const b of themes) b.setAttribute("aria-pressed", b.dataset.value === (document.documentElement.dataset.theme || ""));
}
showTheme();

const kinds = async () => Object.values((await getSchema()).entities).filter((e) => !e.junction);
// The schema cannot be read: the start page lists everything too.
const home = () => navigate("/");

Object.assign(actions, {
    sidebar: toggleSidebar,
    theme: (el) => setTheme(el.dataset.value),
    "leave-settings": (el) => navigate(el.getAttribute("href")),
    create: () => kinds().then((all) => pick({
        placeholder: "New…",
        items: [
            { name: "New document", icon: "file-plus", run: () => navigate("/document/new") },
            ...all.map((e) => ({ name: `New ${e.label.toLowerCase()}`, icon: e.icon, color: e.color_id, run: () => newRecord(e.name) })),
        ],
    }), home),
    more: () => kinds().then((all) => pick({
        placeholder: "Go to…",
        items: [
            ...all.map((e) => ({
                name: e.plural, icon: e.icon, color: e.color_id, hint: document.getElementById(`count-${e.name}`)?.textContent,
                run: () => navigate(`/inventory/${e.name}`),
            })),
            { name: "Handbook", icon: "heart-handshake", color: 1, run: () => navigate("/handbook") },
            ...sidebarPages("[data-pinned]"),
            ...sidebarPages(),
            document.querySelector(".logout") && { name: "Log out", icon: "log-out", run: () => document.querySelector(".logout").requestSubmit() },
            {
                name: "Theme", icon: "sun-moon",
                run: () => pick({
                    placeholder: "Theme…",
                    items: themes.map((b) => ({
                        name: b.title, icon: { light: "sun", dark: "moon" }[b.dataset.value] || "monitor",
                        hint: b.getAttribute("aria-pressed") === "true" ? "Now" : "", run: () => setTheme(b.dataset.value),
                    })),
                }),
            },
        ].filter(Boolean),
    }), home),
});

// Ctrl+\ as in Notion; by key position too, for keyboards without that key.
document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && (e.key === "\\" || e.code === "Backslash")) {
        e.preventDefault();
        toggleSidebar();
    }
});
for (const el of document.querySelectorAll(".sidebar-hide, .sidebar-show")) el.title = el.title.replace("Ctrl+\\", keys("Ctrl+\\"));
