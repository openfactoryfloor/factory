"""The Transit drawing (docs/THEMES.md, docs/APP.md "The Transit floor"): a second drawing of the same floor, chosen by a
theme that names it. What is checked here:

- by reading the page: how a drawing is chosen, that it reads the floor through the same functions as the factory
  drawing, that it carries no code from anywhere else, that its colours are its theme's tokens, that it stops moving for
  reduced motion, and that its fonts are the app's own;
- by running the page's own functions under Node (when there is a `node` to run them: GitHub's runners have one): the
  map's layout from the factory's shape, at many widths, with many stations and many lines, with no label on a line or on
  another label; long queues; and every number the map shows, now and at each step of a history, against where the
  factory drawing's own layouts (liveLayout, pastLayout) put each change.
"""
import hashlib
import http.client
import http.server
import json
import pathlib
import re
import shutil
import subprocess
import threading
import unittest

from factory import app, config, describe, themes

PAGE = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
NODE = shutil.which("node")


def part(start, end):
    return PAGE[PAGE.index(start):PAGE.index(end, PAGE.index(start) + len(start))]


def function(name):
    """One top-level function of the page's script, whole: from `function name(` to its closing brace at the margin."""
    found = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", PAGE, re.M)
    first = PAGE[found.start():PAGE.index("\n", found.start())]
    if first.endswith("}") and first.count("{") == first.count("}"):          # a function of one line
        return first + "\n"
    return PAGE[found.start():PAGE.index("\n}\n", found.start()) + 2]


def constant(name):
    """One top-level `const name = ...;` of the page's script, to its end."""
    at = PAGE.index("\nconst " + name + " = ") + 1
    depth, i = 0, at
    while True:
        c = PAGE[i]
        depth += c in "([{"
        depth -= c in ")]}"
        if c == ";" and depth == 0:
            return PAGE[at:i + 1]
        i += 1


SHAPE_TEXT = """
spec: factory/0.1
factory: example
building: example/shop
branch: main
intake:
  - station: testing
    uses: checks
    require: [tests]
  - station: qa
    uses: independent-review
    standard: docs/REVIEW_STANDARD.md
hoppers:
  - id: ideas
    label: idea
  - id: bugs
    label: bug
    pick_up: agent
bin:
  label: factory-bin
builder:
  go: factory-go
"""


def shape_with(lines, intake=True):
    text = SHAPE_TEXT if intake else SHAPE_TEXT.replace("intake:\n  - station: testing\n    uses: checks\n    require: [tests]\n  - station: qa\n    uses: independent-review\n    standard: docs/REVIEW_STANDARD.md\n", "")
    if lines:
        text += "lines:\n"
        for i, stations in enumerate(lines):
            text += f"  - id: line-{i}\n    feeds: [part{i}/**]\n    workflow: deploy.yml\n    stations:\n"
            for s in stations:
                text += "      - gate:\n          unattended: false\n          hold_when:\n            - risk: high\n" if s == "gate" else f"      - {s}\n"
    return describe.describe(config.parse(text), "example/shop")


T = lambda hm: f"2026-12-05T{hm}:00Z"      # noqa: E731


def change(n, **k):
    return {"number": n, "title": f"Change {n}", "url": f"https://github.com/example/shop/pull/{n}", "draft": False, "author": "alice", "sent_back": 0, "item": None, **k}


