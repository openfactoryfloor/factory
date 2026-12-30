"""factory/themes.py and the themes in the page: colours and fonts only, classic the look the floor always had (but for
the inks its words were given in 0.84.1),
words that can be read in every theme, and states that keep their meaning."""
import colorsys
import contextlib
import copy
import io
import json
import os
import pathlib
import re
import unittest
from unittest import mock

from factory import app, themes

PAGE = pathlib.Path(app.PAGE).read_text(encoding="utf-8")

# The floor's colours and fonts as they were before there were themes (version 0.82.0), copied from that page. Classic
# is these, exactly.
BEFORE_LIGHT = {"floor": "#efece3", "card": "#fffdf8", "ink": "#23211d", "soft": "#6a655a", "rule": "#d6d0c0", "steel": "#8f96a3", "steel-dark": "#5d6470",
                "steel-light": "#c9ced6", "belt": "#3b3f47", "belt-mark": "#7a808c", "on-steel": "#3a3d44", "crate": "#ead9b8", "crate-edge": "#9a7b45", "crate-ink": "#2c2110",
                "go": "#2e9e63", "wait": "#e0a12b", "stop": "#d2493b", "idle": "#a9a59a", "plate": "#23211d", "plate-ink": "#f4f1e8", "accent": "#1f4e79",
                "mono": 'ui-monospace, "SF Mono", Menlo, Consolas, monospace', "sans": 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif'}
BEFORE_DARK = {**BEFORE_LIGHT, "floor": "#17181c", "card": "#1f2127", "ink": "#ecebe6", "soft": "#a19f97", "rule": "#353842", "steel": "#6f7684", "steel-dark": "#474c57",
               "steel-light": "#969ca8", "belt": "#3f4552", "belt-mark": "#9aa1b0", "on-steel": "#15161a", "crate": "#d8c39a", "crate-edge": "#8a6c3a", "crate-ink": "#20180a",
               "plate": "#ecebe6", "plate-ink": "#17181c", "accent": "#8fbce6", "color-scheme": "dark"}
# What became a token, and the colour that stood in its place: the tick and cross were drawn white; the number on a
# green or red crate was the crate's own ink on a light device and the page's ink on a dark one.
BECAME_LIGHT = {"mark-ink": "#ffffff", "crate-state-ink": BEFORE_LIGHT["crate-ink"]}
BECAME_DARK = {"mark-ink": "#ffffff", "crate-state-ink": BEFORE_DARK["ink"]}
# In 0.84.1 classic's words were mended where they fell short of 4.5 to 1, without moving a state's colour: words
# written in a state's colour got an ink of their own (each the least move from its state that reads on every ground
# it is written on), and the quiet words a shade more contrast. The states themselves (lamps, crates, bays) are as
# they always were.
MENDED_LIGHT = {"soft": "#686359", "go-ink": "#2e9e63", "wait-ink": "#b8811b", "stop-ink": "#d14435"}
MENDED_DARK = {"soft": "#a4a29a", "go-ink": "#2e9e63", "wait-ink": "#e0a12b", "stop-ink": "#d96458"}


def declared(css: str) -> dict:
    return dict(re.findall(r"--([a-z-]+):\s*([^;]+);", css)) | dict(re.findall(r"(?<![-\w])(color-scheme):\s*([^;]+);", css))


def rgb(colour):
    return [int(colour[i:i + 2], 16) for i in (1, 3, 5)]


def mix(a, share, b):
    """color-mix(in srgb, A share%, B), as the page writes it."""
    return "#" + "".join(f"{round(x * share + y * (1 - share)):02x}" for x, y in zip(rgb(a), rgb(b)))


def luminance(colour):
    c = [x / 255 for x in rgb(colour)]
    c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def pairs(t):
    """Every place the page puts words on a ground, by the rule that draws it: (where, words, ground)."""
    return [("words on the page", t["ink"], t["floor"]), ("words in a window", t["ink"], t["card"]),
            ("quiet words on the page (labels, the key, the drawing's small print)", t["soft"], t["floor"]), ("quiet words in a window", t["soft"], t["card"]),
            ("what a station does (.small.on-steel on .steel-light)", t["on-steel"], t["steel-light"]), ("a plain crate's number", t["crate-ink"], t["crate"]),
            ("a sent-back crate's number (.crate.c-stop)", t["crate-state-ink"], mix(t["stop"], .55, t["card"])), ("a passed crate's number (.crate.c-go)", t["crate-state-ink"], mix(t["go"], .45, t["card"])),
            ("the number on a crate that needs a person (.crate.c-wait)", t["crate-ink"], mix(t["wait"], .70, t["card"])), ("a name plate", t["plate-ink"], t["plate"]),
            ("a link in a window", t["accent"], t["card"]), ("the project's name", t["accent"], t["floor"]), ("words on a window's main button (.act .go)", t["card"], t["accent"]),
            ("a waiting bay's label (.bay-text)", mix(t["wait-ink"], .70, t["ink"]), t["floor"]),
            ("a sent-back bay's label, and the rework loop's words (.bay-text.stop)", mix(t["stop-ink"], .75, t["ink"]), t["floor"]),
            ("“undone: needs a person”, in “completed” (.bay-text.stop on .livebox)", mix(t["stop-ink"], .75, t["ink"]), mix(t["go"], .16, t["card"])),
            ("a passing bay's label (.bay-text.go)", mix(t["go-ink"], .70, t["ink"]), t["floor"]), ("a notice", t["ink"], mix(t["wait"], .22, t["card"])),
            ("a notice that something went wrong", t["ink"], mix(t["stop"], .22, t["card"])), ("“Not done” after deciding (.said.stop)", t["stop-ink"], t["card"]),
            ("the chosen row of the history", t["ink"], mix(t["accent"], .16, t["card"])), ("the time on the chosen row", t["soft"], mix(t["accent"], .16, t["card"])),
            ("a count over a crate (.more text)", t["ink"], t["card"]), ("a request not started (.crate.raw text)", t["soft"], t["card"]),
            ("the unattended mode band's words (.unattended)", t["ink"], mix(t["stop"], .16, t["card"])),
            ("the unattended mode band's label (.unattended strong)", mix(t["stop-ink"], .70, t["ink"]), mix(t["stop"], .16, t["card"]))]


FAMILY = {"go": (90, 170), "wait": (25, 60), "stop": (335, 380)}       # hue in degrees: green, amber, red (380 is 20 round the wheel)

# Colour-blind sight, simulated (Machado, Oliveira and Fernandes, 2009, full severity), applied to linear sRGB. The
# states must stay as far apart, as seen with each, as they are now: classic as it was in 0.84.0 (and is), and
# control-room as it is (its go and stop are already close for deuteranopia; this keeps them from getting closer).
SIGHT = {"protanopia": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
         "deuteranopia": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881))}
