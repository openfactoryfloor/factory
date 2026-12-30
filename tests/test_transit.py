"""The Transit drawing (docs/THEMES.md, docs/APP.md "The Transit floor"): a second drawing of the same floor, chosen by a
theme that names it. What is checked here:

- by reading the page: how a drawing is chosen, that it reads the floor through the same functions as the factory
  drawing, that it carries no code from anywhere else, that its colours are its theme's tokens, that it stops moving for
  reduced motion, and that its fonts are the app's own;
- by running the page's own functions under Node (when there is a `node` to run them: GitHub's runners have one): the
  map's layout from the factory's shape, at many widths, with many stations and many lines, with no label box on a line
  or on another label, each label's words fitted to its box; long queues; every number the map shows, now and at each
  step of a history, against where the factory drawing's own layouts put each change; what a line, a gate, a hopper
  and the board say, against what the factory drawing's lamps, bars, numbers and lineNow say, state by state; the
  windows' rows in both drawings; and the routes a dot rides.

The page as a browser lays it out (that no label's rendered rectangle meets another's or a line, and which words a
browser cut short) is checked by running the page in a browser over many floors and widths; that check and its record
are with the pull request that brought this, and the boxes here are what the page holds each label to (it never
grows past its box).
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
// The factory drawing's lamps as they were set before they were shared (0.91.0's setGates), word for word: the
// shared lineState is held to it.
function factoryLamp(id, pastGates) {
  const now = state && state.lines ? state.lines.find(l => l.line === id) : null;
  let tone = "idle", up = false;
  if (pastGates) { const s = pastGates[id]; tone = s === "released" ? "go" : s === "held" ? "wait" : s ? "stop" : "idle"; up = s === "released"; }
  else if (now) {
    const stopped = now.stopped_by === null || (now.stopped_by || []).length, n = now.now;
    tone = stopped || (n && (n.what === "undone" || n.what === "failed")) ? "stop" : n && n.what === "held" ? "wait" : now.last_released ? "go" : "idle";
    up = tone === "go";
  }
  return {tone, up, holding: ((state && state.lines) || []).some(l => l.line === id && l.now && l.now.what === "held")};
}
const openGate = () => {}, openMerged = () => {}, openRequest = () => {}, openStuck = () => {}, openAny = () => {}, openChange = () => {}, openBatch = () => {}, drawer = () => {};
"""
PURE = ("trPath", "transitPlan", "trPlace", "transitCounts", "transitView", "trLineNote", "trSpot", "trSpots", "trRoute", "trMarkGroups", "transitFacts", "liveLayout", "pastLayout",
        "carriers", "neededNone", "rawCrates", "batchOf", "batchUnread", "batchTally", "batchWhy", "nowTallies", "lineState", "lineKind", "lineNow")
CONSTANTS = ("plural", "short", "WHAT", "TRANSIT", "TR_COLOURS", "TR_EM", "trWide", "trFit", "TR_SHORTER", "TR_WHAT", "trSpan", "trStations", "trRoom", "hopperCount", "WINDOWS",
             "TR_LINE_SAYS", "TR_NOTABLE", "trDotClass")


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
        # Transit is the floor's own theme unless whoever runs it chose another, and a person can choose it: the same one place in the page.
        page = pathlib.Path(app.PAGE).read_bytes()
        self.assertEqual(themes.page_for(page, "transit"), page)                  # a floor that chose nothing is Transit (since 0.103.1)
        self.assertEqual(themes.page_for(page, "classic"), page.replace(b'data-theme="transit" data-floor-theme="transit"', b'data-theme="classic" data-floor-theme="classic"'))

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

    def test_where_each_change_stands_is_the_factory_drawings_own_layouts(self):
        facts = function("transitFacts")
        self.assertIn("laid = then ? pastLayout(at) : null", facts)
        self.assertIn("laid ? laid.crates : liveLayout()", facts)
        self.assertIn("pastLayout(past.steps.length - 1)", facts)                # what each way out has taken: the factory's own sums
        self.assertIn("st = lineState(id, gatesThen)", facts)                     # how each line stands: the factory's lamps
        self.assertIn("kind: gatesThen ? (st.what || \"none\") : lineKind(id), words: gatesThen ? null : lineNow(id)", facts)
        counts = function("transitCounts")
        for never in ("state.lines", "state.open", "state.hoppers", "past.", "liveLayout", "pastLayout", "nowTallies"):
            self.assertNotIn(never, counts, never)                              # it counts only what it is given
        self.assertIn("const count = key => hopperCount(key, facts.waited);", counts)
        self.assertIn("gateHeld[id] = !!info.state.holding || held.length > 0;", counts)      # the line's own state, and the dots on top

    def test_the_factory_drawing_reads_the_same_shared_derivations(self):
        self.assertIn("const arm = arms[line.id], lamp = lamps[line.id], {tone, up} = lineState(line.id, pastGates);", function("setGates"))
        self.assertIn("const holding = lineState(line.id).holding;", part("function build() {", "function lineNow("))
        self.assertIn("const n = hopperCount(key, waited); tally[key].textContent = n == null ? \"\" : String(n);", function("tallies"))
        for window in ('drawer("Built here", WINDOWS.built("factory")', 'WINDOWS[kind](st)', 'drawer("Merge", WINDOWS.merge("factory")', 'drawer("Done: no release needed", WINDOWS.done("factory"))',
                       'drawer("Hopper: " + h.id, WINDOWS.hopper(h, "factory")', 'drawer("Hopper: pull requests", WINDOWS.prs("factory")', 'drawer("The bin", WINDOWS.bin()',
                       'drawer("Station: " + st.id, WINDOWS.station(line))', 'WINDOWS.released(line)'):
            self.assertIn(window, part("function build() {", "function lineNow("), window)
        transit = part("/* ── the Transit drawing ──", "// Which floor.")
        for window in ('WINDOWS.built("transit")', "WINDOWS[key](st)", 'WINDOWS.merge("transit")', 'WINDOWS.done("transit")', 'WINDOWS.hopper(h.def, "transit")', 'WINDOWS.prs("transit")',
                       "WINDOWS.bin()", "WINDOWS.station(line)", "WINDOWS.released(line)"):
            self.assertIn(window, transit, window)
        self.assertNotIn('["What it is"', transit)                              # no window of its own: every row is the shared one

    def test_the_stations_the_history_lays_out_by_are_named_the_same_way_in_both(self):
        build = part("function build() {", "function lineNow(")
        theirs = re.search(r"G\.stations\[line\.id\] = (stations\.map\(\(st, k\) => .*?\}\)\));", build).group(1)
        self.assertEqual(theirs.replace("stations.map", "line.stations.map"), re.search(r"const trStations = line => (.*);", PAGE).group(1))
        self.assertIn("for (const line of shape.lines) G.stations[line.id] = trStations(line);", function("transitBuild"))

    def test_what_is_not_the_drawing_is_the_pages_own_in_every_drawing(self):
        transit = part("/* ── the Transit drawing ──", "// Which floor.")
        for shared in ("dot.c.open()", "openGate(line, def)", "openBatch(line.id, b)", "openStuck(i)", "openRequest(w, h.id)", "openChange(c)"):
            self.assertIn(shared, transit, shared)
        self.assertNotIn("send(", transit)                                       # it decides nothing of its own
        self.assertIn("b.addEventListener(\"click\", () => jump(g.step));", function("trMarks"))
        self.assertIn("words(); transitWords();", function("transitSnap"))
        self.assertIn('jump(drawingIs("transit") ? trStepAt(Number(e.target.value)) : Number(e.target.value))', PAGE)      # the same slider and the same jump
        self.assertIn('for (const id of ["stage", "key", "history", "logbox", "transit-below"])', PAGE)


