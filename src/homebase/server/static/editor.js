// The Markdown editor: looks like the finished page, stores plain Markdown.
// CodeMirror 6 does the text editing; this file adds the live preview, the
// commands and saving. Plain ES module, no build step.
import {
    Annotation, Decoration, EditorSelection, EditorState, EditorView, HighlightStyle, LanguageDescription, Prec, StateEffect,
    StateField, ViewPlugin, WidgetType, autocompletion, codeLanguages, completionKeymap, completionStatus,
    defaultKeymap, dropCursor, ensureSyntaxTree, history, historyKeymap, indentLess, indentMore, keymap,
    markdown, markdownLanguage, placeholder as placeholderText, redo, search, searchKeymap, showTooltip,
    startCompletion, syntaxHighlighting, syntaxTree, tags as t, undo,
} from "./codemirror.js";
import {
    api, button, createItems, createRecord, deleteWithUndo, documentsChanged, getSchema, h, icon, keys, linkItems, links, loadLinks, navigate, pick,
    pickConnections, pickValue, pickable, rank, toast, copy,
} from "./app.js";
import { blockBar, datedItems, entityItems } from "./blockbar.js";

const COMMAND = /^\{\{\s*\w+\s+.*\}\}\s*$/;
const LIST = /^(\s*)([-*+]|\d+[.)])\s+(\[[ xX]\]\s)?/;
const CALLOUTS = {
    note: ["Note", "info"], tip: ["Tip", "lightbulb"], important: ["Important", "message-square-warning"],
    warning: ["Warning", "triangle-alert"], caution: ["Caution", "octagon-alert"],
};

/* ── Small widgets ───────────────────────── */

class Widget extends WidgetType {
    constructor(key, make, inline = true) { super(); this.key = key; this.make = make; this.inline = inline; }
    eq(other) { return other.key === this.key; }
    toDOM(view) { return this.make(view); }
    ignoreEvent(e) { return e.type !== "mousedown" || !!e.target.closest?.("button, input, a"); }
}

/** A linked record or document, shown with its current name. */
function chip(link) {
    const info = links.get(link);
    if (!info) return h("span", { class: "link-chip gone", title: link }, icon("unlink"), "Deleted record");
    return h("a", { class: "link-chip", href: info.url, title: info.kind }, icon(info.icon, info.color), info.name);
}

const chipWidget = (link) => new Widget(`chip ${link} ${links.get(link)?.name}`, () => chip(link));

const checkboxWidget = (checked, depth) => new Widget(`task ${checked} ${depth}`, (view) => {
    const box = h("input", { type: "checkbox", "aria-label": "Done", tabindex: "-1", onclick: () => toggleTask(view, view.posAtDOM(box)) });
    box.checked = checked;
    return h("span", { class: "cm-marker", style: `width:${1.7 * (depth + 1)}em` }, box);
});

const markerWidget = (label, depth) => new Widget(`marker ${label} ${depth}`, () =>
    h("span", { class: "cm-marker", style: `width:${1.7 * (depth + 1)}em`, "aria-hidden": "true" }, label));

function toggleTask(view, pos) {
    const line = view.state.doc.lineAt(pos);
    const match = /^(\s*(?:[-*+]|\d+[.)])\s+\[)([ xX])\]/.exec(line.text);
    if (!match) return false;
    const at = line.from + match[1].length;
    view.dispatch({ changes: { from: at, to: at + 1, insert: match[2] === " " ? "x" : " " } });
    return true;
}

/* ── Live preview inside lines: hide marks unless the cursor is there ── */

const hide = Decoration.replace({});
const line = (cls, attributes) => Decoration.line({ class: cls, attributes });

function inlinePreview(view) {
    const { state } = view;
    const { doc, selection } = state;
    const found = [];
    const add = (deco, from, to = from) => found.push(deco.range(from, to));
    const touched = (from, to) => view.hasFocus && selection.ranges.some((r) => r.from <= to && r.to >= from);
    const lineTouched = (pos) => { const l = doc.lineAt(pos); return touched(l.from, l.to); };
    const eachLine = (from, to, fn) => {
        for (let n = doc.lineAt(from).number, last = doc.lineAt(to).number; n <= last; n++) fn(doc.line(n), n === doc.lineAt(from).number, n === last);
    };

    for (const { from, to } of view.visibleRanges) {
        syntaxTree(state).iterate({
            from, to,
            enter(node) {
                const { name } = node;
                const text = () => doc.sliceString(node.from, node.to);
                if (name === "Table") return false;
                const heading = /^(?:ATX|Setext)Heading(\d)$/.exec(name);
                if (heading) add(line(`cm-heading cm-h${heading[1]}`), doc.lineAt(node.from).from);
                else if (name === "HeaderMark" && !lineTouched(node.from)) {
                    const space = doc.sliceString(node.to, node.to + 1) === " " ? 1 : 0;
                    if (node.to > node.from) add(hide, node.from, Math.min(node.to + space, doc.lineAt(node.from).to));
                } else if (/^(StrongEmphasis|Emphasis|Strikethrough|InlineCode)$/.test(name)) {
                    if (name === "InlineCode") add(Decoration.mark({ class: "cm-code" }), node.from, node.to);
                    if (!touched(node.from, node.to)) {
                        for (let c = node.node.firstChild; c; c = c.nextSibling) if (/Mark$/.test(c.name)) add(hide, c.from, c.to);
                    }
                } else if (name === "Escape") {
                    if (!touched(node.from, node.to)) add(hide, node.from, node.from + 1);
                } else if (name === "Autolink") {
                    const link = text().slice(1, -1);
                    if (link.startsWith("homebase://")) add(Decoration.replace({ widget: chipWidget(link), chip: true }), node.from, node.to);
                    else {
                        add(Decoration.mark({ class: "cm-link", attributes: { "data-url": link } }), node.from, node.to);
                        if (!touched(node.from, node.to)) { add(hide, node.from, node.from + 1); add(hide, node.to - 1, node.to); }
                    }
                    return false;
                } else if (name === "URL" && node.node.parent.name !== "Link" && node.node.parent.name !== "Image") {
                    add(Decoration.mark({ class: "cm-link", attributes: { "data-url": text() } }), node.from, node.to);
                } else if (name === "Link") {
                    const url = node.node.getChild("URL");
                    const marks = node.node.getChildren("LinkMark");
                    if (!url || marks.length < 2) return;
                    const target = doc.sliceString(url.from, url.to);
                    if (marks[1].from > marks[0].to) {
                        add(Decoration.mark({ class: "cm-link", attributes: { "data-url": target, title: `${target} (${keys("Ctrl+click")} opens it)` } }), marks[0].to, marks[1].from);
                    }
                    if (!touched(node.from, node.to)) { add(hide, marks[0].from, marks[0].to); add(hide, marks[1].from, node.to); }
                } else if (name === "Image") {
                    const url = node.node.getChild("URL");
                    const src = url && doc.sliceString(url.from, url.to);
                    const photo = src?.startsWith("/files/");
                    // A photo stays in sight while its caption is typed.
                    if (src && /^(https?:\/\/|\/)/.test(src) && (photo || !touched(node.from, node.to))) {
                        const alt = text().slice(2).split("]")[0];
                        const widget = new Widget(`image ${src} ${alt}`, (v) => {
                            const img = h("img", { src, alt, onload: () => v.requestMeasure() });
                            return photo ? h("span", { class: "photo" }, h("a", { href: src, target: "_blank" }, img), alt && h("span", { class: "photo-caption" }, alt)) : img;
                        });
                        if (touched(node.from, node.to)) add(Decoration.widget({ widget, side: 1 }), node.to);
                        else add(Decoration.replace({ widget }), node.from, node.to);
                    }
                    return false;
                } else if (name === "ListItem") {
                    const first = doc.lineAt(node.from);
                    const match = LIST.exec(first.text);
                    if (!match) return;
                    let depth = -1;
                    for (let p = node.node.parent; p; p = p.parent) if (/List$/.test(p.name)) depth++;
                    const width = 1.7 * (depth + 1);
                    const end = first.from + match[0].length;
                    const task = match[3];
                    const inside = view.hasFocus && selection.ranges.some((r) => r.empty && r.from >= first.from && r.from < end);
                    add(line(task && task[1] !== " " ? "cm-li cm-done" : "cm-li", { style: `padding-left:${width}em;text-indent:-${width}em` }), first.from);
                    if (!inside) {
                        const widget = task ? checkboxWidget(task[1] !== " ", depth) : markerWidget(/\d/.test(match[2]) ? match[2] : "•", depth);
                        add(Decoration.replace({ widget }), first.from, end);
                    }
                } else if (name === "Blockquote") {
                    const callout = /^>\s*\[!(\w+)\][ \t]*/.exec(doc.lineAt(node.from).text);
                    const kind = callout && (CALLOUTS[callout[1].toLowerCase()] ? callout[1].toLowerCase() : "note");
                    eachLine(node.from, node.to, (l, isFirst, isLast) => {
                        add(line(`${kind ? `cm-callout cm-callout-${kind}` : "cm-quote"}${isFirst ? " cm-first" : ""}${isLast ? " cm-last" : ""}`), l.from);
                    });
                    if (callout && !lineTouched(node.from)) {
                        const [label, symbol] = CALLOUTS[kind];
                        const start = doc.lineAt(node.from).from;
                        const titled = doc.lineAt(node.from).length > callout[0].length;
                        add(Decoration.replace({ widget: new Widget(`callout ${kind} ${titled}`, () =>
                            h("span", { class: "cm-callout-label" }, icon(symbol), !titled && label)) }), start, start + callout[0].length);
                    }
                    if (callout) add(line("cm-callout-title"), doc.lineAt(node.from).from);
                } else if (name === "QuoteMark") {
                    const l = doc.lineAt(node.from);
                    const isCallout = /^>\s*\[!\w+\]/.test(l.text);
                    if (!touched(l.from, l.to) && !isCallout) add(hide, node.from, Math.min(node.to + (doc.sliceString(node.to, node.to + 1) === " " ? 1 : 0), l.to));
                } else if (name === "FencedCode") {
                    eachLine(node.from, node.to, (l, isFirst, isLast) => add(line(`cm-codeblock${isFirst ? " cm-first" : ""}${isLast ? " cm-last" : ""}`), l.from));
                    const first = doc.lineAt(node.from), last = doc.lineAt(node.to);
                    if (last.number > first.number + 1) {
                        const code = doc.sliceString(first.to + 1, last.from - 1);
                        add(Decoration.widget({ side: 1, widget: new Widget(`copy ${code}`, () =>
                            button("Copy", "copy", () => copy(code), { class: "icon-button cm-copy" })) }), first.to);
                    }
                    for (const mark of node.node.getChildren("CodeMark")) if (!touched(node.from, node.to)) add(hide, mark.from, mark.to);
                } else if (name === "HorizontalRule" && !lineTouched(node.from)) add(line("cm-rule"), doc.lineAt(node.from).from);
            },
        });
    }
    return Decoration.set(found, true);
}