APART = {("classic", "protanopia"): {("go", "wait"): 85.2, ("go", "stop"): 74.6, ("wait", "stop"): 104.4},
         ("classic", "deuteranopia"): {("go", "wait"): 89.7, ("go", "stop"): 48.5, ("wait", "stop"): 72.6},
         ("control-room", "protanopia"): {("go", "wait"): 136.3, ("go", "stop"): 64.2, ("wait", "stop"): 152.0},
         ("control-room", "deuteranopia"): {("go", "wait"): 107.4, ("go", "stop"): 4.5, ("wait", "stop"): 105.6},
         # Transit (0.92.0), the least of its light and dark sets as it came: its amber and its red, kept well apart.
         ("transit", "protanopia"): {("go", "wait"): 137.0, ("go", "stop"): 91.3, ("wait", "stop"): 143.8},
         ("transit", "deuteranopia"): {("go", "wait"): 151.5, ("go", "stop"): 54.5, ("wait", "stop"): 117.1}}


def seen_with(colour, sight):
    """The colour as `sight` sees it, in sRGB 0..255."""
    lin = [x / 255 for x in rgb(colour)]
    lin = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in lin]
    out = [sum(m * x for m, x in zip(row, lin)) for row in SIGHT[sight]]
    out = [min(1.0, max(0.0, x)) for x in out]
    return [255 * (12.92 * x if x <= 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055) for x in out]


def every_set(data=None):
    for theme in (data or themes.load())["themes"]:
        for variant in themes.VARIANTS:
            if variant in theme:
                yield theme["name"], variant, theme[variant]


