"""The app's themes: colours and fonts, and nothing else. See docs/THEMES.md.

A theme is plain data in themes.json: a name, a label a person reads, the version of the app it first came with,
two font stacks, and a value for every named colour (a "token"), once for a light device and once for a dark one,
or once for both. It carries no code. Everything in it is checked here, strictly, before any of it is used.

The page (app_page.html) carries every theme the app ships, written into it from themes.json by running this file:

    python3 -m factory.themes            # writes them into the page
    python3 -m factory.themes --check    # says whether the page is up to date with themes.json

so the page is the same bytes whatever theme a floor uses, and the server changes nothing in it but the name of the
floor's own theme (`page_for`), and that only when the floor's theme is not the first one, classic. A person's own
choice is made in their browser and never reaches the server.

A theme changes how the floor looks, never what it means: go, wait and stop keep their roles in every theme, and the
tests (tests/test_themes.py) hold every theme to that, and to words that can be read on the ground they sit on. Words
written in a state's colour use that state's ink (go-ink, wait-ink, stop-ink), never the state colour itself, so that
making words readable never moves the signal.
"""

from __future__ import annotations

import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
DATA = HERE / "themes.json"
PAGE = HERE / "app_page.html"

NAME = re.compile(r"[a-z][a-z0-9-]{1,30}")
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ,.'()-]{0,39}")
COLOUR = re.compile(r"#[0-9a-f]{6}")
FAMILY = re.compile(r"-?[A-Za-z][A-Za-z0-9 -]{0,39}")
VERSION = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,4}")
VARIANTS = ("light", "dark")
SCHEMES = ("light", "dark")
FONTS = ("mono", "sans")
# The states, and the ink each one's words are written in. A state's colour is the signal (lamps, crates, bays, marks,
# the key); its ink is only for words, so that words can be made readable without moving the signal.
STATES = ("go", "wait", "stop")
INKS = tuple(state + "-ink" for state in STATES)
DEFAULT = "classic"
KEY = "factory.theme"          # where a person's own choice is kept in their browser (localStorage)
BEGIN, END = "<!-- THEMES BEGIN", "<!-- THEMES END -->"
MARK = 'data-theme="classic" data-floor-theme="classic"'


class ThemeError(ValueError):
    pass


