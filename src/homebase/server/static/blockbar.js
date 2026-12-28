// The settings bar above a live table, value or chart: the same one in documents
// (editor.js) and on the start page (graphics.js). The server writes the command
// line, so the bar only changes items.
import { getSchema, h, icon, pick, pickColumns, pickFilter, pickFilterValue, shown } from "./app.js";

export const entityItems = (schema) => Object.values(schema.entities).filter((e) => !e.junction)
    .map((e) => ({ name: e.plural, icon: e.icon, color: e.color_id, entity: e.name }));

const chipButton = (id, label, onclick, iconName, props = {}) =>
    h("button", { type: "button", class: "bar-chip", "data-id": id, onclick, ...props }, iconName && icon(iconName), label);

const filterChips = (entity, item, change) => [
    ...Object.entries(item.where).map(([name, value]) => {
        const label = entity.fields[name]?.label || name;
        return h("span", { class: "bar-filter" },
            chipButton(`filter-${name}`, `${label}: ${shown(entity.fields[name], value)}`, () => pickFilterValue(entity, name, (v) => change({ ...item, where: { ...item.where, [name]: v } }))),
            h("button", { type: "button", "aria-label": `Remove filter ${label}`, "data-id": `remove-${name}`, onclick: () => {
                const { [name]: _, ...rest } = item.where;
                change({ ...item, where: rest });
            } }, icon("x")));
    }),
    chipButton("filter", "Filter", () => pickFilter(entity, (name, v) => change({ ...item, where: { ...item.where, [name]: v } }), Object.keys(item.where)), "list-filter"),
];

/** Record types that have something to draw a lifecycle from. */
export const datedItems = (schema) => entityItems(schema)
    .filter((e) => Object.values(schema.entities[e.entity].fields).some(isDate));

/* ── Charts ──────────────────────────────── */

const FORMS = {
    bar: ["Bars", "bar-chart-horizontal"], column: ["Columns", "chart-column"], donut: ["Donut", "chart-pie"],
    number: ["Number", "hash"], timeline: ["Timeline", "calendar-clock"], lifecycle: ["Lifecycle", "chart-gantt"], map: ["Map", "network"],
};
const COLORS = ["blue", "green", "yellow", "violet", "pink", "orange", "aqua", "red"];
const SIZES = ["small", "medium", "large"];
const capital = (word) => word[0].toUpperCase() + word.slice(1);
const isDate = (f) => f?.type === "date" || f?.type === "datetime";

/** The item without what is unset, or what its form cannot use. */
function fit(entity, item) {
    const next = Object.fromEntries(Object.entries(item).filter(([, v]) => v != null && v !== ""));
    const drop = (...names) => names.forEach((n) => delete next[n]);
    const by = entity.fields[next.by?.split("/")[0]];
    if (next.form === "number") drop("by", "split", "sort", "limit");
    if (next.form === "timeline") { drop("split", "sum", "avg", "sort"); if (by && !isDate(by)) drop("by"); }
    if (next.form === "map") { drop("split", "sum", "avg"); if (by && by.type !== "relation") drop("by"); }
    if (next.form === "lifecycle") {
        drop("split", "sum", "avg");
        if (by && by.type !== "enum") drop("by");
        if (next.sort === "value") drop("sort");
    } else {
        drop("from", "to");
        if (next.sort === "from" || next.sort === "to") drop("sort");
    }
    if (next.form === "donut") drop("split", "avg");
    if (next.avg) drop("split");
    return next;
}

/** Fields a chart can group by, as picker rows. */
function groupItems(entity, form) {
    return Object.entries(entity.fields).flatMap(([name, f]) => {
        if (form === "lifecycle" ? f.type !== "enum" : form === "timeline" ? !isDate(f) : form === "map" ? f.type !== "relation" : ["markdown", "json"].includes(f.type)) return [];
        if (isDate(f) && form !== "timeline") return ["month", "year"].map((p) => ({ name: `${f.label}, by ${p}`, icon: "calendar", value: `${name}/${p}` }));
        return [{ name: f.label, icon: "tag", value: name }];
    });
}