class Classic(unittest.TestCase):
    def region(self):
        start = PAGE.index(themes.BEGIN)
        return PAGE[start:PAGE.index(themes.END)]

    def test_the_default_page_has_the_colours_and_fonts_it_had_before_themes_but_for_three_mended_words(self):
        css = self.region()
        light = declared(css[css.index(":root {"):css.index("}", css.index(":root {"))])
        dark_at = css.index(":root {", css.index("@media (prefers-color-scheme: dark)"))
        dark = declared(css[dark_at:css.index("}", dark_at)])
        self.assertEqual(light, {**BEFORE_LIGHT, **BECAME_LIGHT, **MENDED_LIGHT})
        self.assertEqual(dark, {**BEFORE_DARK, **BECAME_DARK, **MENDED_DARK})

    def test_the_rules_that_used_a_colour_of_their_own_now_use_its_token_and_follow_the_device_no_other_way(self):
        rest = PAGE.replace(self.region(), "")
        self.assertNotIn("prefers-color-scheme", rest)                  # only the themes follow the device
        self.assertNotIn(":root", rest)                                 # and only they set the tokens
        self.assertEqual(re.findall(r"#[0-9a-fA-F]{3,8}\b", rest), [])   # no colour written anywhere else
        self.assertEqual(sorted(set(re.findall(r"rgb\([^)]*\)", rest))), ["rgb(0 0 0 / .3)", "rgb(0 0 0 / .38)"])   # the shade behind windows and their shadow: the same in every theme
        self.assertIn(".mark path { stroke: var(--mark-ink);", rest)
        self.assertIn(".crate.c-go text, .crate.c-stop text { fill: var(--crate-state-ink); }", rest)

    def test_a_floor_that_sets_no_theme_serves_the_page_byte_for_byte(self):
        page = pathlib.Path(app.PAGE).read_bytes()
        self.assertIs(themes.page_for(page, "transit"), page)                   # transit, the default since 0.103.1
        self.assertIn(b'<html lang="en" data-theme="transit" data-floor-theme="transit">', page)
        self.assertEqual(themes.page_for(page, "classic"), page.replace(b'data-theme="transit" data-floor-theme="transit"', b'data-theme="classic" data-floor-theme="classic"'))

    def test_the_page_is_written_from_themes_json(self):
        self.assertEqual(themes.written(PAGE), PAGE, "run `.venv/bin/python -m factory.themes`")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(themes.main(["--check"]), 0)


class Readable(unittest.TestCase):
    def test_every_theme_has_words_that_can_be_read_on_the_ground_they_sit_on(self):
        short = {}
        for name, variant, colours in every_set():
            for where, words, ground in pairs(colours):
                ratio = contrast(words, ground)
                if ratio < 4.5:
                    short[(name, variant, where)] = round(ratio, 2)
        self.assertEqual(short, {})                                     # classic too, since 0.84.1: no exceptions

    def test_the_states_keep_their_meaning_and_never_run_together(self):
        for name, variant, colours in every_set():
            for state, (low, high) in FAMILY.items():
                r, g, b = (x / 255 for x in rgb(colours[state]))
                hue, _, saturation = colorsys.rgb_to_hls(r, g, b)
                degrees = hue * 360 + (360 if hue * 360 < low - 1 else 0)
                self.assertTrue(low <= degrees <= high and saturation > 0.35, f"{name} {variant}: {state} is {colours[state]}, not in its family")
                r, g, b = (x / 255 for x in rgb(colours[state + "-ink"]))      # and the words written in it
                hue, _, saturation = colorsys.rgb_to_hls(r, g, b)
                degrees = hue * 360 + (360 if hue * 360 < low - 1 else 0)
                self.assertTrue(low <= degrees <= high and saturation > 0.35, f"{name} {variant}: {state}-ink is {colours[state + '-ink']}, not in its family")
            r, g, b = (x / 255 for x in rgb(colours["idle"]))
            self.assertLess(colorsys.rgb_to_hls(r, g, b)[2], 0.25, f"{name} {variant}: idle has no colour of a state")
            for a, b in (("go", "wait"), ("go", "stop"), ("wait", "stop"), ("go", "idle"), ("wait", "idle"), ("stop", "idle")):
                apart = sum((x - y) ** 2 for x, y in zip(rgb(colours[a]), rgb(colours[b]))) ** 0.5
                self.assertGreater(apart, 80, f"{name} {variant}: {a} and {b} are too alike")
            # A plain crate is no state: it is never the colour of one.
            for state in ("go", "wait", "stop"):
                self.assertGreater(sum((x - y) ** 2 for x, y in zip(rgb(colours["crate"]), rgb(mix(colours[state], .7, colours["card"])))) ** 0.5, 60, f"{name} {variant}: a plain crate looks like {state}")

    def test_the_states_stay_as_far_apart_for_colour_blind_sight_as_they_are(self):
        for name, variant, colours in every_set():
            for sight in SIGHT:
                for (a, b), least in APART[(name, sight)].items():
                    apart = sum((x - y) ** 2 for x, y in zip(seen_with(colours[a], sight), seen_with(colours[b], sight))) ** 0.5
                    self.assertGreaterEqual(round(apart, 1), least, f"{name} {variant}, {sight}: {a} and {b} have come closer")

    def test_words_in_a_states_colour_are_written_in_its_ink_and_the_state_is_left_alone(self):
        rules = PAGE.replace(Classic.region(Classic()), "")
        for rule in (".bay-text { fill: color-mix(in srgb, var(--wait-ink) 70%, var(--ink));", ".bay-text.stop { fill: color-mix(in srgb, var(--stop-ink) 75%, var(--ink)); }",
                     ".bay-text.go { fill: color-mix(in srgb, var(--go-ink) 70%, var(--ink)); }", ":is(#wins, #panel) .win .act .said.stop { color: var(--stop-ink); }",
                     "text-transform: uppercase; color: color-mix(in srgb, var(--stop-ink) 70%, var(--ink)); }"):
            self.assertIn(rule, rules)
        # No words anywhere are set in a state's own colour: a fill on text, or a `color`, never names go, wait or stop.
        self.assertEqual(re.findall(r"(?<![-\w])color:[^;]*var\(--(?:go|wait|stop)\)", rules), [])
        words = [selector.strip() for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", rules)
                 if re.search(r"\btext\b|-text\b|said|strong", selector) and re.search(r"(?:fill|color):[^;]*var\(--(?:go|wait|stop)\)", body)]
        self.assertEqual(words, [])
        # And classic's states are the ones it always had.
        for _, variant, colours in every_set():
            if _ == "classic":
                self.assertEqual({k: colours[k] for k in ("go", "wait", "stop")}, {"go": "#2e9e63", "wait": "#e0a12b", "stop": "#d2493b"}, variant)

    def test_the_page_says_a_state_in_more_than_colour_in_every_theme(self):
        # The tick, the cross and the hold are drawn shapes, and every crate state is named in the key: the same rules
        # in every theme, since no theme carries anything but colours and fonts.
        for needed in ('</i>sent back, or failing</span>', "</i>passed</span>", "a station's lamp and its verdict: ✓ passed · ✗ sent back · ‖ held"):
            self.assertIn(needed, PAGE)


