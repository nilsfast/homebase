export { EditorState, StateField, StateEffect, Annotation, Compartment, Prec, RangeSetBuilder, EditorSelection } from "@codemirror/state";
export { EditorView, ViewPlugin, Decoration, WidgetType, keymap, placeholder, drawSelection, dropCursor, showTooltip } from "@codemirror/view";
export { defaultKeymap, history, historyKeymap, redo, indentMore, indentLess, moveLineUp, moveLineDown, undo } from "@codemirror/commands";
export { syntaxTree, ensureSyntaxTree, syntaxHighlighting, HighlightStyle, StreamLanguage, LanguageDescription, LanguageSupport } from "@codemirror/language";
export { autocompletion, completionKeymap, startCompletion, completionStatus } from "@codemirror/autocomplete";
export { markdown, markdownLanguage, markdownKeymap } from "@codemirror/lang-markdown";
export { search, searchKeymap } from "@codemirror/search";
export { tags } from "@lezer/highlight";
import { StreamLanguage, LanguageDescription, LanguageSupport } from "@codemirror/language";
import { json } from "@codemirror/lang-json";
import { yaml } from "@codemirror/legacy-modes/mode/yaml";
import { shell } from "@codemirror/legacy-modes/mode/shell";
import { dockerFile } from "@codemirror/legacy-modes/mode/dockerfile";
import { toml } from "@codemirror/legacy-modes/mode/toml";
import { nginx } from "@codemirror/legacy-modes/mode/nginx";
const mode = (name, alias, parser) => LanguageDescription.of({ name, alias, support: new LanguageSupport(StreamLanguage.define(parser)) });
export const codeLanguages = [
  mode("yaml", ["yml", "compose"], yaml), mode("shell", ["sh", "bash", "zsh", "console"], shell),
  mode("dockerfile", ["docker"], dockerFile), mode("toml", ["ini"], toml), mode("nginx", [], nginx),
  LanguageDescription.of({ name: "json", support: json() }),
];