const livePreview = ViewPlugin.fromClass(class {
    constructor(view) { this.decorations = inlinePreview(view); }
    update(u) {
        if (u.docChanged || u.viewportChanged || u.selectionSet || u.focusChanged || syntaxTree(u.startState) !== syntaxTree(u.state) || u.transactions.some((tr) => tr.effects.some((e) => e.is(namesLoaded)))) {
            this.decorations = inlinePreview(u.view);
        }
    }
}, {
    decorations: (plugin) => plugin.decorations,
    // The cursor steps over a chip as if it were one letter, and Backspace deletes it whole.
    provide: (plugin) => EditorView.atomicRanges.of((view) =>
        view.plugin(plugin)?.decorations.update({ filter: (_f, _t, d) => d.spec.chip }) || Decoration.none),
});

const namesLoaded = StateEffect.define();

/* ── Blocks: Markdown tables, live tables and values ── */

const setFocused = StateEffect.define();
const fromWidget = Annotation.define();

function findBlocks(state) {
    const blocks = [];
    const tree = ensureSyntaxTree(state, state.doc.length, 200) || syntaxTree(state);
    const code = [];
    tree.iterate({
        enter(node) {
            if (node.name === "Table" && node.node.parent.name === "Document") blocks.push({ kind: "table", from: state.doc.lineAt(node.from).from, to: state.doc.lineAt(node.to).to });
            if (node.name === "FencedCode" || node.name === "CodeBlock") code.push(node.from, node.to);
            return !/^(Table|Paragraph|FencedCode)$/.test(node.name);
        },
    });
    let pos = 0;
    for (const text of state.doc.iterLines()) {
        if (COMMAND.test(text)) {
            let inCode = false;
            for (let i = 0; i < code.length; i += 2) inCode ||= code[i] <= pos && code[i + 1] >= pos;
            if (!inCode) blocks.push({ kind: "command", from: pos, to: pos + text.length });
        }
        pos += text.length + 1;
    }
    return blocks.sort((a, b) => a.from - b.from);
}

const blockField = StateField.define({
    create: (state) => drawBlocks(state, false, findBlocks(state)),
    update(value, tr) {
        let { focused } = value;
        for (const e of tr.effects) if (e.is(setFocused)) focused = e.value;
        const treeChanged = syntaxTree(tr.startState) !== syntaxTree(tr.state);
        if (!tr.docChanged && !tr.selection && !treeChanged && focused === value.focused) return value;
        return drawBlocks(tr.state, focused, tr.docChanged || treeChanged ? findBlocks(tr.state) : value.blocks);
    },
    provide: (field) => [
        EditorView.decorations.from(field, (value) => value.decorations),
        EditorView.atomicRanges.of((view) => view.state.field(field).atomic),
    ],
});

function drawBlocks(state, focused, blocks) {
    const decorations = [], atomic = [];
    for (const block of blocks) {
        const text = state.doc.sliceString(block.from, block.to);
        const { main } = state.selection;
        const touched = focused && main.from <= block.to && main.to >= block.from;
        if (block.kind === "table") {
            // Markdown source only while the cursor is really in it: typed by hand, or asked for.
            if (touched && main.empty) continue;
            const deco = Decoration.replace({ widget: new TableWidget(text), block: true });
            decorations.push(deco.range(block.from, block.to));
            atomic.push(deco.range(block.from, block.to));
        } else if (touched) {
            decorations.push(line("cm-command").range(block.from));
            decorations.push(Decoration.widget({ widget: new CommandWidget(text, true), block: true, side: 1 }).range(block.to));
        } else {
            decorations.push(Decoration.replace({ widget: new CommandWidget(text, false), block: true }).range(block.from, block.to));
        }
    }
    return { focused, blocks, decorations: Decoration.set(decorations, true), atomic: Decoration.set(atomic, true) };
}

const blockAt = (state, pos) => state.field(blockField, false)?.blocks.find((b) => b.from <= pos && b.to >= pos);

/* Live tables and values. The server parses and writes the command line, so
   there is only one implementation of the syntax. */

const results = new Map(); // command line -> last answer of /api/block

async function askBlock(query) {
    const answer = await api(`/api/block?${new URLSearchParams(query)}`);
    results.set(answer.line, answer);
    return answer;
}

class CommandWidget extends WidgetType {
    constructor(text, open) { super(); this.text = text; this.open = open; }
    eq(other) { return other.text === this.text && other.open === this.open; }
    get estimatedHeight() { return 120; }
    ignoreEvent() { return true; }

    toDOM(view) {
        const dom = h("div", { class: "cm-block" });
        this.fill(dom, view);
        return dom;
    }

    updateDOM(dom, view) {
        this.fill(dom, view);
        return true;
    }

    async fill(dom, view) {
        dom.classList.toggle("open", this.open);
        dom.command = this.text;
        const known = results.get(this.text);
        if (known) this.draw(dom, view, known);
        else if (!dom.firstChild) dom.replaceChildren(h("p", { class: "block-empty" }, "Loading…"));
        try {
            const answer = await askBlock({ line: this.text });
            results.set(this.text, answer);
            if (dom.command === this.text && answer.html !== known?.html) this.draw(dom, view, answer);
        } catch (error) {
            if (dom.command !== this.text) return;
            dom.replaceChildren(h("div", { class: "cm-block-error", role: "alert" },
                icon("circle-alert"), h("div", {}, !this.open && h("code", {}, this.text), h("p", {}, error.message)),
                !this.open && button("Edit this line", "pencil", () => editSource(view, dom))));
        }
        view.requestMeasure();
    }

    draw(dom, view, answer) {
        // Focus stays on the same button after a change reloads the table.
        const focused = dom.contains(document.activeElement) && document.activeElement.dataset.id;
        const body = h("div", { class: "cm-block-body" });
        body.innerHTML = answer.html; // rendered and escaped by the server
        body.querySelectorAll('a[href^="http"], a[href^="/files/"]').forEach((a) => { a.target = "_blank"; a.rel = "noopener"; });
        dom.replaceChildren(this.bar(dom, view, answer.item, { ...body.querySelector(".chart")?.dataset }), body);
        if (focused) dom.querySelector(`[data-id="${CSS.escape(focused)}"]`)?.focus();
        view.requestMeasure();
    }

    bar(dom, view, item, as) {
        return blockBar(item, {
            as,
            change: async (next) => {
                try {
                    const answer = await askBlock({ item: JSON.stringify(next) });
                    replaceBlock(view, dom, answer.line);
                } catch (error) { toast(error.message); }
            },
            record: () => (item.type === "connections" ? pickConnections : pickValue)((line) => replaceBlock(view, dom, line)),
            source: () => editSource(view, dom),
        });
    }
}

function blockOf(view, dom) {
    const pos = view.posAtDOM(dom);
    return blockAt(view.state, pos) || blockAt(view.state, Math.max(0, pos - 1));
}

function replaceBlock(view, dom, text) {
    const block = blockOf(view, dom);
    if (block) view.dispatch({ changes: { from: block.from, to: block.to, insert: text }, annotations: fromWidget.of(true) });
}

function editSource(view, dom) {
    const block = blockOf(view, dom);
    if (!block) return;
    view.focus();
    view.dispatch({ selection: { anchor: block.kind === "table" ? block.from : block.to } });
}

/* Markdown tables, edited cell by cell */

const splitRow = (text) => text.trim().replace(/^\|/, "").replace(/(?<!\\)\|$/, "").split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, "|"));
const joinRow = (cells) => `| ${cells.map((c) => c.replace(/\s*\n\s*/g, " ").replace(/\|/g, "\\|").trim()).join(" | ")} |`;

function parseTable(text) {
    const [head, rule, ...rows] = text.split("\n");
    const header = splitRow(head);
    const fit = (cells) => header.map((_, i) => cells[i] ?? "");
    return { align: fit(splitRow(rule)).map((a) => a || "---"), rows: [header, ...rows.map((r) => fit(splitRow(r)))] };
}
const writeTable = ({ align, rows }) => [joinRow(rows[0]), `| ${align.join(" | ")} |`, ...rows.slice(1).map(joinRow)].join("\n");