def load(path: pathlib.Path = DATA) -> dict:
    """themes.json, read and checked: anything not exactly as it should be is refused, with what is wrong."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ThemeError(f"{path.name} cannot be read: {e}") from None
    return checked(data)


def checked(data) -> dict:
    if not isinstance(data, dict) or not isinstance(data.get("tokens"), dict) or not isinstance(data.get("themes"), list) or not data["themes"]:
        raise ThemeError("themes.json has `tokens` (each named colour and what it is for) and `themes` (a list, classic first).")
    tokens = list(data["tokens"])
    for token in tokens:
        if not NAME.fullmatch(token) or not isinstance(data["tokens"][token], str) or not data["tokens"][token].strip():
            raise ThemeError(f"A token is named in lower-case letters, digits and dashes, and says what it is for: {token!r} does not.")
    if not set(STATES + INKS) <= set(tokens):
        raise ThemeError("themes.json names the three states (go, wait, stop) and an ink for the words of each: go-ink, wait-ink, stop-ink.")
    if set(data.get("fonts") or {}) != set(FONTS):
        raise ThemeError("themes.json says what each of the two font stacks is for: `mono` and `sans`.")
    seen = set()
    for theme in data["themes"]:
        if not isinstance(theme, dict):
            raise ThemeError("Each theme is an object.")
        name = theme.get("name")
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise ThemeError(f"A theme's name is lower-case letters, digits and dashes, starting with a letter: {name!r} is not.")
        if name in seen:
            raise ThemeError(f"Two themes are called {name}.")
        seen.add(name)
        allowed = {"name", "label", "since", "fonts", *VARIANTS}
        if set(theme) - allowed:
            raise ThemeError(f"The theme {name} has {', '.join(sorted(set(theme) - allowed))}: a theme has only a name, a label, since, fonts, light and dark.")
        if not isinstance(theme.get("label"), str) or not LABEL.fullmatch(theme["label"]):
            raise ThemeError(f"The theme {name} needs a label of plain words, at most 40 letters.")
        if not isinstance(theme.get("since"), str) or not VERSION.fullmatch(theme["since"]):
            raise ThemeError(f"The theme {name} says the version it first came with, such as 0.83.0 (`since`).")
        fonts = theme.get("fonts")
        if not isinstance(fonts, dict) or set(fonts) != set(FONTS):
            raise ThemeError(f"The theme {name} gives both font stacks, `mono` and `sans`.")
        for which, stack in fonts.items():
            if not isinstance(stack, list) or not stack or not all(isinstance(f, str) and FAMILY.fullmatch(f) for f in stack):
                raise ThemeError(f"The theme {name}'s {which} fonts are a list of font names: letters, digits, spaces and dashes only.")
            if stack[-1] not in ("monospace", "sans-serif", "serif"):
                raise ThemeError(f"The theme {name}'s {which} fonts end with a generic family (monospace, sans-serif or serif), so there is always one.")
        variants = [v for v in VARIANTS if v in theme]
        if not variants:
            raise ThemeError(f"The theme {name} gives its colours: `light`, `dark`, or both.")
        if len(variants) == 1 and not (isinstance(theme[variants[0]], dict) and theme[variants[0]].get("scheme")):
            raise ThemeError(f"The theme {name} has one set of colours for every device, so it says whether that set is light or dark (`scheme`).")
        for variant in variants:
            colours = theme[variant]
            if not isinstance(colours, dict):
                raise ThemeError(f"The theme {name}'s {variant} colours are an object.")
            scheme = colours.get("scheme")
            if scheme is not None and scheme not in SCHEMES:
                raise ThemeError(f"The theme {name}'s {variant} scheme is light or dark.")
            given = set(colours) - {"scheme"}
            if given != set(tokens):
                missing, extra = sorted(set(tokens) - given), sorted(given - set(tokens))
                raise ThemeError(f"The theme {name}'s {variant} colours give every token and nothing else"
                                 + (f": missing {', '.join(missing)}" if missing else "") + (f"; not a token: {', '.join(extra)}" if extra else "") + ".")
            for token in tokens:
                if not isinstance(colours[token], str) or not COLOUR.fullmatch(colours[token]):
                    raise ThemeError(f"The theme {name}'s {variant} {token} is a colour written #rrggbb in lower case: {colours[token]!r} is not.")
    first = data["themes"][0]
    if first["name"] != DEFAULT or not all(v in first for v in VARIANTS):
        raise ThemeError("The first theme is classic, with a light and a dark set of colours: it is the one a floor has when nobody chose another.")
    return data


def names(data: dict | None = None) -> list[str]:
    return [t["name"] for t in (data or load())["themes"]]


def stack(families: list[str]) -> str:
    return ", ".join(f'"{f}"' if " " in f else f for f in families)


def block(selector: str, theme: dict, variant: str, tokens: list[str], indent: str = "  ") -> str:
    colours = theme[variant]
    lines = [f"--{t}: {colours[t]};" for t in tokens] + [f"--{which}: {stack(theme['fonts'][which])};" for which in FONTS]
    if colours.get("scheme"):
        lines.append(f"color-scheme: {colours['scheme']};")
    rows, row = [], ""
    for one in lines:                                   # a few to a line, as the page has always had them
        if row and len(row) + len(one) > 150:
            rows.append(row)
            row = ""
        row = (row + " " + one).strip()
    rows.append(row)
    inner = indent + "  "
    return f"{indent}{selector} {{\n" + "\n".join(inner + r for r in rows) + f"\n{indent}}}"


def css(data: dict | None = None) -> str:
    """Every theme, as CSS custom properties. Classic is the page's own (`:root`); any other is put on by the
    `data-theme` attribute of the page's root. A theme with a light and a dark set follows the device; one with a
    single set has it on every device."""
    data = data or load()
    tokens = list(data["tokens"])
    out = []
    for i, theme in enumerate(data["themes"]):
        selector = ":root" if i == 0 else f':root[data-theme="{theme["name"]}"]'
        variants = [v for v in VARIANTS if v in theme]
        if len(variants) == 1:
            out.append(block(selector, theme, variants[0], tokens))
            continue
        out.append(block(selector, theme, "light", tokens))
        out.append("  @media (prefers-color-scheme: dark) {\n" + block(selector, theme, "dark", tokens, "    ") + "\n  }")
    return "\n".join(out)


def region(data: dict | None = None) -> str:
    """What stands between the markers in the page: the themes' styles, and the small script that puts on a
    person's own choice before anything is drawn. Only a name in this list is ever put on."""
    data = data or load()
    listed = json.dumps([{"name": t["name"], "label": t["label"]} for t in data["themes"]])
    return (f"{BEGIN}: written from factory/themes.json by `python3 -m factory.themes`. Change that file and run it; do not change this by hand. -->\n"
            f"<style>\n  /* The themes: named colours and fonts. A theme changes how the floor looks, never what it means. */\n{css(data)}\n</style>\n"
            "<script>\n\"use strict\";\n"
            f"const THEMES = {listed}, THEME_KEY = {json.dumps(KEY)};\n"
            "// A person's own theme, kept in this browser alone and never sent anywhere, put on before anything is drawn. Only\n"
            "// the name of a theme the app ships is taken; anything else in the browser's storage, or none, leaves the floor's own.\n"
            "(() => { let mine = null; try { mine = localStorage.getItem(THEME_KEY); } catch (e) { /* a browser that keeps nothing */ }\n"
            "  if (THEMES.some(t => t.name === mine)) document.documentElement.setAttribute(\"data-theme\", mine); })();\n"
            f"</script>\n{END}")