def a_floor():
    """A floor with something everywhere a change can stand: the state, and an hour of history."""
    shape = shape_with([["staging", "gate", "shipping"], ["build", "canary", "gate", "publish"]])
    state = {"repository": "example/shop", "as_of": T("10:00"), "days": 7,
             "open": [change(130, stands="quiet", tests=None, since=T("09:50")), change(131, stands="quiet", tests=None, since=T("09:51")),
                      change(133, stands="waiting", tests="passed", since=T("09:40")), change(141, stands="person", tests="passed", since=T("09:44")),
                      change(142, stands="ready", tests="passed", clashes=False, since=T("09:45")), change(143, stands="sent_back", tests="passed", since=T("09:46")),
                      change(150, stands="quiet", tests=None, draft=True, since=T("09:58")), change(109, stands="quiet", tests="failed", since=T("09:00"))],
             "accepted": [change(59)], "closed": [],
             "lines": [{"line": "line-0", "stopped_by": [], "now": {"what": "held", "ago": "48 min", "carries": [59]}, "last_released": {"ago": "3 hours", "carries": [40], "by_hand": False},
                        "batch": {"waiting": 3, "at_most": 8, "oldest_hours": 2, "no_longer_than": 4, "why": "waiting", "words": "waiting for its batch",
                                  "changes": [{"number": 60 + i, "waited_hours": 2 - i / 10} for i in range(3)]}},
                       {"line": "line-1", "stopped_by": [{"number": 7}], "now": {"what": "undone", "ago": "1 hour", "carries": [70, 71]}, "last_released": None}],
             "hoppers": {"hoppers": [{"id": "ideas", "waiting": [{"number": 201, "start": False, "building": None}, {"number": 202, "start": True, "building": None}]},
                                     {"id": "bugs", "waiting": [{"number": 203, "building": 150}]}],
                         "bin": {"items": [{"number": 109, "change": True, "kind": "stuck"}, {"number": 204, "change": False, "kind": "by_hand"}]}}}
    steps = []
    for i, n in enumerate((120, 121, 122)):
        steps += [{"when": T(f"09:0{1 + i}"), "change": n, "step": "opened"}, {"when": T(f"09:{10 + i}"), "change": n, "step": "tests_passed"},
                  {"when": T(f"09:{20 + i}"), "change": n, "step": "review_passed"}, {"when": T(f"09:{45 + i}"), "change": n, "step": "merged"}]
    steps += [{"when": T("09:05"), "change": 140, "step": "opened"}, {"when": T("09:11"), "change": 140, "step": "tests_passed"}, {"when": T("09:30"), "change": 140, "step": "sent_back"},
              {"when": T("09:41"), "change": 140, "step": "new_version"}, {"when": T("09:09"), "change": 109, "step": "opened"}, {"when": T("09:15"), "change": 109, "step": "tests_failed"},
              {"when": T("09:37"), "change": 109, "step": "binned"}, {"when": T("08:50"), "change": 59, "step": "merged"},
              {"when": T("09:12"), "line": "line-0", "step": "held", "carries": [59]}, {"when": T("09:55"), "line": "line-0", "step": "released", "carries": [120, 59]},
              {"when": T("09:56"), "line": "line-1", "step": "stopped", "carries": [121], "station": "canary"}, {"when": T("09:57"), "line": "line-1", "step": "undone", "carries": [122]},
              {"when": T("08:30"), "request": 201, "step": "arrived", "hopper": "ideas"}, {"when": T("09:31"), "request": 205, "step": "arrived", "hopper": "ideas"},
              {"when": T("09:39"), "request": 205, "step": "binned"}]
    steps.sort(key=lambda s: s["when"])
    history = {"from": steps[0]["when"], "to": T("10:00"), "days": 7, "steps": steps, "changes": {str(n): {"title": f"Change {n}"} for n in range(40, 160)}, "requests": {}, "kept": True}
    return shape, state, history


HARNESS = """
"use strict";
let shape = null, state = null, past = null, at = null, gates = {}, G = {stations: {}};
const openGate = () => {}, openMerged = () => {}, openRequest = () => {}, openStuck = () => {}, openAny = () => {}, openChange = () => {}, openBatch = () => {}, drawer = () => {};
"""
PURE = ("trPath", "transitPlan", "trPlace", "transitCounts", "trSpot", "trAnchorAt", "trRoute", "liveLayout", "pastLayout", "carriers", "neededNone", "rawCrates", "batchOf", "nowTallies")
CONSTANTS = ("plural", "short", "TRANSIT", "TR_COLOURS", "trWide", "trSpan", "trStations", "trRoom")