class Checked(unittest.TestCase):
    def data(self):
        return json.loads(themes.DATA.read_text(encoding="utf-8"))

    def refused(self, change, words):
        data = self.data()
        change(data)
        with self.assertRaises(themes.ThemeError) as said:
            themes.checked(data)
        self.assertIn(words, str(said.exception))

    def test_the_shipped_themes_are_classic_first_and_control_room(self):
        self.assertEqual(themes.names()[:2], ["classic", "control-room"])
        room = themes.load()["themes"][1]
        self.assertEqual(set(room) & {"light", "dark"}, {"dark"})       # dark on every device, as the sites are
        self.assertEqual({room["dark"][t] for t in ("floor", "card", "ink", "wait", "go", "stop")}, {"#0a0c0f", "#0e1216", "#e8ecf1", "#ffb224", "#3dd68c", "#ff8a90"})

    def test_a_theme_is_named_colours_and_font_names_and_nothing_else(self):
        cr = lambda d: d["themes"][1]      # noqa: E731
        for change, words in ((lambda d: cr(d)["dark"].update(ink="red"), "#rrggbb"), (lambda d: cr(d)["dark"].update(ink="#e8ecf1; background: url(x)"), "#rrggbb"),
                              (lambda d: cr(d)["dark"].update(ink="#E8ECF1"), "lower case"), (lambda d: cr(d)["dark"].pop("ink"), "missing ink"),
                              (lambda d: cr(d)["dark"].pop("wait-ink"), "missing wait-ink"), (lambda d: d["tokens"].pop("stop-ink"), "an ink for the words of each"),
                              (lambda d: cr(d)["dark"].update(shadow="#000000"), "not a token: shadow"), (lambda d: cr(d).update(css=":root{}"), "has css"),
                              (lambda d: cr(d)["fonts"]["sans"].insert(0, "x; } body { display: none"), "letters, digits, spaces and dashes"),
                              (lambda d: cr(d)["fonts"]["sans"].insert(0, 'Evil"Font'), "letters, digits, spaces and dashes"),
                              (lambda d: cr(d)["fonts"].update(sans=["Helvetica"]), "generic family"), (lambda d: cr(d).update(name="Control"), "lower-case"),
                              (lambda d: cr(d).update(name="classic"), "Two themes"), (lambda d: cr(d).update(label="<b>x</b>"), "plain words"),
                              (lambda d: cr(d)["dark"].pop("scheme"), "light or dark (`scheme`)"), (lambda d: cr(d)["dark"].update(scheme="dim"), "light or dark"),
                              (lambda d: cr(d).update(since="soon"), "version"), (lambda d: d["themes"].reverse(), "The first theme is classic"),
                              (lambda d: (d["themes"][0].pop("dark"), d["themes"][0]["light"].update(scheme="light")), "The first theme is classic")):
            with self.subTest(words=words):
                self.refused(change, words)

    def test_a_theme_that_is_not_shipped_is_never_served(self):
        page = pathlib.Path(app.PAGE).read_bytes()
        served = themes.page_for(page, "control-room")
        self.assertEqual(served, page.replace(b'data-theme="transit" data-floor-theme="transit"', b'data-theme="control-room" data-floor-theme="control-room"'))
        for name in ("nosuch", 'classic" onload="x', "", "Control-Room"):
            with self.assertRaises(themes.ThemeError):
                themes.page_for(page, name)