/** The chips of a chart, and the rarer settings that live behind "…". */
function chartChips(schema, entity, item, change, as) {
    const form = item.form || as.form || "bar";
    const byName = item.by || as.by || "";
    const by = entity.fields[byName.split("/")[0]];
    const set = (changes) => change(fit(entity, { ...item, ...changes }));
    const choose = (placeholder, items, key) => () => pick({ placeholder, items, onPick: (i) => set({ [key]: i.value }) });
    const rows = (values, chosen) => values.map((v) => ({ name: capital(v), icon: v === chosen ? "check" : "circle", value: v }));
    const numbers = Object.entries(entity.fields).filter(([, f]) => f.type === "number");
    const measure = item.sum ? `Sum of ${entity.fields[item.sum]?.label}` : item.avg ? `Average of ${entity.fields[item.avg]?.label}` : "Count";
    const limit = () => pick({
        placeholder: "Show at most how many? Type a number",
        items: [{ name: "Automatic", icon: "eraser", value: null }, ...[5, 10, 20, 50].map((n) => ({ name: String(n), icon: n === item.limit ? "check" : "circle", value: n }))],
        extra: (q) => (/^\d{1,3}$/.test(q) ? [{ name: `Show ${q}`, icon: "check", value: +q }] : []),
        onPick: (i) => set({ limit: i.value }),
    });
    const title = () => pick({
        placeholder: "Type a title",
        items: [{ name: "Automatic title", icon: "eraser", run: () => set({ title: null }) }],
        extra: (q) => (q && q.length <= 120 ? [{ name: `Call it “${q}”`, icon: "check", run: () => set({ title: q }) }] : []),
    });
    const more = [
        ["bar", "column"].includes(form) && !item.avg && ["Split by…", "columns-3", choose("Split each bar by…",
            [{ name: "No split", icon: "eraser", value: null }, ...groupItems(entity, form)], "split")],
        form === "lifecycle" && ["Order…", "arrow-down-up", choose("In which order?",
            [{ name: "By start", value: "from" }, { name: "By end", value: "to" }, { name: "By name", value: "name" }], "sort")],
        ["bar", "column", "donut", "map"].includes(form) && ["Order…", "arrow-down-up", choose("In which order?",
            [{ name: "Automatic", value: null }, { name: form === "map" ? "Most links first" : "Largest first", value: "value" }, { name: "By name", value: "name" }], "sort")],
        form !== "number" && ["Show at most…", "list-end", limit],
        ["Title…", "type", title],
        (["bar", "column", "timeline"].includes(form) && !item.split || form === "lifecycle" && !by) && ["Colour…", "palette", choose("Which colour?", rows(COLORS, item.color), "color")],
        ["Size…", "maximize-2", choose("How large?", rows(SIZES, item.size || "medium"), "size")],
    ].filter(Boolean);

    const chips = [
        chipButton("entity", entity.plural, () => pick({
            placeholder: "What should the chart show?", items: entityItems(schema),
            onPick: (i) => change({ type: "chart", entity: i.entity, where: {}, ...(item.size && { size: item.size }) }),
        }), entity.icon, { "data-name": `Show: ${entity.plural}` }),
        chipButton("form", FORMS[form]?.[0] || form, () => pick({
            placeholder: "Draw it as…",
            items: Object.entries(FORMS).map(([value, [name, symbol]]) => ({ name, icon: symbol, value })),
            onPick: (i) => set({ form: i.value }),
        }), FORMS[form]?.[1], { "data-name": `Draw as: ${FORMS[form]?.[0] || form}` }),
        ...(form === "lifecycle" ? ["from", "to"].map((key) => {
            const name = item[key] || as[key];
            const word = key === "from" ? "From" : "To";
            return chipButton(key, `${word} ${entity.fields[name]?.label || "…"}`, choose(`${word} which date?`,
                Object.entries(entity.fields).filter(([, f]) => isDate(f)).map(([n, f]) => ({ name: f.label, icon: n === name ? "check" : "calendar", value: n })), key));
        }) : []),
        form !== "number" && chipButton("by",
            form === "lifecycle" ? (by ? `Colour by ${by.label}` : "Colour by…")
                : form === "map" ? (by ? `Inside: ${by.label}` : "Inside…")
                    : by ? `By ${by.label}${byName.endsWith("/year") ? " (year)" : ""}` : "By…",
            choose(form === "lifecycle" ? "Colour by…" : form === "map" ? "What goes in each box?" : "Group by…", groupItems(entity, form), "by")),
        !["timeline", "lifecycle", "map"].includes(form) && (numbers.length > 0 || item.sum || item.avg) && chipButton("measure", measure, () => pick({
            placeholder: "What should be measured?",
            items: [
                { name: "Count records", icon: "hash", run: () => set({ sum: null, avg: null }) },
                ...numbers.map(([n, f]) => ({ name: `Sum of ${f.label}`, icon: "sigma", run: () => set({ sum: n, avg: null }) })),
                ...(form === "donut" ? [] : numbers.map(([n, f]) => ({ name: `Average of ${f.label}`, icon: "sigma", run: () => set({ avg: n, sum: null }) }))),
            ],
        }), "sigma"),
        ...filterChips(entity, item, change),
    ];
    return [chips, more.map(([name, symbol, run]) => ({ name, icon: symbol, run }))];
}