def run_node(driver: str, given: dict):
    script = HARNESS + "\n".join(constant(c) for c in CONSTANTS) + "\n" + "\n".join(function(f) for f in PURE) + "\n" \
        + "const given = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n" + driver
    done = subprocess.run([NODE, "-e", script], input=json.dumps(given), capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise AssertionError(done.stderr[-3000:])
    return json.loads(done.stdout)


class Chosen(unittest.TestCase):
    """A drawing is chosen by the theme: one choice, for the floor and for a person, as themes always were."""

    def test_transit_is_a_theme_that_names_a_drawing_the_page_carries_and_the_others_name_none(self):
        data = themes.load()
        self.assertEqual({t["name"]: themes.drawing_of(t) for t in data["themes"]}, {"classic": "factory", "control-room": "factory", "transit": "transit"})
        transit = data["themes"][2]
        self.assertEqual((transit["since"], set(transit) & {"light", "dark"}), ("0.92.0", {"light", "dark"}))      # light and dark, following the device
        self.assertEqual(set(data["drawings"]), {"factory", "transit"})
        self.assertNotIn("tokens", data["drawings"]["factory"])                 # the factory is drawn in the page's own tokens

    def test_a_theme_that_names_a_drawing_the_page_does_not_carry_or_leaves_out_its_tokens_is_refused(self):
        def refused(change, words):
            data = json.loads(themes.DATA.read_text(encoding="utf-8"))
            change(data)
            with self.assertRaises(themes.ThemeError) as said:
                themes.checked(data)
            self.assertIn(words, str(said.exception))
        refused(lambda d: d["themes"][2].update(drawing="https://example.com/skin.js"), "which the page does not carry")
        refused(lambda d: d["themes"][1].update(drawing="nosuch"), "which the page does not carry")
        refused(lambda d: d["themes"][2]["light"].pop("tr-line-1"), "missing tr-line-1")
        refused(lambda d: d["themes"][1]["dark"].update({"tr-line-1": "#000000"}), "not a token: tr-line-1")      # a factory theme has no Transit tokens
        refused(lambda d: d["themes"][0].update(drawing="transit"), "give every token and nothing else: missing tr-")
        refused(lambda d: d["drawings"]["transit"]["tokens"].update(ink="words"), "already has: ink")
        refused(lambda d: d["drawings"]["transit"].update(code="alert(1)"), "says what it is")
        refused(lambda d: d.pop("drawings"), "names the drawings")

    def test_the_drawing_is_put_on_by_the_theme_and_only_by_a_name_the_page_carries(self):
        head = PAGE[PAGE.index(themes.BEGIN):PAGE.index(themes.END)]
        self.assertIn('const on = THEMES.find(t => t.name === document.documentElement.getAttribute("data-theme"));', head)
        self.assertIn('document.documentElement.setAttribute("data-drawing", on ? on.drawing : THEMES[0].drawing);', head)
        self.assertIn('{"name": "transit", "label": "Transit", "drawing": "transit"}', head)
        chosen = PAGE[PAGE.index("/* ── the theme"):PAGE.index("})();", PAGE.index("/* ── the theme"))]
        self.assertIn('root.setAttribute("data-drawing", now ? now.drawing : THEMES[0].drawing);', chosen)
        self.assertIn("if (root.getAttribute(\"data-drawing\") !== was) drawingChanged();", chosen)
        # The floor's own theme can be Transit (`--theme transit`), and a person can choose it: the same one place in the page.
        page = pathlib.Path(app.PAGE).read_bytes()
        self.assertEqual(themes.page_for(page, "transit"), page.replace(b'data-theme="classic" data-floor-theme="classic"', b'data-theme="transit" data-floor-theme="transit"'))
        self.assertEqual(themes.page_for(page, "classic"), page)                  # and nothing changed for a floor that chose nothing: no default moved

    def test_every_drawing_is_the_pages_own_and_the_factory_is_untouched_by_the_other(self):
        # build, snap, play and taking up a newer reading go to the Transit drawing first thing when it is on, and to
        # the factory drawing, exactly as before, when it is not.
        self.assertTrue(part("function build() {", "function lineNow(").startswith('function build() {\n  if (drawingIs("transit")) return transitBuild();'))
        self.assertTrue(part("function snap(moving) {", "function tallies(").startswith('function snap(moving) {\n  if (drawingIs("transit")) return transitSnap(moving);'))
        self.assertTrue(part("async function play() {", "function pause(").startswith('async function play() {\n  if (drawingIs("transit")) return transitPlay();'))
        self.assertIn('  if (drawingIs("transit")) { running++; state = fresh; past = again; build();', part("function takeUp(", "function stamp("))
        transit = part("/* ── the Transit drawing ──", "// Which floor.")
        for never in ("fetch(", "api(", "send(", "localStorage", "sessionStorage", "innerHTML", "eval(", "new Function", "import(", "setInterval", "location", "cookie"):
            self.assertNotIn(never, transit, never)                             # it asks nothing, keeps nothing, runs nothing it did not bring
        self.assertNotRegex(transit, r"#[0-9a-fA-F]{3,8}\b")                     # no colour of its own: its theme's tokens only


class Reads(unittest.TestCase):
    """Both drawings read the same floor through the same functions: they cannot disagree about a fact or a count."""

    def test_the_transit_map_reads_where_each_change_stands_from_the_factory_drawings_own_layouts(self):
        facts = function("transitFacts")
        self.assertIn("laid = then ? pastLayout(at) : null", facts)
        self.assertIn("laid ? laid.crates : liveLayout()", facts)
        self.assertIn("pastLayout(past.steps.length - 1)", facts)                # what each way out has taken: the factory's own sums
        self.assertIn("laid ? laid.waited : nowTallies()", facts)
        counts = function("transitCounts")
        for never in ("state", "past.", "shape.open", "liveLayout", "pastLayout"):
            self.assertNotIn(never, counts, never)                              # it counts only what it is given
        self.assertIn("for (const c of facts.crates) {", counts)

    def test_the_numbers_on_the_hoppers_and_the_bin_now_are_the_ones_the_factory_writes(self):
        build = part("function build() {", "function lineNow(")
        tallies = function("nowTallies")
        # The factory's: a hopper's waiting list's length, the open pull requests, the bin's items.
        self.assertIn("waiting = now ? now.waiting : null;", build)
        self.assertIn('waiting ? waiting.length : null, () => drawer("Hopper: "', build)
        self.assertIn("opened = state ? (state.open || []).length : null;", build)
        self.assertIn('bin ? bin.items.length : null, () => drawer("The bin"', build)
        self.assertIn("now ? now.waiting.length : null", tallies)
        self.assertIn("state ? (state.open || []).length : null", tallies)
        self.assertIn("bin ? bin.items.length : null", tallies)

    def test_the_stations_the_history_lays_out_by_are_named_the_same_way_in_both(self):
        build = part("function build() {", "function lineNow(")
        theirs = re.search(r"G\.stations\[line\.id\] = (stations\.map\(\(st, k\) => .*?\}\)\));", build).group(1)
        self.assertEqual(theirs.replace("stations.map", "line.stations.map"), re.search(r"const trStations = line => (.*);", PAGE).group(1))
        self.assertIn("for (const line of shape.lines) G.stations[line.id] = trStations(line);", function("transitBuild"))

    def test_what_is_not_the_drawing_is_the_pages_own_in_every_drawing(self):
        transit = part("/* ── the Transit drawing ──", "// Which floor.")
        # The windows a change, a gate, a batch or the bin open, and what may be decided in them, are the factory's own.
        for shared in ("dot.c.open()", "openGate(line, def)", "openBatch(line.id, b)", "openStuck(i)", "openRequest(w, h.id)", "openChange(c)"):
            self.assertIn(shared, transit, shared)
        self.assertNotIn("send(", transit)                                       # it decides nothing of its own
        # Playback is the page's own history, slider and buttons: the same `at`, `jump`, `words`.
        self.assertIn("b.addEventListener(\"click\", () => jump(i));", function("trMarks"))
        self.assertIn("words(); transitWords();", function("transitSnap"))
        self.assertIn('<span id="scrubbox"><input id="scrub" type="range"', PAGE)
        self.assertIn('for (const id of ["stage", "key", "history", "logbox", "transit-below"])', PAGE)      # hidden with the floor


class Looks(unittest.TestCase):
    def test_colours_are_tokens_of_the_theme_and_every_one_used_is_one_it_gives(self):
        data = themes.load()
        own = set(data["drawings"]["transit"]["tokens"])
        used = set(re.findall(r"var\(--(tr-[a-z0-9-]+)\)", PAGE)) | {"tr-line-" + str(i) for i in range(1, 7)}
        self.assertEqual(used - own, set())
        self.assertEqual(own - used, set())                                     # and none is given that nothing uses
        self.assertIn('const TR_COLOURS = 6;', PAGE)
        self.assertIn('colour: "tr-line-" + (i % TR_COLOURS + 1)', function("transitPlan"))      # in order, and round again

    def test_amber_is_only_for_a_person_and_red_only_for_the_rework_loop(self):
        rules = part("  /* The Transit drawing (a theme", "</style>")
        rules = re.sub(r"/\*.*?\*/", "", rules)
        ambers = [sel.strip() for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", rules) if re.search(r"var\(--(?:wait|tr-board-person|wait-ink)\)", body)]
        self.assertEqual(sorted(ambers), sorted([".tr-label .tr-hold", ".tr-gate.tr-held",
                                                ".tr-dot.tr-person circle", ".tr-rows li.tr-on", ".tr-badge", ".tr-tick.tr-hold", ".tr-mark.tr-hold", ".tr-dot-k.tr-person"]))
        reds = [sel.strip() for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", rules) if re.search(r"var\(--(?:stop|stop-ink|tr-rework-dot)\)", body)]
        self.assertEqual(sorted(reds), sorted([".tr-loop", ".tr-loop-label", ".tr-dot.tr-back circle", ".tr-tick.tr-rework", ".tr-mark.tr-rework", ".tr-dot-k.tr-back", ".tr-loop-k"]))

    def test_its_line_colours_can_be_told_apart_by_red_green_colour_blind_sight_where_lines_sit_side_by_side(self):
        # Lines carry their names on their tags and their stations' labels; colour is never the only way to tell them.
        # Even so, lines drawn next to each other (the main line and the first two; each and the one two further on,
        # on the same side) stay apart for protanopia and deuteranopia, light and dark.
        from test_themes import seen_with
        for variant in ("light", "dark"):
            colours = themes.load()["themes"][2][variant]
            seq = [colours["tr-line-main"]] + [colours[f"tr-line-{i}"] for i in range(1, 7)]
            pairs = [(0, 1), (0, 2)] + [(k, k + 2) for k in range(1, 5)]
            for sight in ("protanopia", "deuteranopia"):
                for a, b in pairs:
                    apart = sum((x - y) ** 2 for x, y in zip(seen_with(seq[a], sight), seen_with(seq[b], sight))) ** 0.5
                    self.assertGreater(apart, 55, (variant, sight, a, b))

    def test_words_on_the_board_on_the_lines_and_on_the_map_can_be_read(self):
        from test_themes import contrast
        for variant in ("light", "dark"):
            c = themes.load()["themes"][2][variant]
            for words, ground in (("ink", "floor"), ("soft", "floor"), ("soft", "tr-panel"), ("ink", "tr-panel"), ("wait-ink", "floor"), ("stop-ink", "floor"), ("tr-board", "wait"), ("tr-board", "tr-board-soft"),
                                  ("plate-ink", "plate"), ("tr-bin-ink", "tr-bin"), ("tr-board-ink", "tr-board"), ("tr-board-soft", "tr-board"), ("tr-board-person", "tr-board"),
                                  *[("tr-line-ink", f"tr-line-{i}") for i in range(1, 7)], ("ink", "card"), ("soft", "card")):
                self.assertGreaterEqual(contrast(c[words], c[ground]), 4.5, (variant, words, ground))

    def test_motion_stops_for_reduced_motion(self):
        rules = part("  /* The Transit drawing (a theme", "</style>")
        self.assertIn("@media (prefers-reduced-motion: no-preference) { .tr-flow, .tr-loop { animation: tr-flow .8s linear infinite; }", rules)      # the dashes run only when motion is welcome
        self.assertEqual(rules.count("animation:"), 1)
        self.assertIn("@media (prefers-reduced-motion: reduce) { .tr-dot, .tr-gate { transition: none; } }", rules)
        self.assertIn("if (reduced || total < 1) { put(last[0], last[2]);", function("trGlide"))      # a change is set down, not glided
        self.assertIn("if (run !== running) return Promise.resolve();", function("trGlide"))

    def test_people_can_reach_and_hear_every_place_and_every_change(self):
        build = function("transitBuild")
        self.assertIn('const b = el(open ? "button" : "div", "tr-label " + cls); if (open) { b.type = "button";', build)      # a real button for every place that opens a window
        dot = function("trDot")
        self.assertIn('S("g", {class: "tr-dot", tabindex: "0", role: "button"})', dot)
        self.assertIn('g.addEventListener("focus", show)', dot)                 # its name shows on focus as on hover
        self.assertIn('if (e.key === "Enter" || e.key === " ")', dot)
        labels = function("trLabels")
        for named in ('"Hopper " + h.name + ": "', '"The bin: "', '"Rework loop: "', '"Station " + st.id + " on line " + line.id', '"The gate on line " + line.id', '"Line " + line.id + ", live: "', '"Merge: "'):
            self.assertIn(named, labels, named)                                 # every station, gate, hopper and the bin says its name and its counts
        self.assertIn('dot.g.setAttribute("aria-label", trName(c) + ": " + trWhere(c) + ". Open it.");', function("transitShow"))
        self.assertIn(".tr-label:focus-visible { outline: 2px solid var(--accent);", PAGE)
        marks = function("trMarks")
        self.assertIn('const b = el("button", "tr-mark"', marks)                # the notable steps are buttons that go there

    def test_while_the_past_is_shown_the_header_says_so(self):
        words = function("transitWords")
        self.assertIn('showing.replaceChildren("showing ", el("span", "tr-mono", hm(past.steps[at].when)), " · not live");', words)
        self.assertIn("showing.hidden = !then; asof.hidden = !!then;", words)
        self.assertIn('live.textContent = "Now"', words)
        self.assertIn('<span id="showing" hidden></span><span id="asof"></span>', PAGE)


class Fonts(unittest.TestCase):
    """Inter and IBM Plex Mono, shipped inside the app with their licences and served by it: nothing from elsewhere."""
    PINNED = {"InterVariable.woff2": "693b77d4f32ee9b8bfc995589b5fad5e99adf2832738661f5402f9978429a8e3",
              "IBMPlexMono-Variable.woff2": "ef55d69e81baa6523a9b6e015d746e707bc7e9579f18703a169cb18c36dd567b"}

    def test_the_fonts_are_the_apps_own_and_cannot_change_silently(self):
        self.assertEqual(set(app.FONT_FILES), set(self.PINNED))
        for name, digest in self.PINNED.items():
            data = (app.FONTS / name).read_bytes()
            self.assertEqual(data[:4], b"wOF2", name)
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest, f"{name} changed")
        for licence, who in (("OFL-Inter.txt", "The Inter Project Authors"), ("OFL-IBMPlexMono.txt", "IBM Corp.")):
            text = (app.FONTS / licence).read_text(encoding="utf-8")
            self.assertIn("SIL OPEN FONT LICENSE Version 1.1".upper(), text.upper())
            self.assertIn(who, text)
        faces = re.findall(r"@font-face \{[^}]*\}", PAGE)
        self.assertEqual(sorted(re.findall(r'url\("/fonts/([^"]+)"\)', " ".join(faces))), sorted(app.FONT_FILES))
        for face in faces:
            self.assertIn("font-display: swap", face)
        transit = themes.load()["themes"][2]["fonts"]
        self.assertEqual((transit["sans"][0], transit["sans"][-1], transit["mono"][0], transit["mono"][-1]), ("Inter", "sans-serif", "IBM Plex Mono", "monospace"))      # the system's faces after them

    def test_the_app_serves_those_files_and_no_other_and_lets_the_page_load_only_its_own(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.handler(None, b"<p>the page</p>"))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            def get(path):
                conn = http.client.HTTPConnection(f"127.0.0.1:{server.server_address[1]}", timeout=5)
                conn.request("GET", path)
                r = conn.getresponse()
                out = (r.status, r.getheader("Content-Type"), r.getheader("Cache-Control"), r.getheader("Content-Security-Policy"), r.read())
                conn.close()
                return out
            for name, digest in self.PINNED.items():
                code, kind, cache, policy, body = get("/fonts/" + name)
                self.assertEqual((code, kind, cache, hashlib.sha256(body).hexdigest()), (200, "font/woff2", "public, max-age=86400", digest))
                self.assertIn("font-src 'self'", policy)
                self.assertNotIn("http", policy)
            for wrong in ("/fonts/OFL-Inter.txt", "/fonts/../app.py", "/fonts/%2e%2e/app.py", "/fonts/", "/fonts/InterVariable.woff2/x", "/fonts/interVariable.woff2", "/fonts//etc/passwd"):
                self.assertEqual(get(wrong)[0], 404, wrong)
            self.assertIn("font-src 'self'", get("/")[3])
        finally:
            server.shutdown()
            server.server_close()


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class Laid(unittest.TestCase):
    """The map laid out from the factory's shape alone, by the page's own transitPlan, run under Node."""

    DRIVER = """
    const out = [];
    for (const c of given.cases) {
      const plan = transitPlan(c.shape, c.wide);
      const lines = Object.entries(plan.paths).map(([name, p]) => { const pts = []; for (let d = 0; d <= p.length; d += 3) pts.push(p.at(d)); pts.push(p.at(p.length)); return {name, pts}; });
      out.push({W: plan.W, H: plan.H, M: plan.M, ms: plan.ms, boxes: plan.boxes, lines, rows: plan.rows.map(r => ({y: r.y, above: r.above, s: r.s, colour: r.colour, xs: r.stations.map(s => s.x), end: r.terminus.x, legX: r.legX})),
        main: plan.main.map(s => s.x), merge: plan.mergeX, wide: c.wide});
    }
    console.log(JSON.stringify(out));
    """

    def plans(self, cases):
        return run_node(self.DRIVER, {"cases": [{"shape": s, "wide": w} for s, w in cases]})

    @staticmethod
    def meet(a, b, gap=0):
        return a["x"] < b["x"] + b["w"] + gap and b["x"] < a["x"] + a["w"] + gap and a["y"] < b["y"] + b["h"] + gap and b["y"] < a["y"] + a["h"] + gap

    def check(self, plan, why):
        boxes = plan["boxes"]
        for i, a in enumerate(boxes):
            self.assertGreaterEqual(a["x"], 0, (why, a))
            self.assertLessEqual(a["x"] + a["w"], plan["W"], (why, a))
            for b in boxes[i + 1:]:
                self.assertFalse(self.meet(a, b), (why, a, b))                  # no label on another
            for line in plan["lines"]:
                for p in line["pts"]:                                           # nor on a line: the line is 10 wide
                    inside = a["x"] - 5 < p["x"] < a["x"] + a["w"] + 5 and a["y"] - 5 < p["y"] < a["y"] + a["h"] + 5
                    self.assertFalse(inside, (why, a["kind"], a.get("of"), line["name"], p))
        for r in plan["rows"]:
            xs = r["xs"] + [r["end"]]
            for x, y in zip(xs, xs[1:]):
                self.assertGreaterEqual(round(y - x, 6), 85, why)              # never closer than the least spacing: the map scrolls instead
            self.assertLessEqual(r["s"], 150, why)
        self.assertGreaterEqual(plan["W"], plan["wide"], why)

    def test_the_reference_floor_and_floors_of_every_size_lay_out_with_no_label_on_a_line_or_another_label(self):
        cases, why = [], []
        reference = [["staging", "gate", "shipping"], ["build", "canary", "staging", "gate", "publish", "evaluate"]]
        for wide in (360, 1024, 1280, 1440, 1900):
            for lines in ([], [["publish"]], reference, [["a", "gate", "b", "c", "d", "e", "f"]] * 4, [[]] * 3, [["gate"]] * 5, [["s%d" % k for k in range(12)]] * 2, [["build", "gate", "publish"]] * 12):
                cases.append((shape_with(lines), wide))
                why.append((wide, len(lines), [len(x) for x in lines]))
        cases.append((shape_with(reference, intake=False), 1440))
        why.append("no front door")
        for plan, w in zip(self.plans(cases), why):
            self.check(plan, w)

    def test_release_lines_alternate_above_and_below_working_outwards_each_in_the_next_colour(self):
        plan = self.plans([(shape_with([["a"]] * 7), 1440)])[0]
        M = plan["M"]
        self.assertEqual([(r["above"], round((r["y"] - M) / 156)) for r in plan["rows"]], [(True, -1), (False, 1), (True, -2), (False, 2), (True, -3), (False, 3), (True, -4)])
        self.assertEqual([r["colour"] for r in plan["rows"]], [f"tr-line-{i}" for i in (1, 2, 3, 4, 5, 6, 1)])
        ups = [r["legX"] for r in plan["rows"] if r["above"]]
        self.assertEqual(ups, sorted(ups, reverse=True))                         # an outer line leaves the interchange to the left of an inner one: none crosses another
        self.assertEqual(len({r["end"] for r in plan["rows"]}), 1)               # every line ends at one place

    def test_a_line_shortens_its_spacing_to_the_least_and_then_the_map_grows_and_scrolls(self):
        few, many, more = self.plans([(shape_with([["a", "b", "c"]]), 1900), (shape_with([["s%d" % k for k in range(11)]]), 1900), (shape_with([["s%d" % k for k in range(20)]]), 1900)])
        self.assertEqual(few["rows"][0]["s"], 150)
        self.assertEqual((many["W"], many["rows"][0]["s"] < 150, many["rows"][0]["s"] >= 85), (1900, True, True))
        self.assertEqual((more["W"] > 1900, more["rows"][0]["s"]), (True, 85))


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class Counted(unittest.TestCase):
    """Every number on the map, against where the factory drawing's own layouts put each change."""

    DRIVER = """
    shape = given.shape; state = given.state; past = given.history;
    for (const line of shape.lines) G.stations[line.id] = trStations(line);
    for (const line of shape.lines) { const st = line.stations.find(s => s.kind === "gate" && s.gate); if (st) gates[line.id] = {line, st}; }
    const plan = transitPlan(shape, 1440), moments = [];
    const read = index => {
      const laid = index == null ? null : pastLayout(index), sums = laid || pastLayout(past.steps.length - 1);
      const crates = laid ? laid.crates : liveLayout(), waited = laid ? laid.waited : nowTallies();
      const facts = {crates, waited, completed: sums.completed, done: sums.done, unsure: sums.unsure, lines: laid ? null : state.lines, age: () => 0, heldFor: () => null};
      const got = transitCounts(plan, facts, shape), places = {};
      for (const c of crates) places[c.where] = (places[c.where] || 0) + 1;
      const queues = {}; for (const a in got.queues) queues[a] = got.queues[a].map(q => [q.c.id, q.tone]);
      return {index, places, rings: got.rings, queues, funnels: got.funnels, bin: got.bin, completed: got.completed, done: got.done, unsure: got.unsure, loop: got.loop,
        board: got.board.map(b => [b.key, b.n, b.person, b.ids]), total: got.total, pastSums: [sums.done, sums.unsure, sums.completed], waited,
        rooms: Object.fromEntries(Object.keys(plan.anchors).map(a => [a, trRoom(a, plan)])), anchors: Object.keys(plan.anchors)};
    };
    moments.push(read(null));
    for (let i = 0; i < past.steps.length; i++) moments.push(read(i));
    const big = given.big ? (() => { state = given.big; return read(null); })() : null;
    console.log(JSON.stringify({moments, big, keys: plan.rows.map(r => [r.line.id, r.id, r.stations.map(s => s.key)])}));
    """

    @classmethod
    def setUpClass(cls):
        cls.shape, cls.state, cls.history = a_floor()
        big = json.loads(json.dumps(cls.state))
        big["lines"][0]["batch"]["changes"] = [{"number": 300 + i, "waited_hours": 30 - i} for i in range(30)]
        big["lines"][0]["batch"]["waiting"] = 30
        cls.got = run_node(cls.DRIVER, {"shape": cls.shape, "state": cls.state, "history": cls.history, "big": big})
        cls.keys = {line: (rid, stations) for line, rid, stations in cls.got["keys"]}

    def where_counted(self, m):
        """Where each layout place shows on the map, worked out here from the factory's own place names."""
        ring, queue, end = {}, {}, {}
        def into(table, key, n):
            table[key] = table.get(key, 0) + n
        for place, n in m["places"].items():
            if place in ("in:tests",):
                into(ring, "tests", n)
            elif place == "in:review":
                into(ring, "review", n)
            elif place == "back":
                into(queue, "loop", n)
            elif place == "hold:review":
                into(queue, "review", n)
            elif place == "ready":
                into(queue, "merge", n)
            elif place in ("bin", "out") or place.startswith("dock:"):
                into(end, place.split(":")[0], n)
            elif place.startswith("hopper:"):
                pass                                                          # counted on its hopper
            else:
                kind, rest = place.split(":", 1)
                rid, stations = self.keys[rest if kind != "in" else rest.split(":")[1]]
                if kind == "gate":
                    into(queue, stations[1] if place.endswith("line-0") else stations[2], n)       # line-0: staging, gate…; line-1: build, canary, gate…
                elif kind == "wait":
                    into(queue, stations[0], n)
                elif kind == "undone":
                    into(queue, rid + ":end", n)
                elif kind == "in" and rest.startswith("st:"):
                    into(ring, stations[int(rest.rsplit(":", 1)[1])], n)
        return ring, queue, end

    def test_every_change_the_factory_drawing_places_is_counted_once_in_the_same_place_now_and_at_every_step(self):
        for m in self.got["moments"]:
            ring, queue, _ = self.where_counted(m)
            shown_rings = {k: v for k, v in m["rings"].items() if v}
            self.assertEqual(shown_rings, ring, m["index"])
            self.assertEqual({k: len(v) for k, v in m["queues"].items()}, queue, m["index"])
            self.assertEqual(m["loop"], m["places"].get("back", 0))
            # The numbers on the hoppers and the bin: the factory's own (now: the reading's; then: the history's).
            self.assertEqual(m["funnels"], {k: m["waited"].get(k) for k in m["funnels"]})
            self.assertEqual(m["bin"], m["waited"].get("bin"))
            self.assertEqual([m["done"], m["unsure"], m["completed"]], m["pastSums"])
            board = {key: (n, person) for key, n, person, _ in m["board"]}
            self.assertEqual(board["review"][0], m["places"].get("hold:review", 0))
            self.assertEqual(board["merge"][0], m["places"].get("ready", 0))
            self.assertEqual(board["back"], (m["places"].get("back", 0), False))      # going round again needs nobody: listed, not counted
            self.assertEqual(board["gate|line-0"][0], m["places"].get("gate:line-0", 0))
            self.assertEqual(board["undone"][0], sum(v for k, v in m["places"].items() if k.startswith("undone:")))
            self.assertEqual(m["total"], sum(n for _, n, person, _ in m["board"] if person))

    def test_now_it_says_what_the_reading_says(self):
        now = self.got["moments"][0]
        self.assertEqual(now["funnels"], {"hopper|ideas": 2, "hopper|bugs": 1, "prs": 8})      # waiting.length and the open pull requests, as the factory writes them
        self.assertEqual(now["bin"], 2)
        self.assertEqual(now["rings"]["tests"], 3)                              # two whose tests have not reported, and the draft
        self.assertEqual(now["rings"]["review"], 1)
        board = {key: (n, ids) for key, n, _, ids in now["board"]}
        self.assertEqual(board["hopper|ideas"], (1, ["#201"]))                  # #202 has its go-ahead already: nobody is needed for it
        self.assertEqual(board["review"], (1, ["#141"]))
        self.assertEqual(board["merge"], (1, ["#142"]))
        self.assertEqual(board["gate|line-0"], (1, ["#59"]))
        self.assertEqual(board["alert|line-1"], (1, ["#7"]))                    # an open alert stops a line: a person is needed to close it
        self.assertEqual(board["undone"], (2, ["#70", "#71"]))
        self.assertEqual(board["back"][1], ["#143"])
        held = dict(self.got["moments"][0]["queues"])
        self.assertEqual([tone for _, tone in held[self.keys["line-0"][1][1]]], ["person"])      # held at the gate: amber
        self.assertEqual([tone for _, tone in held[self.keys["line-0"][1][0]]], ["", "", ""])    # waiting for its batch: plain

    def test_a_moment_in_the_history_shows_that_moment(self):
        steps = self.history["steps"]
        at_0930 = max(i for i, s in enumerate(steps) if s["when"] <= T("09:30"))
        m = self.got["moments"][at_0930 + 1]
        self.assertEqual(m["index"], at_0930)
        self.assertEqual(sorted(i for i, _ in m["queues"]["loop"]), ["c109", "c140"])      # sent back, and failed its tests: on the rework loop
        self.assertTrue(all(tone == "back" for _, tone in m["queues"]["loop"]))
        self.assertEqual(m["queues"][self.keys["line-0"][1][1]], [["c59", "person"]])      # #59 held at the gate since 09:12
        self.assertEqual(m["rings"]["review"], 0)
        self.assertEqual(m["queues"]["merge"], [["c120", "person"], ["c121", "person"], ["c122", "person"]])      # passed review, waiting for a person to merge
        self.assertEqual((m["bin"], m["completed"], m["funnels"]["hopper|ideas"]), (0, {}, 1))
        later = self.got["moments"][max(i for i, s in enumerate(steps) if s["when"] <= T("09:40")) + 1]
        self.assertEqual((later["bin"], sorted(i for i, _ in later["queues"]["loop"])), (2, ["c140"]))      # #109 went down the chute, and a request with it
        end = self.got["moments"][-1]
        self.assertEqual(end["completed"], {"line-0": 2, "line-1": 0})
        self.assertEqual(end["rings"][self.keys["line-1"][1][1]], 1)            # #121 stopped at the canary: it stays in that station

    def test_a_queue_longer_than_its_line_shows_what_fits_and_counts_the_rest(self):
        big = self.got["big"]
        first = self.keys["line-0"][1][0]
        self.assertEqual(len(big["queues"][first]), 30)                         # every one is counted, and listed
        room = big["rooms"][first]
        self.assertGreater(room, 3)
        self.assertLess(room, 30)                                               # the dots that fit, then "+N" for the rest
        shown = function("transitShow")
        self.assertIn("shown = list.length > room ? room - 1 : list.length", shown)
        self.assertIn('{...trSpot({kind: "queue", anchor}, shown, plan), more: list.length - shown}', shown)
        self.assertIn('const text = "+" + s.more', shown)
        ages = [i for i, _ in big["queues"][first]]
        self.assertEqual(ages[:3], ["c300", "c301", "c302"])                    # oldest nearest the station (the layout's order where all are alike)


if __name__ == "__main__":
    unittest.main()