/** Bold, italic, code and links inside a cell that is not being edited. */
function inlineNodes(text) {
    const pattern = /(\*\*|__)(.+?)\1|(\*|_)(.+?)\3|~~(.+?)~~|`([^`]+)`|<(homebase:\/\/[^>\s]+)>|\[([^\]]+)\]\(([^)\s]+)\)/g;
    const nodes = [];
    let last = 0;
    for (const m of text.matchAll(pattern)) {
        nodes.push(text.slice(last, m.index));
        if (m[2]) nodes.push(h("strong", {}, ...inlineNodes(m[2])));
        else if (m[4]) nodes.push(h("em", {}, ...inlineNodes(m[4])));
        else if (m[5]) nodes.push(h("s", {}, m[5]));
        else if (m[6]) nodes.push(h("code", { class: "cm-code" }, m[6]));
        else if (m[7]) nodes.push(chip(m[7]));
        else nodes.push(h("span", { class: "cm-link", "data-url": m[9] }, m[8]));
        last = m.index + m[0].length;
    }
    return [...nodes, text.slice(last)];
}

class TableWidget extends WidgetType {
    constructor(text) { super(); this.text = text; }
    eq(other) { return other.text === this.text; }
    ignoreEvent() { return true; }
    get estimatedHeight() { return 38 * (this.text.split("\n").length - 1) + 30; }

    toDOM(view) {
        const dom = h("div", { class: "cm-table" });
        this.draw(dom, view);
        return dom;
    }

    updateDOM(dom, view) {
        if (dom.source === this.text) return true; // typed into this very table
        const cell = dom.contains(document.activeElement) && document.activeElement.closest("[data-row]");
        this.draw(dom, view);
        if (cell) focusCell(dom, +cell.dataset.row, +cell.dataset.col);
        return true;
    }

    draw(dom, view) {
        dom.source = this.text;
        dom.data = parseTable(this.text);
        const { rows, align } = dom.data;
        const write = () => {
            dom.source = writeTable(dom.data);
            replaceBlock(view, dom, dom.source);
        };
        const redraw = (row, col) => {
            const text = writeTable(dom.data);
            replaceBlock(view, dom, text);
            focusCell(dom, Math.min(row, dom.data.rows.length - 1), Math.min(col, dom.data.align.length - 1));
        };
        dom.addRow = (row, col) => { dom.data.rows.splice(row + 1, 0, dom.data.align.map(() => "")); redraw(row + 1, col); };
        const cellAt = () => {
            const cell = dom.lastCell || { row: rows.length - 1, col: align.length - 1 };
            return [cell.row, cell.col];
        };
        const actions = {
            "Add row below": ["plus", "Row", (r) => dom.addRow(r, 0)],
            "Add column right": ["plus", "Column", (r, c) => { dom.data.rows.forEach((row) => row.splice(c + 1, 0, "")); dom.data.align.splice(c + 1, 0, "---"); redraw(r, c + 1); }],
            "Delete row": ["minus", "Row", (r, c) => { if (r === 0) return toast("The heading row has to stay"); dom.data.rows.splice(r, 1); redraw(r, c); }],
            "Delete column": ["minus", "Column", (r, c) => { if (dom.data.align.length === 1) return toast("A table needs one column"); dom.data.rows.forEach((row) => row.splice(c, 1)); dom.data.align.splice(c, 1); redraw(r, c); }],
            "Edit as text": ["code-xml", "", () => editSource(view, dom)],
        };
        const cell = (tag, text, row, col) => {
            const side = align[col].startsWith(":") && align[col].endsWith(":") ? "center" : align[col].endsWith(":") ? "right" : null;
            const el = h("div", { contenteditable: "plaintext-only", role: "textbox", "data-row": row, "data-col": col, "aria-label": row ? `${rows[0][col] || `Column ${col + 1}`}, row ${row}` : `Heading ${col + 1}` }, ...inlineNodes(text));
            el.addEventListener("focus", () => { dom.lastCell = { row, col }; dom.classList.add("active"); if (el.childElementCount) el.textContent = dom.data.rows[row][col]; });
            el.addEventListener("blur", () => { dom.classList.remove("active"); el.replaceChildren(...inlineNodes(dom.data.rows[row]?.[col] ?? "")); });
            el.addEventListener("input", (e) => {
                if (el.textContent.includes("\n")) el.textContent = el.textContent.replace(/\s*\n\s*/g, " ");
                dom.data.rows[row][col] = el.textContent;
                write();
                if (e.data === "[" && textBeforeCaret(el).endsWith("[[")) linkIntoCell(el, 2);
            });
            el.addEventListener("keydown", (e) => cellKey(e, view, dom, row, col, el));
            return h(tag, { style: side && `text-align:${side}`, scope: tag === "th" ? "col" : null }, el);
        };
        dom.replaceChildren(
            h("div", { class: "table-wrap" }, h("table", {},
                h("thead", {}, h("tr", {}, rows[0].map((c, i) => cell("th", c, 0, i)))),
                h("tbody", {}, rows.slice(1).map((r, n) => h("tr", {}, r.map((c, i) => cell("td", c, n + 1, i))))))),
            // mousedown would take the focus out of the cell the action is meant for
            h("div", { class: "cm-table-bar", role: "toolbar", "aria-label": "Table", onmousedown: (e) => e.preventDefault() },
                Object.entries(actions).map(([label, [symbol, text, run]]) =>
                    h("button", { type: "button", class: "bar-chip", title: label, "aria-label": label, onclick: () => run(...cellAt()) }, icon(symbol), text))));
    }
}

function focusCell(dom, row, col) {
    const cell = dom.querySelector(`[data-row="${row}"][data-col="${col}"]`);
    if (!cell) return false;
    cell.focus();
    getSelection().selectAllChildren(cell);
    if (row) getSelection().collapseToEnd();
    return true;
}

function textBeforeCaret(el) {
    const { anchorNode, anchorOffset } = getSelection();
    return el.contains(anchorNode) ? anchorNode.textContent.slice(0, anchorOffset) : "";
}

function linkIntoCell(el, replace = 0) {
    const selection = getSelection();
    const at = textBeforeCaret(el).length;
    loadLinks().then(() => pick({
        placeholder: "Link to…", items: linkItems(),
        onPick: (item) => {
            const text = el.textContent;
            el.focus();
            el.textContent = `${text.slice(0, at - replace)}<${item.link}>${text.slice(at)}`;
            selection.selectAllChildren(el);
            selection.collapseToEnd();
            el.dispatchEvent(new InputEvent("input"));
        },
    }), (error) => toast(error.message));
}

function cellKey(e, view, dom, row, col, el) {
    if (e.isComposing) return;
    const rows = dom.data.rows.length, cols = dom.data.align.length;
    const mod = e.ctrlKey || e.metaKey;
    const leave = (down) => {
        const block = blockOf(view, dom);
        view.focus();
        placeBeside(view, block, down);
    };
    const travel = (step) => {
        step(view);
        if (!dom.isConnected || !dom.contains(document.activeElement)) view.focus(); // undone together with the table
    };
    if (e.key === "Tab") {
        const next = row * cols + col + (e.shiftKey ? -1 : 1);
        if (next < 0) leave(false);
        else if (next >= rows * cols) dom.addRow(rows - 1, 0);
        else focusCell(dom, Math.floor(next / cols), next % cols);
    } else if (e.key === "Enter") {
        if (row + 1 < rows) focusCell(dom, row + 1, col);
        else if (row && dom.data.rows[row].every((c) => !c)) { // Enter in an empty last row ends the table
            dom.data.rows.pop();
            replaceBlock(view, dom, writeTable(dom.data));
            leave(true);
        } else dom.addRow(row, col);
    } else if (e.key === "ArrowDown") { if (row + 1 < rows) focusCell(dom, row + 1, col); else leave(true); }
    else if (e.key === "ArrowUp") { if (row) focusCell(dom, row - 1, col); else leave(false); }
    else if (e.key === "Escape") leave(true);
    else if (mod && e.key.toLowerCase() === "k") linkIntoCell(el);
    else if (mod && e.key.toLowerCase() === "z") travel(e.shiftKey ? redo : undo);
    else if (mod && e.key.toLowerCase() === "y") travel(redo);
    else if (mod && /^[bi]$/i.test(e.key)) {
        const mark = e.key.toLowerCase() === "b" ? "**" : "*";
        document.execCommand("insertText", false, `${mark}${getSelection()}${mark}`);
    } else return;
    e.preventDefault();
    e.stopPropagation();
}

/** Put the cursor on the line before or after a block; make one if there is none. */
function placeBeside(view, block, after) {
    const { doc } = view.state;
    if (after) {
        // One empty line stays in between: text right below a table would become a row of it.
        const n = doc.lineAt(block.to).number;
        const next = n < doc.lines && doc.line(n + 1), far = n + 1 < doc.lines && doc.line(n + 2);
        const insert = !next ? "\n\n" : !next.text.trim() && !far ? "\n" : "";
        const anchor = insert ? doc.length + insert.length : next.text.trim() ? next.from : far.from;
        view.dispatch({ changes: insert && { from: doc.length, insert }, selection: { anchor }, scrollIntoView: true });
    } else if (block.from > 0) view.dispatch({ selection: { anchor: block.from - 1 }, scrollIntoView: true });
    else view.dispatch({ changes: { from: 0, insert: "\n\n" }, selection: { anchor: 0 }, scrollIntoView: true });
}

/** Arrow keys go into a table instead of jumping over it. */
const enterTable = (down) => (view) => {
    const { state } = view;
    const { head, empty } = state.selection.main;
    if (!empty) return false;
    const here = state.doc.lineAt(head);
    const next = here.number + (down ? 1 : -1);
    if (next < 1 || next > state.doc.lines) return false;
    const block = blockAt(state, state.doc.line(next).from);
    if (block?.kind !== "table" || (block.from <= head && block.to >= head)) return false;
    const moved = view.moveVertically(state.selection.main, down);
    if (moved.head >= here.from && moved.head <= here.to && moved.head !== head) return false; // still wraps within the line
    const dom = [...view.dom.querySelectorAll(".cm-table")].find((d) => blockOf(view, d)?.from === block.from);
    return !!dom && focusCell(dom, down ? 0 : dom.data.rows.length - 1, 0);
};

/** Backspace below a table or live block selects it first, so nothing is glued to it. */
function backspaceBlock(view) {
    const { main } = view.state.selection;
    const here = view.state.doc.lineAt(main.head);
    if (!main.empty || main.head !== here.from || !here.from) return false;
    const block = blockAt(view.state, here.from - 1);
    if (!block || block.to !== here.from - 1) return false;
    view.dispatch({ selection: { anchor: block.from, head: block.to } });
    return true;
}

/* ── Text commands ───────────────────────── */

const wrap = (mark) => (view) => {
    const { state } = view;
    view.dispatch(state.changeByRange((range) => {
        let { from, to } = range;
        if (range.empty) { const word = state.wordAt(from); if (word) ({ from, to } = word); }
        const size = mark.length;
        const text = state.sliceDoc(from, to);
        const before = state.sliceDoc(from - size, from), after = state.sliceDoc(to, to + size);
        // At the end of a marked word the shortcut switches the format off again.
        if (range.empty && range.from === to && text && after === mark) return { range: EditorSelection.cursor(to + size) };
        const kept = (shift) => (range.empty ? EditorSelection.cursor(range.head + shift) : EditorSelection.range(from + shift, to + shift));
        const single = mark === "*" && state.sliceDoc(from - 2, from) === "**" && state.sliceDoc(from - 3, from) !== "***";
        if (before === mark && after === mark && !single) {
            return { changes: [{ from: from - size, to: from }, { from: to, to: to + size }], range: kept(-size) };
        }
        if (text.length > 2 * size && text.startsWith(mark) && text.endsWith(mark) && !(mark === "*" && text.startsWith("**"))) {
            return { changes: { from, to, insert: text.slice(size, -size) }, range: EditorSelection.range(from, to - 2 * size) };
        }
        return {
            changes: [{ from, insert: mark }, { from: to, insert: mark }],
            range: kept(size),
        };
    }), { userEvent: "input", scrollIntoView: true });
    return true;
};

const PREFIX = /^(\s*)(?:#{1,6}\s+|>\s*(?:\[!\w+\]\s*)?|(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?)?/;

/** Turn the selected lines into headings, list items, quotes … or plain text (""). */
const turnInto = (prefix) => (view) => {
    const { state } = view;
    const changes = [];
    for (const range of state.selection.ranges) {
        const first = state.doc.lineAt(range.from).number;
        for (let n = first; n <= state.doc.lineAt(range.to).number; n++) {
            const l = state.doc.line(n);
            if (!l.text.trim() && n !== first) continue;
            const old = PREFIX.exec(l.text);
            const next = prefix === "1. " ? `${n - first + 1}. ` : prefix;
            changes.push({ from: l.from + old[1].length, to: l.from + old[0].length, insert: next });
        }
    }
    const set = state.changes(changes);
    view.dispatch({ changes: set, selection: state.selection.map(set, 1), userEvent: "input", scrollIntoView: true });
    view.focus();
    return true;
};

/** Put text on lines of its own at the cursor, with an empty line around it. */
function insertBlock(view, text, cursor) {
    const { state } = view;
    const here = state.doc.lineAt(state.selection.main.head);
    const blank = !here.text.trim();
    const above = here.number > 1 && state.doc.line(here.number - 1).text.trim();
    const below = here.number < state.doc.lines ? state.doc.line(here.number + 1).text.trim() : null;
    const from = blank ? here.from : here.to;
    const lead = blank ? (above ? "\n" : "") : "\n\n";
    const trail = below === null ? "\n" : below ? "\n" : "";
    view.dispatch({
        changes: { from, to: here.to, insert: lead + text + trail },
        selection: { anchor: from + lead.length + (cursor ?? text.length + (trail || below === "" ? 1 : 0)) },
        userEvent: "input", scrollIntoView: true,
    });
    view.focus();
    return from + lead.length;
}

function insertTable(view) {
    const at = insertBlock(view, "| Name | Notes |\n| --- | --- |\n|  |  |");
    requestAnimationFrame(() => {
        const dom = [...view.dom.querySelectorAll(".cm-table")].find((d) => blockOf(view, d)?.from === at);
        if (dom) focusCell(dom, 0, 0);
    });
}

const insertInline = (view, text) => {
    view.dispatch(view.state.replaceSelection(text), { userEvent: "input", scrollIntoView: true });
    view.focus();
};

async function insertLink(view) {
    const { main } = view.state.selection;
    const text = view.state.sliceDoc(main.from, main.to);
    try {
        const [schema] = await Promise.all([getSchema(), loadLinks()]);
        const use = (link) => insertInline(view, text ? `[${text}](${link})` : `<${link}>`);
        pick({
            placeholder: text ? `Link “${text.slice(0, 30)}” to a record, document or web address…` : "Link to a record, document or web address…",
            items: linkItems(),
            extra: (q) => /^(https?:\/\/|mailto:|tel:|www\.)\S+$/i.test(q)
                ? [{ name: `Link to ${q}`, icon: "link", run: () => use(q.startsWith("www.") ? `https://${q}` : q) }]
                : createItems(schema, q, (l) => use(l.link)),
            onPick: (item) => use(item.link),
        });
    } catch (error) { toast(error.message); }
    return true;
}

