import re
from collections.abc import Callable
from functools import lru_cache

from markdown_it import MarkdownIt
from markdown_it.common.utils import escapeHtml
from markdown_it.token import Token
from markupsafe import Markup

# js-default: tables on, raw HTML escaped, javascript:/file:/data: links refused.
# breaks: a line break stays a line break, as in the editor.
_md = MarkdownIt("js-default", {"breaks": True})

# An uploaded picture (server/files.py); the group is its file name.
PHOTO = re.compile(r"/files/([0-9a-f]{64}\.(?:jpg|png|webp|gif))")


def _image(renderer, tokens, i, options, env) -> str:
    """Our pictures get their caption and a plain link to the full size."""
    token = tokens[i]
    src = str(token.attrs.get("src", ""))
    if not PHOTO.fullmatch(src):
        return renderer.image(tokens, i, options, env)
    alt = escapeHtml(renderer.renderInlineAsText(token.children or [], options, env))
    html = f'<img src="{src}" alt="{alt}">'
    # No link inside a link.
    if sum(t.nesting for t in tokens[:i] if t.type.startswith("link_")) == 0:
        html = f'<a href="{src}">{html}</a>'
    if alt:  # read once: as the alt text
        html += f'<span class="photo-caption" aria-hidden="true">{alt}</span>'
    return f'<span class="photo">{html}</span>'


_md.add_render_rule("image", _image)

_TASK = re.compile(r"\[([ xX])\] ")
_CALLOUT = re.compile(r"\[!(\w+)\][ \t]*")
CALLOUTS = ("note", "tip", "important", "warning", "caution")


def _tasks_and_callouts(tokens: list[Token]) -> None:
    """- [ ] to do, - [x] done, and > [!warning] Title."""
    for outer, paragraph, inline in zip(tokens, tokens[1:], tokens[2:]):
        if paragraph.type != "paragraph_open" or not inline.children:
            continue
        children = inline.children
        first = children[0]
        if outer.type == "list_item_open" and (task := _TASK.match(first.content)):
            outer.attrSet("class", "task")
            mark = "☐" if task[1] == " " else "☑"
            first.content = f"{mark} {first.content[task.end() :]}"
        elif outer.type == "blockquote_open" and (
            callout := _CALLOUT.match(first.content)
        ):
            kind = callout[1].lower()
            style = kind if kind in CALLOUTS else "note"
            outer.attrSet("class", f"callout callout-{style}")
            first.content = first.content[callout.end() :]
            end = next(
                (i for i, c in enumerate(children) if c.type.endswith("break")),
                len(children),
            )
            if end == 1 and not first.content:
                first.content = kind.capitalize()
            children.insert(end, Token("strong_close", "strong", -1))
            children.insert(0, Token("strong_open", "strong", 1))


Resolve = Callable[[str], tuple[str, str | None]]


def render_markdown(text: str, resolve: Resolve) -> Markup:
    """Render untrusted Markdown to safe HTML.

    `resolve` turns a homebase:// link into (current name, URL or None).
    <homebase://host/1> shows the record's current name; [text](homebase://host/1)
    keeps its own text. Without a URL the name is shown as plain text.
    """
    html = _without_links(text or "")
    return _render(text, resolve) if html is None else html


@lru_cache(maxsize=4096)  # more than one printed handbook needs
def _without_links(text: str) -> Markup | None:
    """The HTML, or None if it depends on records, whose names can change."""
    links: list[str] = []

    def resolve(link: str) -> tuple[str, None]:
        links.append(link)
        return "", None

    html = _render(text, resolve)
    return None if links else html


def _render(text: str, resolve: Resolve) -> Markup:
    tokens = _md.parse(text)
    for token in tokens:
        plain = False
        children = token.children or []
        for i, child in enumerate(children):
            if child.type == "link_open":
                link = str(child.attrs.get("href", ""))
                if not link.startswith("homebase://"):
                    continue
                name, url = resolve(link)
                if child.markup == "autolink":
                    children[i + 1].content = name
                plain = url is None
                child.attrs = {} if url is None else {"href": url}
                child.tag = "span" if plain else "a"
            elif child.type == "link_close" and plain:
                child.tag, plain = "span", False
    _tasks_and_callouts(tokens)
    return Markup(_md.renderer.render(tokens, _md.options, {}))
