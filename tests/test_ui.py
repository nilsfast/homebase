"""Static checks of the common UI language: no server needed."""

import re
from pathlib import Path

SERVER = Path(__file__).parent.parent / "src" / "homebase" / "server"
CSS = {
    name: re.sub(r"/\*.*?\*/", "", (SERVER / "static" / name).read_text(), flags=re.S)
    for name in ("style.css", "editor.css", "graphics.css", "graph.css")
}
TOKENS = re.search(r":root \{(.*?)\n\}", CSS["style.css"], re.S)
assert TOKENS
# The handbook and print pages have their own style sheets.
TEMPLATES = [
    p for p in (SERVER / "templates").rglob("*.html") if p.parent.name != "handbook"
]


def test_no_inline_styles() -> None:
    assert [p.name for p in TEMPLATES if re.search(r"\sstyle=", p.read_text())] == []


def _outside_tokens() -> str:
    assert TOKENS
    # The series colours of charts are tokens too, all named --chart-…
    charts = re.sub(r"--chart-[\w-]+:\s*#\w{6};", "", CSS["graphics.css"])
    return CSS["style.css"].replace(TOKENS[1], "") + CSS["editor.css"] + charts


def test_colours_come_from_tokens() -> None:
    raw = re.findall(
        r"#[0-9a-fA-F]{3,8}(?![\w-])|\b(?:rgba?|hsla?)\(|:[^;{}]*(?<![-\w])(?:white|black)(?![-\w])",
        _outside_tokens(),
    )
    assert raw == []


def test_font_sizes_and_radii_come_from_tokens() -> None:
    css = _outside_tokens()
    sizes = re.findall(r"font-size:\s*([^;}]+)", css)
    # The size in the `font:` shorthand comes before the family.
    sizes += [
        m for m in re.findall(r"(?<![-\w])font:\s*([^;}]+)", css) if m != "inherit"
    ]
    for value in sizes:
        assert re.search(r"^(inherit$|(\d+ )?var\(--size-\d+\))", value.strip()), value

    for value in re.findall(r"radius:\s*([^;}]+)", css):
        for part in value.replace("!important", "").split():
            assert re.fullmatch(r"var\(--radius-\d+\)|0|50%|inherit", part), value


def _palette(mode: int) -> dict[str, str]:
    assert TOKENS
    colours = {}
    for name, value in re.findall(r"--([\w-]+):\s*([^;]+);", TOKENS[1]):
        if pair := re.fullmatch(r"light-dark\((#\w{6}), (#\w{6})\)", value):
            colours[name] = pair[mode + 1]
        elif re.fullmatch(r"#\w{6}", value):
            colours[name] = value
    return colours


def _contrast(a: str, b: str) -> float:
    def luminance(colour: str) -> float:
        channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
            for c in channels
        )
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    light, dark = sorted((luminance(a), luminance(b)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def test_contrast_in_both_modes() -> None:
    for mode, name in enumerate(("light", "dark")):
        c = _palette(mode)
        pairs = [
            (fg, bg, 4.5)
            for fg in ("text", "text-dim", "accent", "good", "warn", "bad")
            for bg in ("bg", "surface", "hover")
        ]
        pairs.append(("on-accent", "accent", 4.5))
        # Record type icons: symbols, so 3:1, against the icon box and the page.
        for n in range(1, 13):
            pairs.append(("on-rainbow", f"rainbow-{n}", 3))
            pairs.append((f"rainbow-{n}", "bg", 3))
            pairs.append((f"rainbow-{n}", "surface", 3))
        low = [
            f"{name}: {fg} on {bg} is {_contrast(c[fg], c[bg]):.2f}"
            for fg, bg, minimum in pairs
            if _contrast(c[fg], c[bg]) < minimum
        ]
        assert low == []


def _mix(a: str, b: str, share: float) -> str:
    """color-mix(in srgb, a share, b)."""
    pairs = [(int(a[i : i + 2], 16), int(b[i : i + 2], 16)) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x * share + y * (1 - share)):02x}" for x, y in pairs)


def test_side_bar_icons_are_visible_in_both_modes() -> None:
    """The symbols without a box, on the side bar and on its active row."""
    for mode in (0, 1):
        c = _palette(mode)
        bar = _mix(c["text"], c["bg"], 0.03)
        active = _mix(c["text"], bar, 0.08)
        for n in range(1, 13):
            ink = c[f"rainbow-{n}"]
            if mode:  # lightened on a dark page, see .icon.nav-icon
                ink = _mix(ink, c["text"], 0.7)
            for background in (bar, active, c["bg"]):
                assert _contrast(ink, background) >= 3, (mode, n, background)


def test_dark_charts_are_the_same_by_choice_and_by_system() -> None:
    dark = re.findall(
        r":root(?::not\(\[data-theme\]\)|\[data-theme=\"dark\"\]) \.chart \{(.*?)\}",
        CSS["graphics.css"],
        re.S,
    )
    assert len(dark) == 2 and dark[0] == dark[1]