const TURN = [
    ["Text", "type", "", "Ctrl+Alt+0"], ["Heading 1", "heading-1", "# ", "Ctrl+Alt+1"], ["Heading 2", "heading-2", "## ", "Ctrl+Alt+2"],
    ["Heading 3", "heading-3", "### ", "Ctrl+Alt+3"], ["Bulleted list", "list", "- ", "Ctrl+Shift+8"], ["Numbered list", "list-ordered", "1. ", "Ctrl+Shift+7"],
    ["To-do list", "list-todo", "- [ ] ", "Ctrl+Shift+9"], ["Quote", "quote", "> "],
];

/* ── Photos ──────────────────────────────── */

const PHOTO_TYPES = /^image\/(jpeg|png|webp|gif|heic|heif)$/;

/** At most 2000 px and drawn anew, which drops the position and all other metadata. */
async function scaled(file) {
    const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" })
        .catch(() => { throw new Error("This browser cannot read the picture."); });
    const factor = Math.min(1, 2000 / Math.max(bitmap.width, bitmap.height));
    const canvas = h("canvas", { width: Math.round(bitmap.width * factor) || 1, height: Math.round(bitmap.height * factor) || 1 });
    const context = canvas.getContext("2d");
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();
    let transparent = false;
    if (file.type !== "image/jpeg") {
        const { data } = context.getImageData(0, 0, canvas.width, canvas.height);
        for (let i = 3; i < data.length && !transparent; i += 4) transparent = data[i] < 255;
    }
    return new Promise((done) => canvas.toBlob(done, transparent ? "image/png" : "image/jpeg", 0.85));
}

async function upload(file) {
    if (!PHOTO_TYPES.test(file.type)) throw new Error("Only JPEG, PNG, WebP and GIF pictures.");
    const response = await fetch("/api/files", { method: "POST", body: await scaled(file) })
        .catch(() => { throw new Error("No connection to the server."); });
    const data = await response.json().catch(() => null);
    if (!response.ok) throw new Error(data?.detail || `The server answered ${response.status}.`);
    return data.url;
}

// Where pictures on their way will go. Not part of the text, so a failed
// upload leaves nothing behind; the position moves along with what is typed.
const uploadStarted = StateEffect.define();
const uploadEnded = StateEffect.define();
const uploads = StateField.define({
    create: () => [],
    update(value, tr) {
        let next = tr.docChanged ? value.map((u) => ({ ...u, pos: tr.changes.mapPos(u.pos) })) : value;
        for (const e of tr.effects) {
            if (e.is(uploadStarted)) next = [...next, e.value];
            if (e.is(uploadEnded)) next = next.filter((u) => u.id !== e.value);
        }
        return next;
    },
    provide: (field) => EditorView.decorations.from(field, (value) => Decoration.set(value.map((u) =>
        Decoration.widget({ side: 1, widget: new Widget(`upload ${u.id} ${u.label}`, () => h("span", { class: "cm-upload", role: "status" }, u.label)) }).range(u.pos)), true)),
});

let uploadId = 0;

async function addPhotos(view, files, pos = view.state.selection.main.head) {
    const id = ++uploadId;
    view.dispatch({ effects: uploadStarted.of({ id, pos, label: files.length > 1 ? `Uploading ${files.length} photos…` : "Uploading photo…" }) });
    const urls = [];
    for (const file of files) {
        try { urls.push(await upload(file)); } catch (error) { toast(`Photo not added: ${error.message}`); }
    }
    if (!view.dom.isConnected) {
        if (urls.length) toast("Photo not added: the page was left.");
        return;
    }
    const at = view.state.field(uploads).find((u) => u.id === id).pos;
    view.dispatch({ effects: uploadEnded.of(id) });
    if (urls.length) placePhotos(view, urls, at);
    view.left(); // a field that was left during the upload saves now
}

/** On lines of their own after the block at `pos`, the cursor in the first caption. */
function placePhotos(view, urls, pos) {
    const { doc, selection } = view.state;
    let here = doc.lineAt(pos);
    // At the start of a line, also one typed during the upload, the photo goes above it.
    const before = here.text.trim() && pos === here.from;
    if (here.text.trim() && !before) here = doc.lineAt(blockRange(view.state, pos).to);
    const blank = !here.text.trim();
    const above = here.number > 1 && doc.line(here.number - 1).text.trim();
    const next = here.number < doc.lines ? doc.line(here.number + 1) : null;
    const from = blank || before ? here.from : here.to;
    const lead = blank || before ? (above ? "\n" : "") : "\n\n";
    const trail = before ? "\n\n" : !next || next.text.trim() ? "\n" : "";
    const insert = lead + urls.map((url) => `![](${url})`).join("\n\n") + trail;
    // Someone who went on typing elsewhere keeps their cursor.
    const stayed = selection.main.empty && selection.main.head === pos;
    view.dispatch({
        changes: { from, to: before ? from : here.to, insert },
        selection: stayed ? { anchor: from + lead.length + 2 } : undefined,
        userEvent: "input", scrollIntoView: stayed,
    });
}

