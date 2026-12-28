// Replaces @codemirror/lang-html (and with it CSS and JavaScript support) in the
// bundle: raw HTML in documents is shown as text, so it needs no highlighting.
import { StreamLanguage, LanguageSupport } from "@codemirror/language";
const plain = StreamLanguage.define({ token: (stream) => { stream.skipToEnd(); return null; } });
export const html = () => new LanguageSupport(plain);
export const htmlCompletionSource = () => null;