class Chosen(unittest.TestCase):
    def theme_code(self):
        return PAGE[PAGE.index("/* ── the theme"):PAGE.index("})();", PAGE.index("/* ── the theme"))]

    def test_a_persons_own_theme_is_kept_in_their_browser_only_and_only_a_shipped_name_is_put_on(self):
        head = PAGE[PAGE.index(themes.BEGIN):PAGE.index(themes.END)]
        self.assertLess(PAGE.index(themes.END), PAGE.index("<body>"))   # before anything is drawn
        self.assertIn('if (THEMES.some(t => t.name === mine)) document.documentElement.setAttribute("data-theme", mine)', head)
        code = self.theme_code()
        for never in ("fetch(", "api(", "send(", "innerHTML", "style.", "cssText", "setProperty", "location", "cookie"):
            self.assertNotIn(never, head + code, never)                 # nothing sent, and no colour or style taken from anywhere but the page's own themes
        self.assertIn("localStorage.setItem(THEME_KEY, chosen)", code)
        self.assertIn("localStorage.removeItem(THEME_KEY)", code)
        self.assertIn('root.setAttribute("data-theme", chosen || floorTheme)', code)
        self.assertIn('new Option("Default (" + ', code)

    def test_the_choice_is_a_labelled_control_that_shows_where_the_keyboard_is(self):
        self.assertIn('<label for="theme">Theme</label> <select id="theme"', PAGE)
        self.assertIn("select:focus-visible, input:focus-visible { outline: 2px solid var(--accent);", PAGE)


class Started(unittest.TestCase):
    def build(self, *argv, **env):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "t-123", **env}, clear=True), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            made = app.build(["--repo", "example/shop", *argv])
        return made, err.getvalue()

    def served(self, made):
        pages = []
        with mock.patch.object(app, "handler", lambda projects, page, *a, **k: pages.append(page)), mock.patch.object(app, "Projects", lambda *a, **k: None):      # nothing read, nothing kept
            made.handler()
        return pages[0]

    def test_an_unknown_theme_is_refused_at_start_in_words(self):
        for argv, env in ((("--theme", "nosuch"), {}), ((), {"FACTORY_THEME": "nosuch"}), (("--theme", "../../etc"), {})):
            made, said = self.build(*argv, **env)
            self.assertEqual(made, 2)
            self.assertIn("There is no theme called", said)
            self.assertIn("The themes are: classic, control-room, transit. Nothing was started.", said)

    def test_the_floors_theme_comes_from_the_flag_or_the_setting_and_transit_otherwise(self):
        page = pathlib.Path(app.PAGE).read_bytes()
        self.assertEqual(self.served(self.build()[0]), page)
        for argv, env in ((("--theme", "control-room"), {}), ((), {"FACTORY_THEME": "control-room"})):
            self.assertIn(b'data-theme="control-room" data-floor-theme="control-room"', self.served(self.build(*argv, **env)[0]))
        self.assertEqual(self.served(self.build("--theme", "transit", FACTORY_THEME="control-room")[0]), page)      # the flag over the setting
        self.assertIn(b'data-theme="classic" data-floor-theme="classic"', self.served(self.build("--theme", "classic")[0]))      # classic is still there, by name


if __name__ == "__main__":
    unittest.main()