function pickPhotos(view) {
    const pos = view.state.selection.main.head;
    // On a phone this offers the camera too.
    h("input", { type: "file", accept: "image/*", multiple: true, onchange: (e) => addPhotos(view, [...e.target.files], pos) }).click();
    view.focus();
}

/* ── The / menu and the [[ picker ────────── */

const slashSource = (withBlocks) => async (context) => {
    const word = context.matchBefore(/(?:^|\s)\/(?:[\w-][\w -]{0,30})?$/);
    if (!word || syntaxTree(context.state).resolveInner(context.pos, -1).name.startsWith("Code")) return null;
    const from = word.from + word.text.indexOf("/");
    const option = (label, symbol, run, { detail, section, words = "", color } = {}) => ({
        label, words: `${label} ${words}`.toLowerCase().split(/[\s-]+/), detail, section, symbol, color,
        apply: (view, _c, _from, to) => {
            view.dispatch({ changes: { from, to }, annotations: fromWidget.of(true) });
            run(view);
        },
    });
    const basic = { name: "Text", rank: 1 }, blocks = { name: "Blocks", rank: 2 }, live = { name: "From your inventory", rank: 3 };
    const options = [
        ...TURN.map(([label, symbol, prefix, key]) => option(label, symbol, turnInto(prefix), {
            section: basic, detail: prefix.trim() || (key && keys(key)), words: { "To-do list": "checkbox task todo", Text: "paragraph plain" }[label] || (/Heading (\d)/.exec(label) ? `h${label.at(-1)} title` : ""),
        })),
        ...Object.entries(CALLOUTS).map(([kind, [label, symbol]]) => option(`${label} box`, symbol, (v) => insertBlock(v, `> [!${kind}]\n> `, kind.length + 8), { section: blocks, detail: `> [!${kind}]`, words: "callout" })),
        option("Photo", "image", pickPhotos, { section: blocks, words: "picture image camera upload" }),
        option("Code", "code", (v) => insertBlock(v, "```\n\n```", 4), { section: blocks, detail: "```", words: "block commands yaml shell" }),
        option("Table", "table", insertTable, { section: blocks, words: "grid" }),
        option("Divider", "minus", (v) => insertBlock(v, "---"), { section: blocks, detail: "---", words: "line rule" }),
        option("Link", "link", insertLink, { section: live, detail: "[[", words: "record document mention" }),
    ];
    if (withBlocks) {
        try {
            const schema = await getSchema();
            options.push(
                option("Value of a record", "tag", (v) => pickValue((line) => insertBlock(v, line)), { section: live, words: "field live" }),
                option("Connections chart", "waypoints", (v) => pickConnections((line) => insertBlock(v, line)), { section: live, words: "graph network depends needs diagram record" }),
                option("Lifecycle chart", "chart-gantt", (v) => pick({
                    placeholder: "The lifecycle of what?",
                    items: datedItems(schema).map((e) => ({ ...e, run: () => insertBlock(v, `{{chart ${e.entity} as:lifecycle size:large}}`) })),
                }), { section: live, words: "gantt timeline dates retirement" }),
                ...entityItems(schema).map((e) => option(`Chart of ${e.name.toLowerCase()}`, "chart-column", (v) => insertBlock(v, `{{chart ${e.entity}}}`), { section: live, words: "live graph diagram", color: e.color })),
                ...entityItems(schema).map((e) => option(`Table of ${e.name.toLowerCase()}`, e.icon, (v) => insertBlock(v, `{{table ${e.entity}}}`), { section: live, words: "live list", color: e.color })),
            );
        } catch { /* offline: the other commands still work */ }
    }
    // Every typed word must begin a word of the entry, so that a path like /etc offers nothing.
    const typed = word.text.trim().slice(1).toLowerCase().split(/[\s-]+/).filter(Boolean);
    const matching = options.filter((o) => typed.every((x) => o.words.some((w) => w.startsWith(x))));
    return matching.length ? { from: from + 1, options: matching, filter: false } : null;
};