def written(page: str, data: dict | None = None) -> str:
    """The page with its themes written in afresh."""
    start, end = page.find(BEGIN), page.find(END)
    if start < 0 or end < start or page.count(BEGIN) != 1 or page.count(END) != 1:
        raise ThemeError("The page has no one place for the themes (its THEMES BEGIN and THEMES END markers).")
    return page[:start] + region(data) + page[end + len(END):]


def page_for(page: bytes, name: str, data: dict | None = None) -> bytes:
    """The page as a floor whose own theme is `name` serves it. Classic: the page as it is, byte for byte. Any
    other: the one place that names the floor's theme names it instead. Only a name the app ships is taken."""
    if name not in names(data):
        raise ThemeError(f"There is no theme called {name!r}.")
    if name == DEFAULT:
        return page
    mark = MARK.encode()
    if page.count(mark) != 1:
        raise ThemeError("The page does not name its theme in the one place it should.")
    return page.replace(mark, f'data-theme="{name}" data-floor-theme="{name}"'.encode())


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        data = load()
        page = PAGE.read_text(encoding="utf-8")
        new = written(page, data)
    except ThemeError as e:
        print(str(e), file=sys.stderr)
        return 2
    if argv == ["--check"]:
        if new != page:
            print("The page's themes are not what themes.json says: run `python3 -m factory.themes`.", file=sys.stderr)
            return 1
        print("The page's themes are as themes.json says.")
        return 0
    if argv:
        print("usage: python3 -m factory.themes [--check]", file=sys.stderr)
        return 2
    if new != page:
        PAGE.write_text(new, encoding="utf-8")
        print(f"Wrote {len(data['themes'])} themes into {PAGE.name}.")
    else:
        print("The page's themes were already as themes.json says.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