/** "…": the rarer settings, and whatever of the bar is hidden for lack of room. */
function moreButton(bar, items) {
    return chipButton("more", "", () => {
        const hidden = [...bar.querySelectorAll("button:not(.bar-more)")].filter((b) => !b.checkVisibility());
        pick({
            placeholder: "Settings",
            items: [
                ...hidden.map((b) => ({
                    name: b.dataset.name || b.textContent || b.getAttribute("aria-label"),
                    icon: b.textContent ? "settings-2" : "x", run: () => b.click(),
                })),
                ...items,
            ],
        });
    }, "ellipsis", { class: "bar-chip bar-more", title: "More settings", "aria-label": "More settings" });
}

/**
 * The bar for one item. `change(item)` saves a changed item, `record()` chooses
 * another record value, `source()` edits the line as text. `as` is what the
 * drawn chart says it shows, for options the line leaves open. With `actions`
 * (picker items, such as moving) those and the text form sit behind "…".
 */
export function blockBar(item, { change, record, source, as = {}, actions }) {
    const bar = h("div", { class: "cm-block-bar", role: "group", "aria-label": "Settings" });
    const finish = (chips, more) => {
        if (actions) more = [...more, { name: "Edit as text", icon: "code-xml", run: source }, ...actions];
        else chips = [...chips, chipButton("source", "", source, "code-xml", { title: "Edit as text", "aria-label": "Edit as text" })];
        bar.append(...chips.filter(Boolean), ...(more.length ? [moreButton(bar, more)] : []));
    };
    getSchema().then((schema) => {
        const entity = schema.entities[item?.entity];
        if (["field", "connections"].includes(item?.type)) return finish([chipButton("record", "Change", record, "arrow-left-right")], []);
        if (!entity) return finish([], []);
        if (item.type === "chart") return finish(...chartChips(schema, entity, item, change, as));
        finish([
            chipButton("entity", entity.plural, () => pick({
                placeholder: "What should the table list?", items: entityItems(schema),
                onPick: (i) => change({ type: "query", entity: i.entity, where: {}, columns: [] }),
            }), entity.icon, { "data-name": `Show: ${entity.plural}` }),
            ...filterChips(entity, item, change),
            chipButton("columns", "Columns", () => pickColumns(entity, item.columns, (c) => change({ ...item, columns: c })), "columns-3"),
            chipButton("filled", "Hide empty", () => change({ ...item, filled_only: !item.filled_only }), item.filled_only ? "eye-off" : "eye", { "aria-pressed": String(!!item.filled_only), title: "Leave out records with nothing in these columns" }),
        ], []);
    }, () => finish([], []));
    return bar;
}