class Looks(unittest.TestCase):
    def rules(self):
        return re.sub(r"/\*.*?\*/", "", part("  /* The Transit drawing (a theme", "</style>"))

    def test_colours_are_tokens_of_the_theme_and_every_one_used_is_one_it_gives(self):
        data = themes.load()
        own = set(data["drawings"]["transit"]["tokens"])
        used = set(re.findall(r"var\(--(tr-[a-z0-9-]+)\)", PAGE)) | {"tr-line-" + str(i) for i in range(1, 7)}
        self.assertEqual(used - own, set())
        self.assertEqual(own - used, set())
        self.assertIn('colour: "tr-line-" + (i % TR_COLOURS + 1)', function("transitPlan"))

    def test_amber_is_only_for_a_person_and_red_only_for_the_rework_loop(self):
        rules = self.rules()
        ambers = sorted(sel.strip() for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", rules) if re.search(r"var\(--(?:wait|tr-board-person|wait-ink)\)", body))
        # (0.139.0) .tr-cnum.hold: a stop on the phone's down-the-page map where a person is needed, as .tr-label .tr-hold is
        self.assertEqual(ambers, sorted([".tr-label .tr-hold", ".tr-gate.tr-held", ".tr-dot.tr-person .tr-body", ".tr-rows li.tr-on", ".tr-badge", ".tr-tick.tr-hold", ".tr-mark.tr-hold", ".tr-cnum.hold"]))
        reds = sorted(sel.strip() for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", rules) if re.search(r"var\(--(?:stop|stop-ink|tr-rework-dot)\)", body))
        self.assertEqual(reds, sorted([".tr-loop", ".tr-loop-label", ".tr-dot.tr-back .tr-body", ".tr-tick.tr-rework", ".tr-mark.tr-rework", ".tr-loop-k"]))

    def test_a_dot_in_a_state_says_it_in_shape_too(self):
        # Since 0.84.2 a state's colour carries its shape: amber a hold, the rework loop's tint a cross. In the key too.
        rules = self.rules()
        self.assertIn('const TR_MARKS = {person: "M-1.7 -2.6 v5.2 M1.7 -2.6 v5.2", back: "M-2.3 -2.3 l4.6 4.6 M2.3 -2.3 l-4.6 4.6"};', PAGE)
        self.assertIn(".tr-dot.tr-person .tr-mk-person { display: inline;", rules)
        self.assertIn(".tr-dot.tr-back .tr-mk-back { display: inline;", rules)
        self.assertIn("return trDotMarks(g); };", function("trKey"))
        self.assertIn('[sw("", [dot("tr-person")]), "Amber with a hold: waits for a person"]', function("trKey"))
        self.assertIn('[sw("", [dot("tr-back")]), "With a cross: going round the rework loop"]', function("trKey"))
        self.assertIn("trDotMarks(g);", function("trDot"))

    def test_its_line_colours_can_be_told_apart_by_red_green_colour_blind_sight_where_lines_sit_side_by_side(self):
        from test_themes import seen_with
        for variant in ("light", "dark"):
            colours = themes.load()["themes"][2][variant]
            seq = [colours["tr-line-main"]] + [colours[f"tr-line-{i}"] for i in range(1, 7)]
            for sight in ("protanopia", "deuteranopia"):
                for a, b in [(0, 1), (0, 2)] + [(k, k + 2) for k in range(1, 5)]:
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
            # The marks on a dot in a state: the hold on amber, the cross on the loop's tint.
            self.assertGreaterEqual(contrast(c["tr-board"], c["wait"]), 4.5, variant)
            self.assertGreaterEqual(contrast(c["ink"], c["tr-rework-dot"]), 4.5, variant)

    def test_sizes_and_timings_have_one_source(self):
        # TRANSIT is the only place: every one of them is read, and the lines' widths, dashes and pace are set from it.
        constants = re.findall(r"(\w+): ", constant("TRANSIT").split("{", 1)[1])
        transit = part("/* ── the Transit drawing ──", "// Which floor.")
        for name in constants:
            self.assertRegex(transit, r"\b(?:T|TRANSIT|plan\.T)\." + name + r"\b", name)
        build = function("transitBuild")
        for setting in ('"tr-line tr-main", T.line', '"tr-line tr-quiet", T.thin', '"tr-flow", T.flowWidth, "1 " + (T.flowGap - 1)', '"tr-loop", T.reworkWidth, T.reworkDash + " " + (T.flowGap - T.reworkDash)',
                        'map.style.setProperty("--transit-cycle", T.flowCycle + "ms"); map.style.setProperty("--transit-gap", -T.flowGap + "px");'):
            self.assertIn(setting, build, setting)
        rules = self.rules()
        self.assertIn("animation: tr-flow var(--transit-cycle) linear infinite; } @keyframes tr-flow { to { stroke-dashoffset: var(--transit-gap); } }", rules)
        for sel in (".tr-line", ".tr-flow", ".tr-loop", ".tr-ring circle", ".tr-pill", ".tr-none-end"):
            body = re.search(re.escape(sel) + r" \{([^}]*)\}", rules).group(1)
            self.assertNotIn("stroke-width", body, sel)
            self.assertNotIn("stroke-dasharray", body, sel)

    def test_motion_stops_for_reduced_motion(self):
        rules = self.rules()
        self.assertIn("@media (prefers-reduced-motion: no-preference) { .tr-flow, .tr-loop { animation:", rules)
        self.assertEqual(rules.count("animation:"), 1)
        self.assertIn("@media (prefers-reduced-motion: reduce) { .tr-dot, .tr-gate { transition: none; } }", rules)
        self.assertIn("if (reduced || total < 1) { put(last[0], last[2]);", function("trGlide"))
        self.assertIn("if (run !== running) return Promise.resolve();", function("trGlide"))

    def test_a_label_never_grows_past_its_box(self):
        say = function("transitBuild")
        self.assertIn('b.style.left = L.box.x + "px"; b.style.top = L.box.y + "px"; b.style.width = L.box.w + "px"; b.style.height = L.box.h + "px";', say)
        rules = self.rules()
        self.assertIn(".tr-label { position: absolute; overflow: hidden;", rules)
        self.assertIn(".tr-label .tr-note { max-width: 100%; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }", rules)
        self.assertIn("-webkit-line-clamp: 2; line-clamp: 2;", re.search(r"\.tr-label \.tr-wait \{[^}]*\}", rules).group(0))
        self.assertIn('for (const x of b.querySelectorAll("b, .tr-note")) x.title = x.textContent;', say)      # cut short, it is said whole in its title
        # A station's box holds its name (18), what it does (16) and two lines of what waits (16 each).
        self.assertGreaterEqual(int(re.search(r"labelH: (\d+)", PAGE).group(1)), 18 + 16 + 16 * 2)

    def test_people_can_reach_and_hear_every_place_and_every_change(self):
        build = function("transitBuild")
        self.assertIn('const L = plan.labels[key], b = el(open ? "button" : "div", "tr-label " + cls);', build)
        self.assertIn('role: "group", "aria-label": "The changes on the map"', build)
        self.assertNotIn('"aria-hidden": "true"});\n  m.style', build)
        self.assertIn('const lineLayer = S("g", {"aria-hidden": "true"}), flowLayer = S("g", {"aria-hidden": "true"}), markLayer = S("g", {"aria-hidden": "true"}), dotLayer = S("g", {class: "tr-dots"})', build)
        dot = function("trDot")
        self.assertIn('S("g", {class: "tr-dot", tabindex: "0", role: "button"})', dot)
        self.assertIn('g.addEventListener("focus", show)', dot)
        self.assertIn('S("circle", {class: "tr-halo", r: 10.5}), S("circle", {class: "tr-halo2", r: 10.5})', dot)       # a ring that shows on any line
        self.assertIn(".tr-dot:focus-visible .tr-halo2, .tr-dot:hover .tr-halo2 { display: inline; stroke: var(--ink); stroke-width: 2.5; }", self.rules())
        view = function("transitView")
        for named in ('"Hopper " + h.name + ": "', '"The bin: "', '"Rework loop: "', '"Station " + st.id + " on line " + line.id', '"The gate on line " + line.id', '"Line " + line.id + ", live: "', '"Merge: "', '"No release: "'):
            self.assertIn(named, view, named)
        self.assertIn('dot.g.setAttribute("aria-label", trName(c) + ": " + trWhere(c) + ". Open it.");', function("transitShow"))
        self.assertIn('if (to.hidden) dot.g.setAttribute("aria-hidden", "true"); else dot.g.removeAttribute("aria-hidden");', function("transitShow"))
        # The playback bar's controls in the order they are seen, and back for the factory; the marks one stop, moved through by the arrow keys.
        bar = function("trBar")
        self.assertIn('for (const id of ["play", "when", "from", "scrubbox", "to", "back", "fwd", "live", "speed-box", "what"])', bar)
        self.assertIn("for (const e of trBarFactory.order) bar.append(e);", bar)
        marks = function("trMarks")
        self.assertIn("b.tabIndex = k ? -1 : 0;", marks)
        self.assertIn('e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0', marks)
        frame = function("transitBuild")
        self.assertIn('more("tr-scroll-right", "Show more of the map to the right", 1)', frame)      # a map wider than the window says so, and can be scrolled from the keyboard

    def test_while_the_past_is_shown_the_header_says_so(self):
        words = function("transitWords")
        self.assertIn('showing.replaceChildren("showing ", el("span", "tr-mono", dayTime(past.steps[at].when, true)), " · not live");', words)
        self.assertIn("showing.hidden = !then; asof.hidden = !!then;", words)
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



def node_driver(body):
    return body


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class Laid(unittest.TestCase):
    """The map laid out from the factory's shape alone, by the page's own transitPlan, run under Node."""

    DRIVER = """
    const out = [];
    for (const c of given.cases) {
      const plan = transitPlan(c.shape, c.wide, c.T ? {...TRANSIT, ...c.T} : undefined);
      const lines = Object.entries(plan.paths).map(([name, p]) => { const pts = []; for (let d = 0; d <= p.length; d += 3) pts.push(p.at(d)); pts.push(p.at(p.length)); return {name, pts}; });
      const words = Object.entries(plan.labels).map(([key, L]) => ({key, kind: L.box.kind, w: L.box.w, h: L.box.h, parts: L.parts,
        widths: Object.fromEntries(Object.entries(L.parts).map(([k, t]) => [k, trWide(t, k === "note" ? (L.box.kind === "hopper-name" ? "small" : "note") : k === "name" ? (L.box.kind === "hopper-name" ? "hop" : "name") : k === "tagName" ? "tag" : "small")]))}));
      out.push({W: plan.W, H: plan.H, M: plan.M, ms: plan.ms, boxes: plan.boxes, lines, words, rows: plan.rows.map(r => ({y: r.y, above: r.above, s: r.s, colour: r.colour, xs: r.stations.map(s => s.x), end: r.terminus.x, legX: r.legX})),
        main: plan.main.map(s => s.x), merge: plan.mergeX, wide: c.wide});
    }
    console.log(JSON.stringify(out));
    """

    def plans(self, cases):
        return run_node(self.DRIVER, {"cases": [{"shape": c[0], "wide": c[1], **({"T": c[2]} if len(c) > 2 else {})} for c in cases]})

    @staticmethod
    def meet(a, b, gap=0):
        return a["x"] < b["x"] + b["w"] + gap and b["x"] < a["x"] + a["w"] + gap and a["y"] < b["y"] + b["h"] + gap and b["y"] < a["y"] + a["h"] + gap

    def check(self, plan, why):
        boxes = plan["boxes"]
        for i, a in enumerate(boxes):
            self.assertGreaterEqual(a["x"], 0, (why, a))
            self.assertLessEqual(a["x"] + a["w"], plan["W"], (why, a))
            self.assertLessEqual(a["y"] + a["h"], plan["H"], (why, a))
            for b in boxes[i + 1:]:
                self.assertFalse(self.meet(a, b), (why, a, b))
            for line in plan["lines"]:
                for p in line["pts"]:
                    inside = a["x"] - 5 < p["x"] < a["x"] + a["w"] + 5 and a["y"] - 5 < p["y"] < a["y"] + a["h"] + 5
                    self.assertFalse(inside, (why, a["kind"], a.get("of"), line["name"], p))
        for r in plan["rows"]:
            xs = r["xs"] + [r["end"]]
            for x, y in zip(xs, xs[1:]):
                self.assertGreaterEqual(round(y - x, 6), 85, why)
            self.assertLessEqual(r["s"], 150, why)
        self.assertGreaterEqual(plan["W"], plan["wide"], why)
        # The words each label was given fit its box by the page's measure, unless nothing shorter could be said (a
        # name of the project's own, cut by the page and said whole in its title).
        for w in plan["words"]:
            for part_, width in w["widths"].items():
                if part_ in ("note", "tagName") or w["kind"] in ("station", "gate", "terminus", "merge", "none", "bin") and part_ == "name":
                    if width > w["w"] + 0.5:
                        self.assertIn(w["parts"][part_].lower(), [x.lower() for x in self.ONLY], (why, w["key"], part_, w["parts"][part_], width, w["w"]))

    ONLY = ()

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

    def test_the_tighter_spacings_the_floor_fits_with_lay_out_as_cleanly(self):
        # (0.139.0) transitFitted draws the roomiest of TR_TIGHTER that fits the width there is: each must keep every
        # label off the lines and off each other, as the roomiest does.
        found = re.search(r"const TR_TIGHTER = (\[.*?\]);", PAGE, re.S).group(1)
        tighter = json.loads(re.sub(r"(\w+):", r'"\1":', found))
        self.assertEqual(tighter[0], {})
        reference = [["staging", "gate", "shipping"], ["build", "canary", "staging", "gate", "publish", "evaluate"]]
        cases, why = [], []
        for T in tighter[1:]:
            for wide in (320, 800, 1044, 1204):
                for lines in ([], [["publish"]], reference, [["s", "gate"]] * 5, [["build", "gate", "publish"]] * 7):
                    shape = shape_with(lines)
                    shape["hoppers"] = shape["hoppers"] + [{"id": "h%d" % k, "label": "h%d" % k, "pick_up": "person" if k % 2 else "agent"} for k in range(4)]
                    cases.append((shape, wide, T)); why.append((T["side"], wide, len(lines)))
        for plan, w in zip(self.plans(cases), why):
            self.check(plan, w)
        self.assertLess(self.plans([(shape_with([["s", "gate"]] * 5), 320, tighter[-1])])[0]["W"], self.plans([(shape_with([["s", "gate"]] * 5), 320)])[0]["W"])

    def test_the_reference_factory_fits_at_1280_and_its_words_are_whole(self):
        reference = [["staging", "gate", "shipping"], ["build", "canary", "staging", "gate", "publish", "evaluate"]]
        two = shape_with(reference)
        two["hoppers"] = [h for h in two["hoppers"] if h["id"] == "ideas"]                 # as the reference: Ideas, and Pull requests
        plan = self.plans([(two, 1280)])[0]
        self.assertEqual(plan["W"], 1280)                                                   # no sideways scroll
        said = {w["key"]: w["parts"] for w in plan["words"]}
        self.assertEqual(said["line:0:1"]["note"], "a person releases")
        self.assertEqual(said["line:1:3"]["note"], "a person")                              # where the stations stand closer, the shorter way

    def test_release_lines_alternate_above_and_below_working_outwards_each_in_the_next_colour(self):
        plan = self.plans([(shape_with([["a"]] * 7), 1440)])[0]
        M = plan["M"]
        self.assertEqual([(r["above"], round((r["y"] - M) / 156)) for r in plan["rows"]], [(True, -1), (False, 1), (True, -2), (False, 2), (True, -3), (False, 3), (True, -4)])
        self.assertEqual([r["colour"] for r in plan["rows"]], [f"tr-line-{i}" for i in (1, 2, 3, 4, 5, 6, 1)])
        ups = [r["legX"] for r in plan["rows"] if r["above"]]
        self.assertEqual(ups, sorted(ups, reverse=True))
        self.assertEqual(len({r["end"] for r in plan["rows"]}), 1)

    def test_a_line_shortens_its_spacing_to_the_least_and_then_the_map_grows_and_scrolls(self):
        few, many, more = self.plans([(shape_with([["a", "b", "c"]]), 1900), (shape_with([["s%d" % k for k in range(11)]]), 1900), (shape_with([["s%d" % k for k in range(20)]]), 1900)])
        self.assertEqual(few["rows"][0]["s"], 150)
        self.assertEqual((many["W"], many["rows"][0]["s"] < 150, many["rows"][0]["s"] >= 85), (1900, True, True))
        self.assertEqual((more["W"] > 1900, more["rows"][0]["s"]), (True, 85))

    def test_the_sizes_in_transit_are_the_ones_the_map_is_drawn_to(self):
        base, wider = self.plans([(shape_with([["a", "gate"]] * 2), 1440), (shape_with([["a", "gate"]] * 2), 1440, {"row": 200, "minSpacing": 120, "labelH": 80})])
        self.assertEqual(round(base["rows"][1]["y"] - base["M"]), 156)
        self.assertEqual(round(wider["rows"][1]["y"] - wider["M"]), 200)
        self.assertEqual({w["h"] for w in wider["words"] if w["kind"] == "station"}, {80})


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class Counted(unittest.TestCase):
    """Every number on the map, against where the factory drawing's own layouts put each change."""

    DRIVER = """
    shape = given.shape; state = given.state; past = given.history;
    for (const line of shape.lines) G.stations[line.id] = trStations(line);
    for (const line of shape.lines) { const st = line.stations.find(s => s.kind === "gate" && s.gate); if (st) gates[line.id] = {line, st}; }
    const plan = transitPlan(shape, 1440), moments = [];
    const read = index => {
      at = index;
      const facts = transitFacts(), got = transitCounts(plan, facts, shape), view = transitView(plan, got, facts), places = {};
      for (const c of facts.crates) places[c.where] = (places[c.where] || 0) + 1;
      const queues = {}; for (const a in got.queues) queues[a] = got.queues[a].map(q => [q.c.id, q.tone]);
      const sums = index == null ? pastLayout(past.steps.length - 1) : index >= 0 ? pastLayout(index) : null;
      return {index, places, rings: got.rings, queues, funnels: got.funnels, bin: got.bin, completed: got.completed, done: got.done, unsure: got.unsure, loop: got.loop,
        board: got.board.map(b => [b.key, b.n, b.person, b.ids]), total: got.total, pastSums: sums ? [sums.done, sums.unsure, sums.completed] : [0, 0, {}],
        waited: index == null ? null : index >= 0 ? pastLayout(index).waited : {}, view,
        classicTallies: Object.fromEntries(plan.hops.map(h => [h.place, hopperCount(h.place, index == null ? null : index >= 0 ? pastLayout(index).waited : {})])),
        rooms: Object.fromEntries(Object.keys(plan.anchors).map(a => [a, trRoom(a, plan)]))};
    };
    moments.push(read(null));
    moments.push(read(-1));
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
        ring, queue = {}, {}
        def into(table, key, n):
            table[key] = table.get(key, 0) + n
        for place, n in m["places"].items():
            if place == "in:tests":
                into(ring, "tests", n)
            elif place == "in:review":
                into(ring, "review", n)
            elif place == "back":
                into(queue, "loop", n)
            elif place == "hold:review":
                into(queue, "review", n)
            elif place == "ready":
                into(queue, "merge", n)
            elif place in ("bin", "out") or place.startswith("dock:") or place.startswith("hopper:"):
                pass
            else:
                kind, rest = place.split(":", 1)
                rid, stations = self.keys[rest if kind != "in" else rest.split(":")[1]]
                if kind == "gate":
                    into(queue, stations[1] if place.endswith("line-0") else stations[2], n)
                elif kind == "wait":
                    into(queue, stations[0], n)
                elif kind == "undone":
                    into(queue, rid + ":end", n)
                elif kind == "in" and rest.startswith("st:"):
                    into(ring, stations[int(rest.rsplit(":", 1)[1])], n)
        return ring, queue

    def test_every_change_the_factory_drawing_places_is_counted_once_in_the_same_place_now_and_at_every_step(self):
        for m in self.got["moments"]:
            ring, queue = self.where_counted(m)
            self.assertEqual({k: v for k, v in m["rings"].items() if v}, ring, m["index"])
            self.assertEqual({k: len(v) for k, v in m["queues"].items()}, queue, m["index"])
            self.assertEqual({k: v for k, v in m["view"]["rings"].items() if v}, {k: str(v) for k, v in ring.items()}, m["index"])      # the number written in each ring
            self.assertEqual(m["loop"], m["places"].get("back", 0))
            self.assertEqual([m["done"], m["unsure"], m["completed"]], m["pastSums"])
            board = {key: (n, person) for key, n, person, _ in m["board"]}
            self.assertEqual(board["review"][0], m["places"].get("hold:review", 0))
            self.assertEqual(board["merge"][0], m["places"].get("ready", 0))
            self.assertEqual(board["back"], (m["places"].get("back", 0), False))
            self.assertEqual(m["total"], sum(n for _, n, person, _ in m["board"] if person))
            for row, (_, n, person, ids) in zip(m["view"]["board"]["rows"], m["board"]):
                self.assertEqual(row["on"], person and n > 0)
                for x in ids[:3]:
                    self.assertIn(x, row["value"])                              # which, not only how many

    def test_the_numbers_on_the_hoppers_and_the_bin_are_the_factorys_now_before_and_at_every_step(self):
        for m in self.got["moments"]:
            self.assertEqual(m["funnels"], m["classicTallies"], m["index"])     # the factory's tallies(): hopperCount
            self.assertEqual(m["view"]["funnels"], {k: "" if v is None else str(v) for k, v in m["classicTallies"].items()})
            if m["index"] is not None:
                self.assertNotIn(None, m["funnels"].values())                    # then, a hopper with nothing in it says 0, as the factory's does
                self.assertNotIn("not read yet", " ".join(v for k, v in m["view"]["aria"].items() if k.startswith("hopper|") or k == "prs"))
                self.assertEqual(m["bin"], (m["waited"] or {}).get("bin", 0))
        before = self.got["moments"][1]
        self.assertEqual((before["index"], set(before["funnels"].values()), before["bin"]), (-1, {0}, 0))      # as play starts, as the factory starts it: all at 0

    def test_now_it_says_what_the_reading_says(self):
        now = self.got["moments"][0]
        self.assertEqual(now["funnels"], {"hopper|ideas": 2, "hopper|bugs": 1, "prs": 8})
        self.assertEqual(now["bin"], 2)
        self.assertEqual(now["rings"]["tests"], 3)
        self.assertEqual(now["rings"]["review"], 1)
        board = {key: (n, ids) for key, n, _, ids in now["board"]}
        self.assertEqual(board["hopper|ideas"], (1, ["#201"]))
        self.assertEqual(board["review"], (1, ["#141"]))
        self.assertEqual(board["merge"], (1, ["#142"]))
        self.assertEqual(board["gate|line-0"], (1, ["#59 held 48 min"]))
        self.assertEqual(board["alert|line-1"], (1, ["#7"]))
        self.assertEqual(board["undone"], (2, ["#70", "#71"]))
        self.assertEqual(board["bin"], (2, ["#109", "#204"]))                             # the bin: each item waits for a person to decide
        self.assertEqual(board["back"][1], ["#143"])
        self.assertEqual(now["total"], 1 + 1 + 1 + 1 + 1 + 2 + 2)                   # undone counted too
        queues = now["queues"]
        self.assertEqual([tone for _, tone in queues[self.keys["line-0"][1][1]]], ["person"])
        self.assertEqual([tone for _, tone in queues[self.keys["line-0"][1][0]]], ["", "", ""])
        self.assertEqual(now["view"]["gates"], {"line-0": True, "line-1": False})

    def test_queues_put_the_oldest_nearest_the_station(self):
        # Now: by how long each has waited (the batch's oldest first); then: by the step that moved it last.
        now = self.got["moments"][0]
        self.assertEqual([i for i, _ in now["queues"][self.keys["line-0"][1][0]]], ["c60", "c61", "c62"])       # waited 2, 1.9, 1.8 hours
        big = self.got["big"]
        self.assertEqual([i for i, _ in big["queues"][self.keys["line-0"][1][0]]][:3], ["c300", "c301", "c302"])
        steps = self.history["steps"]
        m = self.got["moments"][max(i for i, s in enumerate(steps) if s["when"] <= T("09:30")) + 2]
        self.assertEqual([i for i, _ in m["queues"]["merge"]], ["c120", "c121", "c122"])                       # passed review at 09:20, 09:21, 09:22

    def test_a_moment_in_the_history_shows_that_moment(self):
        steps = self.history["steps"]
        at_0930 = max(i for i, s in enumerate(steps) if s["when"] <= T("09:30"))
        m = self.got["moments"][at_0930 + 2]
        self.assertEqual(m["index"], at_0930)
        self.assertEqual(sorted(i for i, _ in m["queues"]["loop"]), ["c109", "c140"])
        self.assertTrue(all(tone == "back" for _, tone in m["queues"]["loop"]))
        self.assertEqual(m["queues"][self.keys["line-0"][1][1]], [["c59", "person"]])
        self.assertTrue(m["view"]["gates"]["line-0"])
        self.assertEqual(m["rings"]["review"], 0)
        self.assertEqual(m["queues"]["merge"], [["c120", "person"], ["c121", "person"], ["c122", "person"]])
        self.assertEqual((m["bin"], m["completed"], m["funnels"]["hopper|ideas"], m["funnels"]["hopper|bugs"]), (0, {}, 1, 0))
        later = self.got["moments"][max(i for i, s in enumerate(steps) if s["when"] <= T("09:40")) + 2]
        self.assertEqual((later["bin"], sorted(i for i, _ in later["queues"]["loop"])), (2, ["c140"]))
        end = self.got["moments"][-1]
        self.assertEqual(end["completed"], {"line-0": 2, "line-1": 0})
        self.assertEqual(end["rings"][self.keys["line-1"][1][1]], 1)
        self.assertEqual(end["view"]["notes"]["line:1"], "1 undone: needs a person")

    def test_a_queue_longer_than_its_line_shows_what_fits_and_counts_the_rest(self):
        big = self.got["big"]
        first = self.keys["line-0"][1][0]
        self.assertEqual(len(big["queues"][first]), 30)
        room = big["rooms"][first]
        self.assertGreater(room, 3)
        self.assertLess(room, 30)
        spots = function("trSpots")
        self.assertIn("shown = list.length > room ? room - 1 : list.length", spots)
        self.assertIn("more.push({anchor, ...trSpot({kind: \"queue\", anchor}, shown, plan), more: list.length - shown});", spots)


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class Facts(unittest.TestCase):
    """What a line, a gate, a hopper and the board say on the Transit map, against what the factory drawing's lamps,
    gate bars, numbers and lineNow say for the same state, state by state (not through any mapping of this test's own)."""

    DRIVER = """
    const out = [];
    for (const c of given.cases) {
      shape = given.shape; state = c.state; past = given.history; at = null; G = {stations: {}}; gates = {};
      for (const line of shape.lines) G.stations[line.id] = trStations(line);
      const plan = transitPlan(shape, 1440), facts = transitFacts(), got = transitCounts(plan, facts, shape), view = transitView(plan, got, facts);
      out.push({name: c.name, factory: factoryLamp("line-0", null), shared: lineState("line-0", null), lineNow: lineNow("line-0"), kind: lineKind("line-0"),
        gate: view.gates["line-0"], gateWords: view.waits["line:0:1"], gateAria: view.aria["line:0:1"], note: view.notes["line:0"], hold: view.holds["line:0"], aria: view.aria["line:0"], tag: view.tags["line:0"],
        board: got.board.filter(b => b.key.endsWith("line-0") || b.key === "undone").map(b => [b.key, b.n, b.ids]), total: got.total});
    }
    // Every step of a history: the factory's lamp at that step against the map's.
    shape = given.shape; state = given.cases[0].state; past = given.history; G = {stations: {}};
    for (const line of shape.lines) G.stations[line.id] = trStations(line);
    const steps = [];
    for (let i = 0; i < past.steps.length; i++) { at = i; const laid = pastLayout(i), plan = transitPlan(shape, 1440), facts = transitFacts(), got = transitCounts(plan, facts, shape), view = transitView(plan, got, facts);
      for (const id of ["line-0", "line-1"]) steps.push({i, id, factory: factoryLamp(id, laid.gates), shared: lineState(id, laid.gates), gate: view.gates[id], note: view.notes["line:" + (id === "line-0" ? 0 : 1)]}); }
    console.log(JSON.stringify({out, steps}));
    """

    def cases(self):
        shape, state, history = a_floor()
        base = json.loads(json.dumps(state))
        base["lines"][0]["batch"] = None
        base["lines"][1].update(now=None, stopped_by=[])                       # the other line quiet: what is counted is this line's
        out = []

        def case(name, **now):
            st = json.loads(json.dumps(base))
            st["lines"][0].update(now)
            out.append({"name": name, "state": st})
        case("held with numbers", now={"what": "held", "ago": "20 min", "carries": [59]})
        case("held without numbers", now={"what": "held", "ago": "20 min", "carries": []})
        case("undone with numbers", now={"what": "undone", "ago": "1 hour", "carries": [80, 81]})
        case("undone without numbers", now={"what": "undone", "ago": "1 hour", "carries": []})
        case("failed with numbers", now={"what": "failed", "ago": "1 hour", "carries": [80]})
        case("failed without numbers", now={"what": "failed", "ago": "1 hour", "carries": []})
        case("alert could not be read", now=None, stopped_by=None)
        case("an open alert", now=None, stopped_by=[{"number": 7}, {"number": 8}])
        case("stopped before the gate", now={"what": "stopped", "ago": "5 min", "carries": [90], "station": "staging"})
        case("flowing", now=None)
        case("nothing released yet", now=None, last_released=None)
        case("a release under way", now=None, batch={"waiting": 2, "at_most": 8, "oldest_hours": 1, "no_longer_than": 4, "why": "under_way", "words": "a release is under way", "changes": []})
        st = json.loads(json.dumps(base)); st["lines"] = [l for l in st["lines"] if l["line"] != "line-0"]
        out.append({"name": "its releases not read", "state": st})
        out.append({"name": "before the first reading", "state": None})
        return shape, history, out

    @classmethod
    def setUpClass(cls):
        shape, history, cases = cls.cases(cls)
        cls.got = run_node(cls.DRIVER, {"shape": shape, "history": history, "cases": cases})
        cls.by = {c["name"]: c for c in cls.got["out"]}

    def test_the_shared_line_state_is_the_factory_drawings_lamp_and_bar_as_they_were(self):
        for c in self.got["out"]:
            self.assertEqual(c["shared"]["tone"], c["factory"]["tone"], c["name"])
            self.assertEqual(c["shared"]["up"], c["factory"]["up"], c["name"])
            self.assertEqual(c["shared"]["holding"], c["factory"]["holding"], c["name"])
        for s in self.got["steps"]:
            self.assertEqual((s["shared"]["tone"], s["shared"]["up"]), (s["factory"]["tone"], s["factory"]["up"]), s)

    def test_the_map_says_of_each_line_what_the_factory_drawing_says(self):
        # Each thing lineNow can say, and the lamp's tone: the gate, the line's words at its terminus (with lineNow's
        # own words for a screen reader), the board and its total.
        expect = {  # case: (lineNow begins, gate held, words at the terminus, amber, board rows that must count)
            "held with numbers": ("Held for a person", True, "held for a person", True, {"gate|line-0": 1}),
            "held without numbers": ("Held for a person", True, "held for a person", True, {"gate|line-0": 1}),
            "undone with numbers": ("The last release was undone", False, "2 undone: needs a person", True, {"undone": 2}),
            "undone without numbers": ("The last release was undone", False, "undone: needs a person", True, {"undone": 1}),
            "failed with numbers": ("The last release was failed", False, "1 failed: needs a person", True, {"undone": 1}),
            "failed without numbers": ("The last release was failed", False, "failed: needs a person", True, {"undone": 1}),
            "alert could not be read": ("Whether an alert is stopping it could not be read.", False, "alerts could not be read", True, {"alert|line-0": 1}),
            "an open alert": ("Stopped: an alert is open (#7, #8)", False, "an open alert stops it", True, {"alert|line-0": 2}),
            "stopped before the gate": ("The newest release run was stopped before the gate", False, "stopped before the gate", False, {}),
            "flowing": ("Flowing.", False, "last release 3 hours ago", False, {}),
            "nothing released yet": ("No release decided by the factory's gate has been seen yet.", False, "no release seen yet", False, {}),
            "a release under way": ("Flowing.", False, "last release 3 hours ago", False, {}),
            "its releases not read": ("Its releases could not be read.", False, "releases not read", False, {}),
            "before the first reading": ("Still reading", False, "still reading", False, {}),
        }
        for name, (says, held, note, amber, counted) in expect.items():
            c = self.by[name]
            self.assertTrue(c["lineNow"].startswith(says), (name, c["lineNow"]))
            self.assertEqual(c["gate"], held, name)
            self.assertEqual(c["gate"], c["factory"]["holding"], name)                            # the factory's gate says "holding" exactly then
            self.assertEqual(c["gateWords"], "held for a person" if held else "", name)
            self.assertIn("holding a release for a person" if held else "not holding anything", c["gateAria"], name)
            self.assertEqual((c["note"], c["hold"]), (note, amber), name)
            if c["factory"]["tone"] == "stop":
                self.assertTrue(c["hold"], name)                                  # a red lamp on the factory floor: a person is needed, and the map says so
            self.assertIn(c["lineNow"], c["aria"], name)                          # lineNow's own words, for a screen reader
            rows = {key: n for key, n, _ in c["board"]}
            for key, n in counted.items():
                self.assertEqual(rows.get(key), n, (name, key, rows))
        self.assertIn("a release is under way", self.by["a release under way"]["tag"])
        self.assertEqual(self.by["held without numbers"]["board"][0], ["gate|line-0", 1, ["a release held 20 min"]])

    def test_at_every_step_the_gate_is_held_exactly_when_the_factorys_lamp_says_so(self):
        for s in self.got["steps"]:
            self.assertEqual(s["gate"], s["factory"]["tone"] == "wait", s)


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class Windows(unittest.TestCase):
    """The windows: the same rows in both drawings, and the factory's words as they were."""

    DRIVER = """
    shape = {lines: [{id: "api", feeds: ["api/**"], watch: null}]}; state = null;
    const st = {id: "qa", requires: ["tests"], automatic_reviewer: true, automatic_passes: ["code"], skipped_when_only: ["docs/**"]}, h = {id: "ideas", label: "idea", pick_up: "person", takes_leftovers: true};
    const out = {};
    for (const look of ["factory", "transit"]) out[look] = {built: WINDOWS.built(look), tests: WINDOWS.tests(st), review: WINDOWS.review(st), merge: WINDOWS.merge(look), done: WINDOWS.done(look),
      hopper: WINDOWS.hopper(h, look), agent: WINDOWS.hopper({...h, pick_up: "agent"}, look), prs: WINDOWS.prs(look), bin: WINDOWS.bin(), station: WINDOWS.station(shape.lines[0]), released: WINDOWS.released(shape.lines[0])};
    console.log(JSON.stringify(out));
    """
    # The factory drawing's windows as 0.91.0 wrote them: what a person is told there stays as it was.
    FACTORY = {
        "built": [["What it is", "Where a request becomes a change: a person, or their agent, or the factory's builder writes it and opens a pull request."],
                  ["Sent back", "A change that fails its tests or its review comes round the rework loop to here, and waits below until a new version is pushed."]],
        "merge": [["What it is", "Where a change that has passed is accepted onto the branch. From here it rides to the line that releases it, or it is done."],
                  ["Waiting below", "Changes that have passed their tests and their review, and are waiting for a person to merge them. The factory does not merge by itself."],
                  ["When nothing waits", "A change merged as soon as it passed (by a person, or by GitHub's own auto-merge where the project has switched it on) goes straight through this station and never sits in the bay."]],
        "done": [["What it is", "A change that was accepted and that no release line carries: a document, a test, a setting. It is finished the moment it is accepted: this station takes it in, ticks it as done, and it carries straight on down the right side into “completed”."],
                 ["Other accepted work", "Rides past, is turned back along the return belt at the turntable, and goes round to its release line to wait for that line's next release."],
                 ["The count under it", "The changes the kept history shows needed no release: no release carried them, and every line that was releasing when they were accepted has decided a release since, without them."],
                 ["“More, release not known”", "Changes no kept release carried, where the history cannot say why: accepted before a line's releases were first on record, or with no release decided since. In the replay they leave by this station too."]],
        "hopper": [["What it is", "Where requests wait before anybody works on them (the label “idea”)."], ["Who may start work", "Each waits for a person to give the go-ahead (the amber valve)."], ["Also", "A review's leftover points land here."]],
        "agent": [["What it is", "Where requests wait before anybody works on them (the label “idea”)."], ["Who may start work", "An agent may start on these by itself (the green valve)."], ["Also", "A review's leftover points land here."]],
        "prs": [["What it is", "The front door for finished work: a change that a person, their agent, or the factory's builder has written and opened as a pull request. It drops onto the belt here."],
                ["Who may start work", "Nobody has to: the work is already done. The line takes it from here."], ["The number on it", "Pull requests that are open now."]],
        "bin": [["What it is", "Where work lands when the line could not sort it. Each item waits for a person to decide. What a person put here, a person can take out again; what the factory put here leaves when its cause is dealt with."]],
        "station": [["Line", "api"], ["What it is", "A step of this line's own. The project decides what happens here."]],
        "tests": [["What it does", "Runs the project's checks on every change."], ["Must pass", ["tests"]], ["A change that fails", "Goes round the rework loop, back to whoever built it."]],
        "review": [["What it does", "A reviewer who did not write the change reads it."], ["Automatic reviewer", "Yes. Its pass counts for: code. A higher-risk change still needs a person."],
                   ["Skipped for", "Changes that touch only: docs/**"], ["Sent back", "Goes round the rework loop."]],
    }

    @classmethod
    def setUpClass(cls):
        cls.got = run_node(cls.DRIVER, {})

    def test_the_factory_drawings_windows_say_what_they_said(self):
        for name, rows in self.FACTORY.items():
            self.assertEqual(self.got["factory"][name], rows, name)

    def test_both_drawings_windows_carry_the_same_rows(self):
        for name in self.got["factory"]:
            factory, transit = self.got["factory"][name], self.got["transit"][name]
            self.assertEqual(len(factory), len(transit), name)
            for (k1, v1), (k2, v2) in zip(factory, transit):
                if name == "merge" and k1 == "Waiting below":
                    self.assertEqual(k2, "Waiting before it")                    # the bay is the factory's picture
                else:
                    self.assertEqual(k1, k2, name)
                if v1 != v2:                                                    # only the words about the picture differ
                    self.assertTrue(re.search(r"belt|valve|bay|below|station|turntable|right side", v1), (name, k1, v1))
                    self.assertFalse(re.search(r"belt|valve|bay|turntable", v2), (name, k1, v2))


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class Moves(unittest.TestCase):
    """The routes a dot rides, the marks under the slider, and the look of a dot in a state."""

    DRIVER = """
    const plan = transitPlan(given.shape, 1440), main = plan.paths.main, out = {};
    const d = x => main.atX(x);
    out.toBin = trRoute({path: "main", d: d(plan.main[1].x)}, {path: "chute", d: plan.paths.chute.length}, plan);
    out.chuteJoins = plan.chuteJoins;
    out.back = trRoute({path: "main", d: plan.anchors.merge.d - 30}, {path: "main", d: d(plan.main[1].x)}, plan);
    out.toLoop = trRoute({path: "main", d: d(plan.main[1].x)}, {path: "loop", d: plan.paths.loop.length - 20}, plan);
    out.toLine = trRoute({path: "main", d: d(plan.main[2].x)}, {path: "line:0", d: plan.anchors["line:0:0"].d - 24}, plan);
    out.fromHopper = trRoute({path: "hop:1", d: 0}, {path: "main", d: d(plan.main[1].x)}, plan);
    out.classes = {person: trDotClass("person", false), back: trDotClass("back", false), plain: trDotClass("", false), draft: trDotClass("", true)};
    const steps = given.steps, from = Date.parse(steps[0].when), to = Date.parse(steps[steps.length - 1].when);
    out.marks = trMarkGroups(steps, from, to, 600).groups.map(g => ({words: g.words, kinds: g.marks.map(m => m.s.step), step: g.step}));
    console.log(JSON.stringify(out));
    """

    @classmethod
    def setUpClass(cls):
        shape, state, history = a_floor()
        crowded = [{"when": T("09:%02d" % (10 + i // 3)), "change": 500 + i, "step": ["held", "sent_back", "binned", "tests_failed"][i % 4]} for i in range(24)]
        for s in crowded:
            if s["step"] == "held":
                s.update(line="line-0", carries=[s.pop("change")])
        cls.got = run_node(cls.DRIVER, {"shape": shape, "steps": history["steps"] + sorted(crowded, key=lambda s: s["when"])})

    def test_a_change_bound_for_the_bin_goes_down_the_chute(self):
        legs = self.got["toBin"]
        self.assertEqual([leg[0] for leg in legs], ["main", "chute"])
        self.assertAlmostEqual(legs[0][2], self.got["chuteJoins"])

    def test_a_change_going_back_goes_round_the_rework_loop_not_back_along_the_line(self):
        self.assertEqual([leg[0] for leg in self.got["back"]], ["main", "loop", "main"])
        self.assertEqual([leg[0] for leg in self.got["toLoop"]], ["main", "loop"])
        self.assertEqual([leg[0] for leg in self.got["toLine"]], ["main", "line:0"])
        self.assertEqual([leg[0] for leg in self.got["fromHopper"]], ["hop:1", "main"])
        for legs in (self.got["toBin"], self.got["toLine"], self.got["fromHopper"]):
            for leg in legs:
                self.assertGreaterEqual(leg[2], leg[1] - 0.5, legs)                 # always the way the line runs
        self.assertLess(self.got["back"][0][2], self.got["back"][0][1])          # back along the main line only as far as where the loop leaves it

    def test_a_dot_in_a_state_has_its_class(self):
        self.assertEqual(self.got["classes"], {"person": "tr-dot tr-person", "back": "tr-dot tr-back", "plain": "tr-dot", "draft": "tr-dot tr-draft"})
        self.assertIn('{...trSpot(got.at[q.c.id], k, plan), tone: q.tone}', function("trSpots"))
        self.assertIn('dot.g.setAttribute("class", trDotClass(to.tone, c.draft));', function("transitShow"))
        self.assertIn("if (kind === \"gate\" || kind === \"in:gate\") return queue(holds, \"person\");", function("trPlace"))
        self.assertIn('tr.gates[r.line.id].classList.toggle("tr-held", !!view.gates[r.line.id]);', function("trApply"))

    def test_every_hold_under_the_slider_has_words_and_the_most_notable_are_named_first(self):
        groups = self.got["marks"]
        self.assertTrue(groups)
        for g in groups:
            if "held" in g["kinds"]:
                self.assertIn("held", g["words"], g)                            # never a hold left as a bare tick
            elif "sent_back" in g["kinds"]:
                self.assertIn("sent back", g["words"], g)
            elif "binned" in g["kinds"]:
                self.assertIn("binned", g["words"], g)


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class Dated(unittest.TestCase):
    """The playback bar never shows a bare time for a moment that is not today's: a replay of days ago was taken for
    today's. Every time the bar shows or reads out carries its day (dayTime), in the viewer's own time zone."""

    DRIVER = """
    console.log(JSON.stringify(given.cases.map(c => dayTime(c[0], c[1], c[2], c[3]))));
    """

    @staticmethod
    def said(zone, cases):
        script = function("dayTime") + "\nconst given = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n" + Dated.DRIVER
        done = subprocess.run([NODE, "-e", script], input=json.dumps({"cases": cases}), capture_output=True, text=True, timeout=60, env={"TZ": zone, "PATH": ""})
        if done.returncode:
            raise AssertionError(done.stderr[-3000:])
        return json.loads(done.stdout)

    def test_today_another_day_and_another_year(self):
        now = "2026-12-14T15:00:00Z"
        cases = [[t, compact, now, "en-GB"] for t in ("2026-12-14T13:29:00Z", "2026-12-11T13:29:00Z", "2025-12-11T13:29:00Z") for compact in (False, True)]
        self.assertEqual(self.said("Europe/London", cases),
                         ["Today 13:29", "13:29", "Fri 11 Dec 13:29", "11 Dec 13:29", "Thu, 11 Dec 2025 13:29", "11 Dec 2025 13:29"])
        # In the viewer's own words: the month by name, so the day and the month are never mistaken for each other.
        # (Only the day is held here: how a 12-hour clock spaces its "PM" differs between versions of Node's ICU.)
        full, compact = self.said("America/New_York", [["2026-12-11T18:29:00Z", False, now, "en-US"], ["2026-12-11T18:29:00Z", True, now, "en-US"]])
        self.assertTrue(full.startswith("Fri, Dec 11 01:29"), full)
        self.assertTrue(compact.startswith("Dec 11 01:29"), compact)

    def test_across_midnight(self):
        now = "2026-12-14T00:10:00Z"
        self.assertEqual(self.said("UTC", [["2026-12-13T23:50:00Z", False, now, "en-GB"], ["2026-12-14T00:05:00Z", False, now, "en-GB"], ["2026-12-13T23:50:00Z", True, now, "en-GB"]]),
                         ["Sun 13 Dec 23:50", "Today 00:05", "13 Dec 23:50"])
        # Just after the new year, last night is last year's, and says so.
        self.assertEqual(self.said("UTC", [["2026-12-31T23:50:00Z", False, "2027-01-01T00:30:00Z", "en-GB"]]), ["Thu, 31 Dec 2026 23:50"])

    def test_today_is_the_viewers_own_day(self):
        # One moment, one reading: in London it was late last night; in Auckland it is earlier today.
        cases = [["2026-12-13T23:30:00Z", False, "2026-12-14T08:00:00Z", "en-GB"]]
        self.assertEqual(self.said("Europe/London", cases), ["Sun 13 Dec 23:30"])
        self.assertEqual(self.said("Pacific/Auckland", cases), ["Today 12:30"])

    def test_the_bar_says_every_moment_with_its_day(self):
        words = function("transitWords")
        self.assertNotIn("toLocaleTimeString", words)
        for said in ('when.textContent = shown ? dayTime(shown) : "";', "from.textContent = dayTime(span.from, true); to.textContent = dayTime(span.to, true);",
                     '"showing " + dayTime(past.steps[at].when) + ", step "'):
            self.assertIn(said, words)
        marks = function("trMarks")
        self.assertIn('"Go to " + g.words + ", " + dayTime(past.steps[g.step].when)', marks)
        self.assertIn('dayTime(m.s.when, true) + ": " + sentence(m.s)', marks)
        self.assertIn("when.textContent = dayTime(s.when);", function("words"))      # the factory drawing's bar too


if __name__ == "__main__":
    unittest.main()