async function linkSource(context) {
    const word = context.matchBefore(/(\[\[|(?:^|\s)@)[^[\]@\n]{0,40}$/);
    if (!word) return null;
    const at = word.text.search(/\[\[|@/);
    const open = word.text[at] === "@" ? 1 : 2;
    const from = word.from + at;
    const query = word.text.slice(at + open);
    // "@" is also ordinary text: stop offering after two spaces' worth of words.
    if (open === 1 && query.split(" ").length > 3) return null;
    if (!links.size || !query) await loadLinks().catch(() => {});
    const schema = await getSchema().catch(() => null);
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    const found = pickable().map((l) => ({ ...l, rank: rank({ name: l.name, hint: l.kind }, words) }))
        .filter((l) => l.rank > 0).sort((a, b) => b.rank - a.rank).slice(0, 30);
    const insert = (view, link, end) => {
        const tail = view.state.sliceDoc(end, end + 2) === "]]" ? 2 : 0;
        const space = /^[\s.,;:!?)]/.test(view.state.sliceDoc(end + tail, end + tail + 1)) ? "" : " ";
        const text = `<${link}>${space}`;
        view.dispatch({ changes: { from, to: end + tail, insert: text }, selection: { anchor: from + text.length }, effects: namesLoaded.of(null), userEvent: "input.complete" });
    };
    return {
        from: from + open,
        filter: false,
        options: [
            ...found.map((l) => ({ label: l.name, detail: l.kind, symbol: l.icon, color: l.color, apply: (v, _c, _f, to) => insert(v, l.link, to) })),
            // Always last: Enter must never create something by accident.
            ...(schema ? createItems(schema, query.trim(), () => {}) : []).map((c, i) => ({
                label: c.name, symbol: "plus",
                apply: (view, _c, _f, to) => {
                    const kind = Object.values(schema.entities).filter((e) => !e.junction)[i].name;
                    createRecord(kind, query.trim())
                        .then((link) => insert(view, link.link, to), (e) => toast(`Not saved: ${e.message}`));
                },
            })),
        ],
    };
}

/* ── Toolbar over selected text ──────────── */

const selectionBar = StateField.define({
    create: () => null,
    update(value, tr) {
        for (const e of tr.effects) if (e.is(setFocused) && !e.value) return null;
        if (!tr.selection && !tr.docChanged && !tr.effects.some((e) => e.is(setFocused))) return value;
        const { main } = tr.state.selection;
        if (main.empty || !tr.state.sliceDoc(main.from, main.to).trim() || blockAt(tr.state, main.from)) return null;
        if (/Code/.test(syntaxTree(tr.state).resolveInner(main.from, 1).name)) return null;
        return { pos: main.from, above: true, create: createBar };
    },
    provide: (field) => showTooltip.from(field),
});

function createBar(view) {
    const run = (command) => () => { command(view); view.focus(); };
    const dom = h("div", { class: "cm-selection-bar", role: "toolbar", "aria-label": "Format", onmousedown: (e) => e.preventDefault() },
        button(`Bold (${keys("Ctrl+B")})`, "bold", run(wrap("**"))),
        button(`Italic (${keys("Ctrl+I")})`, "italic", run(wrap("*"))),
        button("Strikethrough", "strikethrough", run(wrap("~~"))),
        button(`Code (${keys("Ctrl+E")})`, "code", run(wrap("`"))),
        button(`Link (${keys("Ctrl+K")})`, "link", () => insertLink(view)),
        h("span", { class: "bar-line" }),
        h("button", { type: "button", class: "bar-chip", onclick: () => turnMenu(view) }, "Turn into", icon("chevron-down")));
    return { dom };
}

const turnMenu = (view) => pick({
    placeholder: "Turn into…",
    items: TURN.map(([name, symbol, prefix, key]) => ({ name, icon: symbol, hint: key && keys(key), run: () => turnInto(prefix)(view) })),
});

/* ── Whole blocks: handle, menu, moving ──── */

/** The lines of the paragraph, list item, table … at a position. */
function blockRange(state, pos) {
    const special = blockAt(state, pos);
    if (special) return special;
    const here = state.doc.lineAt(pos);
    if (!here.text.trim()) return { from: here.from, to: here.to };
    let node = syntaxTree(state).resolveInner(here.from + /^\s*/.exec(here.text)[0].length, 1);
    while (node.parent && node.name !== "ListItem" && node.parent.name !== "Document") node = node.parent;
    if (!node.parent) return { from: here.from, to: here.to };
    // A paragraph ends where a command line begins.
    let to = state.doc.lineAt(node.to).to;
    let from = state.doc.lineAt(node.from).from;
    for (const b of state.field(blockField, false)?.blocks || []) {
        if (b.from > pos && b.from <= to) to = b.from - 1;
        if (b.to < pos && b.to >= from) from = b.to + 1;
    }
    return { from, to, item: node.name === "ListItem" };
}

/** Move a block in front of the one that starts at `target`, or right behind list item `behind`. */
function moveBlock(view, block, target, behind) {
    const { doc } = view.state;
    if (block.item && behind?.item && behind.from !== block.from) {
        const text = doc.sliceString(block.from, block.to);
        const cut = block.to < doc.length ? { from: block.from, to: block.to + 1 } : { from: block.from - 1, to: block.to };
        if (behind.to >= cut.from && behind.to < cut.to) return false; // already there
        const changes = view.state.changes([cut, { from: behind.to, insert: `\n${text}` }]);
        view.dispatch({ changes, selection: { anchor: changes.mapPos(behind.to, -1) + 1 }, userEvent: "move", scrollIntoView: true });
        return true;
    }
    if (target >= block.from && target <= block.to + 1) return false;
    const text = doc.sliceString(block.from, block.to);
    // Take the empty lines after it along, or those before it at the end.
    let cutFrom = block.from, cutTo = block.to;
    while (cutTo < doc.length && !doc.lineAt(cutTo + 1).text.trim()) cutTo = doc.lineAt(cutTo + 1).to;
    if (cutTo < doc.length) cutTo += 1;
    else while (cutFrom > 0 && (cutFrom === block.from || !doc.lineAt(cutFrom).text.trim())) cutFrom = Math.max(0, doc.lineAt(cutFrom - 1).text.trim() ? cutFrom - 1 : doc.lineAt(cutFrom - 1).from);
    const at = Math.min(target, doc.length);
    if (at >= cutFrom && at <= cutTo && at !== cutFrom && at !== cutTo) return false;
    const listLine = (n) => n >= 1 && n <= doc.lines && LIST.test(doc.line(n).text);
    const atLine = doc.lineAt(at).number;
    const tight = block.item && (target >= doc.length ? listLine(doc.lines) : listLine(atLine) || listLine(atLine - 1));
    const gap = tight ? "\n" : "\n\n";
    const insert = target >= doc.length ? gap + text : text + gap;
    const changes = view.state.changes([{ from: cutFrom, to: cutTo }, { from: at, insert }]);
    const start = changes.mapPos(at, -1) + (target >= doc.length ? gap.length : 0);
    view.dispatch({ changes, selection: { anchor: start }, userEvent: "move", scrollIntoView: true });
    return true;
}

function neighbour(state, block, down) {
    const { doc } = state;
    let n = doc.lineAt(down ? block.to : block.from).number + (down ? 1 : -1);
    while (n >= 1 && n <= doc.lines && !doc.line(n).text.trim()) n += down ? 1 : -1;
    return n < 1 || n > doc.lines ? null : blockRange(state, doc.line(n).from);
}

const moveUpDown = (down) => (view) => {
    const block = blockRange(view.state, view.state.selection.main.head);
    const other = neighbour(view.state, block, down);
    if (!other) return true;
    if (!down) return moveBlock(view, block, other.from) || true;
    const after = neighbour(view.state, other, true);
    return moveBlock(view, block, after ? after.from : view.state.doc.length, other) || true;
};

function deleteBlock(view, block) {
    const { doc } = view.state;
    let to = block.to;
    while (to < doc.length && !doc.lineAt(to + 1).text.trim()) to = doc.lineAt(to + 1).to;
    view.dispatch({ changes: { from: block.from, to: Math.min(to + 1, doc.length) }, selection: { anchor: block.from }, userEvent: "delete" });
}

function blockMenu(view, block = blockRange(view.state, view.state.selection.main.head)) {
    const text = view.state.sliceDoc(block.from, block.to);
    const at = (run) => () => { view.focus(); view.dispatch({ selection: { anchor: block.from } }); run(); };
    pick({
        placeholder: "What should happen to this block?",
        items: [
            ...(block.kind ? [{ name: "Edit as text", icon: "code-xml", run: () => { view.focus(); view.dispatch({ selection: { anchor: block.to } }); } }]
                : TURN.map(([name, symbol, prefix]) => ({ name, icon: symbol, group: "Turn into", run: () => { view.dispatch({ selection: { anchor: block.from, head: block.to } }); turnInto(prefix)(view); view.dispatch({ selection: { anchor: view.state.selection.main.to } }); } }))),
            { name: "Duplicate", icon: "copy-plus", group: "Block", run: at(() => view.dispatch({ changes: { from: block.to, insert: (block.item ? "\n" : "\n\n") + text } })) },
            { name: "Move up", icon: "arrow-up", group: "Block", hint: keys("Alt+↑"), run: at(() => moveUpDown(false)(view)) },
            { name: "Move down", icon: "arrow-down", group: "Block", hint: keys("Alt+↓"), run: at(() => moveUpDown(true)(view)) },
            { name: "Copy", icon: "copy", group: "Block", run: () => copy(text) },
            { name: "Delete", icon: "trash-2", group: "Block", danger: true, run: at(() => deleteBlock(view, block)) },
        ],
    });
    return true;
}

const blockHandle = ViewPlugin.fromClass(class {
    constructor(view) {
        this.view = view;
        const add = button("Add below", "plus", () => {
            const { to } = this.block;
            const next = view.state.doc.sliceString(to, to + 2);
            const insert = view.state.doc.lineAt(to).text.trim() ? (next === "\n\n" || !next ? "\n\n/" : "\n\n/\n") : "/";
            view.focus();
            view.dispatch({ changes: { from: to, insert }, selection: { anchor: to + insert.trimEnd().length }, userEvent: "input.type" });
            startCompletion(view);
        }, { tabindex: "-1" });
        const grip = button("Drag to move, click for more", "grip-vertical", () => blockMenu(view, this.block), { tabindex: "-1", draggable: "true" });
        this.dom = h("div", { class: "cm-handle", hidden: true }, add, grip);
        this.drop = h("div", { class: "cm-drop", hidden: true });
        view.dom.append(this.dom, this.drop);
        grip.addEventListener("dragstart", (e) => {
            this.dragged = this.block;
            e.dataTransfer.setData("text/plain", view.state.sliceDoc(this.block.from, this.block.to));
            e.dataTransfer.effectAllowed = "move";
        });
        grip.addEventListener("dragend", () => { this.dragged = null; this.drop.hidden = true; });
        this.onMove = (e) => this.show(this.at(e.clientY));
        this.onOver = (e) => {
            if (!this.dragged) return;
            e.preventDefault();
            e.stopPropagation();
            const block = this.at(e.clientY);
            const box = this.box(block);
            const below = e.clientY - view.documentTop > (box.top + box.bottom) / 2;
            const next = below && neighbour(view.state, block, true);
            this.behind = below ? block : null;
            this.target = below ? (next ? next.from : view.state.doc.length) : block.from;
            this.drop.hidden = false;
            this.drop.style.top = `${(below ? box.bottom : box.top) + view.documentTop - view.dom.getBoundingClientRect().top}px`;
        };
        this.onDrop = (e) => {
            if (!this.dragged) return;
            e.preventDefault();
            e.stopPropagation();
            moveBlock(view, this.dragged, this.target, this.behind);
            this.dragged = null;
            this.drop.hidden = true;
            view.focus();
        };
        view.dom.addEventListener("mousemove", this.onMove);
        view.dom.addEventListener("mouseleave", () => { this.dom.hidden = !this.dragged; });
        view.dom.addEventListener("dragover", this.onOver, true);
        view.dom.addEventListener("drop", this.onDrop, true);
    }
    at(y) {
        const height = Math.max(0, Math.min(y - this.view.documentTop, this.view.contentHeight - 1));
        return blockRange(this.view.state, this.view.lineBlockAtHeight(height).from);
    }
    box(block) {
        return { top: this.view.lineBlockAt(block.from).top, bottom: this.view.lineBlockAt(block.to).bottom };
    }
    show(block) {
        this.block = block;
        this.dom.hidden = false;
        this.dom.style.top = `${this.box(block).top + this.view.documentTop - this.view.dom.getBoundingClientRect().top}px`;
    }
    update(u) {
        if (u.docChanged) this.dom.hidden = true;
        // Without a mouse there is no hovering: the handle follows the cursor.
        if (matchMedia("(hover: none)").matches && u.view.hasFocus && (u.selectionSet || u.focusChanged)) {
            u.view.requestMeasure({ read: () => blockRange(u.view.state, u.view.state.selection.main.head), write: (b) => this.show(b) });
        }
    }
    destroy() { this.dom.remove(); this.drop.remove(); }
});

/* ── Putting the editor together ─────────── */

const highlight = syntaxHighlighting(HighlightStyle.define([
    { tag: t.strong, fontWeight: "650" }, { tag: t.emphasis, fontStyle: "italic" },
    { tag: t.strikethrough, textDecoration: "line-through", color: "var(--text-dim)" },
    { tag: [t.processingInstruction, t.labelName, t.contentSeparator], color: "var(--text-dim)" },
    { tag: [t.comment, t.meta], color: "var(--text-dim)" }, { tag: [t.keyword, t.bool, t.null], color: "color-mix(in srgb, var(--accent) 50%, var(--bad))" },
    { tag: [t.string, t.special(t.string)], color: "var(--good)" }, { tag: [t.number, t.atom], color: "var(--warn)" },
    { tag: [t.propertyName, t.definition(t.propertyName), t.variableName, t.typeName], color: "var(--accent)" },
]));

const pasteAndType = EditorView.domEventHandlers({
    paste(e, view) {
        const files = [...(e.clipboardData?.files || [])];
        const text = e.clipboardData?.getData("text/plain").trim() || "";
        if (files.length && !text) {
            e.preventDefault();
            addPhotos(view, files);
            return true;
        }
        return false; // CodeMirror itself turns a pasted address on selected text into a link
    },
    click(e, view) {
        const link = e.target.closest("a[href]");
        if (link && view.dom.contains(link)) {
            const href = link.getAttribute("href");
            if (e.ctrlKey || e.metaKey || !href.startsWith("/")) return false;
            e.preventDefault();
            navigate(href);
            return true;
        }
        const url = (e.ctrlKey || e.metaKey) && e.target.closest("[data-url]")?.dataset.url;
        if (!url) return false;
        const known = links.get(url);
        if (known) navigate(known.url);
        else if (/^(https?|mailto|tel):/.test(url)) window.open(url, "_blank", "noopener");
        else if (url.startsWith("/")) navigate(url);
        return true;
    },
});

/** Typing * _ ` ~ around a selection formats it; "[] " starts a to-do. */
const typing = EditorView.inputHandler.of((view, from, to, text) => {
    if (view.composing) return false;
    const below = from === to && from && view.state.doc.lineAt(from);
    if (below && !below.length && blockAt(view.state, from - 1)?.kind === "table") {
        view.dispatch({ changes: { from, insert: `\n${text}` }, selection: { anchor: from + 1 + text.length }, userEvent: "input.type" });
        return true;
    }
    const mark = { "*": "*", _: "_", "`": "`", "~": "~~" }[text];
    if (mark && from !== to && !view.state.sliceDoc(from, to).includes("\n")) return wrap(mark)(view);
    if (text === " " && from === to) {
        const l = view.state.doc.lineAt(from);
        if (view.state.sliceDoc(l.from, from) === "[]") {
            view.dispatch({ changes: { from: l.from, to: from, insert: "- [ ] " }, selection: { anchor: l.from + 6 }, userEvent: "input.type" });
            return true;
        }
    }
    return false;
});

const inList = (view) => LIST.test(view.state.doc.lineAt(view.state.selection.main.head).text);

/** A Markdown editor inside `parent`. `blocks` allows live tables and values. */
export async function createEditor({ parent, doc, label, placeholder, blocks = true, onChange, onBlur, onEscape, onSave, onStart }) {
    if (!links.size) await loadLinks().catch(() => {});
    const view = new EditorView({
        parent,
        state: EditorState.create({
            doc,
            extensions: [
                history(), dropCursor(), search({ top: true }), EditorView.lineWrapping,
                markdown({ base: markdownLanguage, codeLanguages: (info) => LanguageDescription.matchLanguageName(codeLanguages, info), completeHTMLTags: false }),
                highlight, uploads, livePreview, blockField, selectionBar, blockHandle, touchKeys, pasteAndType, typing,
                placeholderText(placeholder),
                EditorView.contentAttributes.of({ "aria-label": label, spellcheck: "true", autocapitalize: "sentences", autocorrect: "on" }),
                EditorView.focusChangeEffect.of((_state, focusing) => setFocused.of(focusing)),
                autocompletion({
                    override: [slashSource(blocks), linkSource], icons: false, closeOnBlur: true, maxRenderedOptions: 60,
                    addToOptions: [{ render: (c) => icon(c.symbol, c.color), position: 20 }],
                    optionClass: () => "cm-choice",
                }),
                Prec.high(keymap.of([
                    { key: "Mod-b", run: wrap("**") }, { key: "Mod-i", run: wrap("*") }, { key: "Mod-e", run: wrap("`") },
                    { key: "Mod-Shift-x", run: wrap("~~") },
                    { key: "Mod-k", run: (v) => (v.state.selection.main.empty ? false : (insertLink(v), true)) },
                    { key: "Mod-Shift-k", run: (v) => (insertLink(v), true) },
                    ...TURN.filter((x) => x[3]).map(([, , prefix, key]) => ({ key: key.replace("Ctrl", "Mod").replaceAll("+", "-"), run: turnInto(prefix), preventDefault: true })),
                    { key: "Mod-Enter", run: (v) => toggleTask(v, v.state.selection.main.head) },
                    { key: "Mod-/", run: (v) => blockMenu(v) },
                    { key: "Mod-s", run: () => { onSave?.(); return true; } },
                    { key: "Alt-ArrowUp", run: moveUpDown(false) }, { key: "Alt-ArrowDown", run: moveUpDown(true) },
                    { key: "ArrowDown", run: (v) => completionStatus(v.state) !== "active" && enterTable(true)(v) },
                    { key: "ArrowUp", run: (v) => completionStatus(v.state) !== "active" && (enterTable(false)(v) || (onStart && v.state.selection.main.head <= v.state.doc.line(1).to && v.state.doc.line(1).length < 60 && onStart())) },
                    { key: "Backspace", run: backspaceBlock },
                    // Tab indents in lists only; elsewhere it leaves the editor, as keyboard users need.
                    { key: "Tab", run: (v) => completionStatus(v.state) !== "active" && inList(v) && indentMore(v), shift: (v) => inList(v) && indentLess(v) },
                    { key: "Escape", run: (v) => completionStatus(v.state) !== "active" && !!onEscape && (onEscape(), true) },
                ])),
                keymap.of([...completionKeymap, ...searchKeymap, ...historyKeymap, ...defaultKeymap]),
                EditorView.updateListener.of((u) => {
                    if (u.docChanged) onChange?.(u.state.doc.toString());
                    if (u.focusChanged && !u.view.hasFocus) {
                        // Not when the focus went to a picker, a table cell or a button of the editor.
                        setTimeout(() => view.left());
                    }
                }),
            ],
        }),
    });
    view.left = () => {
        if (!view.dom.contains(document.activeElement) && !document.querySelector("dialog[open]") && !view.state.field(uploads).length) onBlur?.();
    };
    // Capture, so that a picture dropped on a table or photo is not opened by the browser.
    const carriesFiles = (e) => e.dataTransfer.types.includes("Files");
    view.dom.addEventListener("dragover", (e) => { if (carriesFiles(e)) e.preventDefault(); }, true);
    view.dom.addEventListener("drop", (e) => {
        if (!carriesFiles(e)) return;
        e.preventDefault();
        e.stopPropagation();
        // The cursor goes where the picture was dropped, ready for the caption.
        view.dispatch({ selection: { anchor: view.posAtCoords({ x: e.clientX, y: e.clientY }, false) } });
        view.focus();
        addPhotos(view, [...e.dataTransfer.files]);
    }, true);
    return view;
}

/* ── Touch keyboards: no Ctrl+/, and "/" is hard to reach ── */

const touchKeys = ViewPlugin.fromClass(class {
    constructor(view) {
        const slash = () => {
            const { from, to } = view.state.selection.main;
            const text = /\S/.test(view.state.sliceDoc(from - 1, from)) ? " /" : "/";
            view.dispatch({ changes: { from, to, insert: text }, selection: { anchor: from + text.length }, userEvent: "input.type" });
        };
        // mousedown is stopped so that the editor keeps the focus and the keyboard stays.
        this.dom = h("div", { class: "cm-touch-keys", onmousedown: (e) => e.preventDefault() },
            button("Insert", "slash", slash), button("Menu for this block", "grip-vertical", () => blockMenu(view)));
        view.dom.append(this.dom);
        this.place = () => {
            const seen = window.visualViewport;
            this.dom.style.setProperty("--keyboard", `${Math.max(window.innerHeight - seen.height - seen.offsetTop, 0)}px`);
        };
        for (const type of ["resize", "scroll"]) window.visualViewport?.addEventListener(type, this.place);
    }

    destroy() {
        for (const type of ["resize", "scroll"]) window.visualViewport?.removeEventListener(type, this.place);
        this.dom.remove();
    }
});

/* ── The document page ───────────────────── */

const SHORTCUTS = [
    ["/", "Insert anything: headings, tables, live lists"], ["[[  or  @", "Link to a record or document"],
    ["Ctrl+K", "Jump anywhere; with text selected: make a link"], ["Ctrl+/", "Menu for this block"],
    ["Ctrl+B   Ctrl+I   Ctrl+E", "Bold, italic, code"], ["Alt+↑   Alt+↓", "Move the block"],
    ["Ctrl+Enter", "Tick or untick a to-do"], ["Ctrl+Z", "Undo"], ["# ,  - ,  1. ,  [] ,  > ,  ```", "Markdown works as you type"],
    ["{{table service status=active}}", "A live table, typed by hand"], ["{{chart service by:status}}", "A live chart"],
];

function showShortcuts() {
    const dialog = h("dialog", { class: "picker shortcuts", "aria-label": "Shortcuts" },
        h("h2", {}, "Writing in homebase"),
        h("dl", {}, SHORTCUTS.map(([key, text]) => h("div", {}, h("dt", {}, h("kbd", {}, keys(key))), h("dd", {}, text)))),
        h("form", { method: "dialog" }, h("button", { class: "btn" }, "Close")));
    dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
    dialog.addEventListener("close", () => dialog.remove());
    document.body.append(dialog);
    dialog.showModal();
}

/** Fills <hb-document> and keeps it saved. Returns a function that tears it down. */
export function mountDocument(root) {
    let id = root.getAttribute("doc-id");
    let view, timer, saving = null, closed = false, conflict = false;
    let stored = { title: "Untitled", description: "", markdown: "", related: JSON.parse(root.getAttribute("related") || "[]"), version: null };
    let now = { ...stored };
    const draftKey = () => `homebase-draft-${id || "new"}`;
    const KEYS = ["title", "description", "markdown", "related"];
    const changed = () => KEYS.filter((k) => JSON.stringify(now[k]) !== JSON.stringify(stored[k]));

    const status = h("span", { class: "doc-status", role: "status" });
    const banner = h("div", { class: "doc-banner", role: "alert", hidden: true });
    const line = (cls, name, hint) => h("div", {
        class: cls, contenteditable: "plaintext-only", role: "textbox", "aria-label": hint, "data-placeholder": hint, spellcheck: "true",
        oninput: (e) => {
            const text = e.target.textContent.replace(/\s*\n\s*/g, " ");
            if (!text) e.target.textContent = ""; // a leftover <br> would hide the placeholder
            now[name] = name === "title" ? text.trim() || "Untitled" : text.trim();
            if (name === "title") document.title = `${now.title} — homebase`;
            later();
        },
        onkeydown: (e) => {
            if (e.isComposing || !["Enter", "ArrowDown"].includes(e.key)) return;
            e.preventDefault();
            if (name === "title" && e.key === "ArrowDown") description.focus();
            else { view.focus(); view.dispatch({ selection: { anchor: 0 } }); }
        },
    });
    const title = line("doc-title", "title", "Untitled");
    title.setAttribute("aria-label", "Title");
    const description = line("doc-description", "description", "Add a short description");
    const related = h("div", { class: "doc-related" });
    const body = h("div", { class: "doc-body" });

    function fill(data) {
        stored = { ...stored, ...data };
        now = Object.fromEntries(KEYS.map((k) => [k, stored[k]]));
        show();
    }

    function show() {
        title.textContent = now.title === "Untitled" ? "" : now.title;
        description.textContent = now.description;
        drawRelated();
        if (view && view.state.doc.toString() !== now.markdown) {
            view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: now.markdown } });
        }
    }

    function drawRelated() {
        related.replaceChildren(
            ...now.related.map((link) => h("span", { class: "doc-chip" }, chip(link),
                button(`Remove ${links.get(link)?.name || "link"}`, "x", () => { now.related = now.related.filter((l) => l !== link); drawRelated(); save(); }))),
            h("button", { type: "button", class: "bar-chip", onclick: addRelated }, icon("plus"), now.related.length ? "Link" : "Link to a record"));
    }

    async function addRelated() {
        try {
            const [schema] = await Promise.all([getSchema(), loadLinks()]);
            const use = (link) => { now.related = [...now.related, link]; drawRelated(); save(); };
            pick({
                placeholder: "What is this document about?",
                items: linkItems(pickable().filter((l) => !now.related.includes(l.link) && !l.link.startsWith("homebase://document/"))),
                extra: (q) => createItems(schema, q, (l) => use(l.link)),
                onPick: (item) => use(item.link),
            });
        } catch (error) { toast(error.message); }
    }

    function say(text, kind = "") { status.textContent = text; status.dataset.kind = kind; }

    // Every change is kept in this browser until the server has it.
    function keepDraft() {
        try {
            if (changed().length) localStorage.setItem(draftKey(), JSON.stringify({ now, version: stored.version }));
            else localStorage.removeItem(draftKey());
        } catch { /* storage full or blocked: the server copy is still tried */ }
    }

    function later(wait = 800) {
        clearTimeout(timer);
        if (conflict || !changed().length) { keepDraft(); return; }
        keepDraft();
        say("Saving…");
        timer = setTimeout(save, wait);
    }

    async function save() {
        clearTimeout(timer);
        if (saving) { await saving; return changed().length && !conflict ? save() : undefined; }
        const dirty = changed();
        if (conflict || !dirty.length) return;
        const sent = structuredClone(now);
        saving = send(dirty, sent);
        const ok = await saving;
        saving = null;
        if (ok && changed().length) later();
    }

    async function send(dirty, sent) {
        const size = sent.markdown.length;
        const options = { keepalive: size < 20000 }; // browsers refuse larger bodies after leaving
        try {
            let answer;
            if (!id) {
                const form = new URLSearchParams({ title: sent.title, description: sent.description, markdown: sent.markdown });
                sent.related.forEach((r) => form.append("related_entities", r));
                const response = await fetch("/api/document", { method: "POST", body: form, ...options });
                if (!response.ok) throw Object.assign(new Error(`The server answered ${response.status}.`), { status: response.status });
                answer = await response.json();
                localStorage.removeItem(draftKey());
                id = String(answer.id);
                root.setAttribute("doc-id", id);
                if (!closed) window.history.replaceState(window.history.state, "", `/document/${id}`);
            } else {
                answer = await api(`/api/document/${id}`, {
                    method: "PUT", ...options,
                    body: { ...Object.fromEntries(dirty.map((k) => [k, sent[k]])), version: stored.version },
                });
            }
            if (dirty.includes("title") || !stored.version) documentsChanged();
            stored = { ...sent, version: answer.version };
            keepDraft();
            if (!changed().length) say("Saved", "ok");
            return true;
        } catch (error) {
            if (error.status === 401) {
                say("Not saved: logged out. Your text is kept in this browser. ", "bad");
                status.append(h("a", { href: "/login", target: "_blank", rel: "opener" }, "Log in again"));
                return false;
            }
            if (error.status === 409) return clash(error.data, sent);
            if (error.status === 404) say("This document was deleted. Copy your text before leaving.", "bad");
            else if (error.status && error.status < 500) say(error.message, "bad");
            else {
                say("Not saved yet. Your text is kept in this browser; trying again…", "bad");
                if (!closed) timer = setTimeout(save, 4000);
            }
            return false;
        }
    }

    function clash(theirs, mine) {
        if (KEYS.every((k) => JSON.stringify(theirs[k]) === JSON.stringify(mine[k]))) {
            stored = { ...stored, ...theirs };
            say("Saved", "ok");
            keepDraft();
            return true;
        }
        conflict = true;
        say("Not saved", "bad");
        const end = () => { conflict = false; banner.hidden = true; };
        banner.hidden = false;
        banner.replaceChildren(icon("git-compare-arrows"),
            h("p", {}, h("strong", {}, "This document was changed somewhere else."), " Your version is not saved yet."),
            h("button", { type: "button", class: "btn", onclick: () => { stored.version = theirs.version; end(); save(); } }, "Keep mine"),
            h("button", { type: "button", class: "btn", onclick: () => { copy(now.markdown); end(); fill(theirs); keepDraft(); say("Saved", "ok"); } }, "Load the other one (copies mine)"));
        return false;
    }

    const flush = () => { if (changed().length) save(); };

    const pin = button("Pin to the side bar", "pin", async () => {
        await save();
        if (!id) return toast("Write something first");
        const pinned = !root.hasAttribute("pinned");
        try {
            await api(`/api/document/${id}`, { method: "PUT", body: { pinned } });
        } catch (error) { return toast(error.message); }
        root.toggleAttribute("pinned", pinned);
        pin.setAttribute("aria-pressed", pinned);
        documentsChanged();
        toast(pinned ? "Pinned to the side bar" : "No longer in the side bar");
    }, { "aria-pressed": String(root.hasAttribute("pinned")) });

    async function menu() {
        await save();
        const handbook = root.hasAttribute("handbook");
        pick({
            placeholder: "Document…",
            items: [
                { name: "Shortcuts and commands", icon: "keyboard", run: showShortcuts },
                { name: "Copy as Markdown", icon: "copy", run: () => copy(`# ${now.title}\n\n${now.markdown}`) },
                handbook ? { name: "Open the reader view", icon: "heart-handshake", run: () => navigate("/handbook") }
                    : id && { name: "Use as handbook", icon: "heart-handshake", run: () => api(`/api/document/${id}/handbook`, { method: "POST" }).then(() => { root.setAttribute("handbook", ""); toast("This is now the handbook"); }, (e) => toast(e.message)) },
                handbook && { name: "Print or save as PDF", icon: "printer", run: () => navigate("/handbook/print") },
                id && { name: "Delete document", icon: "trash-2", danger: true, run: remove },
            ].filter(Boolean),
        });
    }

    async function remove() {
        // Undo brings back what the server has, so it must have everything.
        if (changed().length) return toast("Not deleted: your latest text is not saved yet");
        await deleteWithUndo(`/api/document/${id}`, now.title, () => navigate("/document/"));
    }

    // Leaving the page or switching the tab saves at once.
    const onHide = () => { if (document.visibilityState === "hidden") flush(); };
    document.addEventListener("visibilitychange", onHide);
    window.addEventListener("pagehide", flush);
    window.addEventListener("focus", flush); // back from logging in again
    root.addEventListener("focusout", flush);

    (async () => {
        let data = null;
        try {
            [data] = await Promise.all([id ? api(`/api/document/${id}`) : null, loadLinks()]);
        } catch (error) {
            if (id && !data) { toast(`The editor could not load this document: ${error.message}`); return; }
        }
        if (closed) return;
        if (data) stored = { ...stored, ...data };
        now = Object.fromEntries(KEYS.map((k) => [k, stored[k]]));
        let draft = null;
        try { draft = JSON.parse(localStorage.getItem(draftKey())); } catch { /* damaged: ignore */ }
        if (draft?.now && KEYS.some((k) => JSON.stringify(draft.now[k]) !== JSON.stringify(stored[k]))) {
            now = { ...now, ...draft.now };
            if (draft.version !== stored.version) stored.version = draft.version || "outdated"; // asks which one to keep
        }
        root.replaceChildren(
            h("div", { class: "doc-bar" }, h("a", { href: "/document/", onclick: (e) => { e.preventDefault(); navigate("/document/"); } }, "Documents"), status,
                pin, button("More", "ellipsis", menu)),
            banner, title, description, related, body);
        view = await createEditor({
            parent: body, doc: now.markdown, label: "Document text",
            placeholder: "Write something, type / for commands or [[ to link a record…",
            onChange: (text) => { now.markdown = text; later(); },
            onSave: () => { save().then(() => { if (!changed().length) say("Saved. This happens by itself.", "ok"); }); },
            onStart: () => { description.focus(); getSelection().selectAllChildren(description); getSelection().collapseToEnd(); return true; },
        });
        if (closed) { view.destroy(); return; }
        show();
        if (!id) title.focus();
        if (changed().length && draft) { say("Restored unsaved changes"); save(); }
    })();

    // A click in the empty space below the text continues writing there.
    body.addEventListener("mousedown", (e) => {
        if (e.target !== body || !view) return;
        e.preventDefault();
        view.focus();
        view.dispatch({ selection: { anchor: view.state.doc.length } });
    });

    return () => {
        closed = true;
        flush();
        clearTimeout(timer);
        document.removeEventListener("visibilitychange", onHide);
        window.removeEventListener("pagehide", flush);
        window.removeEventListener("focus", flush);
        view?.destroy();
    };
}
