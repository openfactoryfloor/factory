"""Loading (0.105.0): from the first paint every section of the floor page is in its place, at about its size, and
what is still to come waits as a quiet placeholder until it lands (docs/APP.md, "While it loads").

What arrives when, on the page: the page itself (the header, and every section, from `startLoading`, before anything
is asked); the factory's shape (`describe`: the drawing, and the rows of "needs a person" by name); who is looking
(`access`: who you are, beside the title); the first reading (`state`: the time it was made, and what is where); and
the history (`history`: the playback bar, the history to read, and the counts on the drawing and the board). Loading
ends when that has landed or failed (the end of `read`), or when the floor is not shown at all (`hideFloor`).

Held here: the shell holds every section before any data; each placeholder goes when its data lands, and when it
fails; less motion stops the pulse; and no placeholder says a number. How much the page moves as data lands was
measured in a browser (the pull request says by how much); a test of text cannot measure it."""
import json
import re
import subprocess
import sys
import unittest

sys.path.insert(0, __import__("os").path.dirname(__file__))

import test_transit as tt  # noqa: E402

PAGE = tt.PAGE


class Shell(unittest.TestCase):
    def test_every_section_is_there_and_busy_before_anything_is_asked(self):
        start = tt.function("startLoading")
        for id_ in ("stage", "history", "transit-below", "logbox"):
            self.assertIn(f'"{id_}"', start)
        self.assertIn('for (const id of ["stage", "history", "transit-below", "logbox"]) document.getElementById(id).setAttribute("aria-busy", "true");', start)
        self.assertIn('document.getElementById("history").hidden = false; document.getElementById("logbox").hidden = false;', start)
        self.assertIn("below.replaceChildren(board, trKey()); below.hidden = false;", start)          # Transit: the board waits, the key is there at once
        self.assertIn('else document.getElementById("key").hidden = false;', start)                 # the factory drawing's key is there at once
        self.assertIn("trBar(true);", start)                                     # the Transit bar in its own order from the start: it does not move when the map comes
        self.assertIn('document.body.classList.add("loading");', start)
        # Called once, as the script starts, before the first question to the server.
        self.assertEqual(PAGE.count("\nstartLoading();\n"), 1)
        self.assertLess(PAGE.index("\nstartLoading();\n"), PAGE.index('try { me = await api("me"); }'))
        # The header keeps the room of what fills it: who you are and when the reading was made wait as bars, and the
        # controls that come with the first reading keep their room without being there to press.
        for rule in (".loading #who:empty::before", ".loading #asof:empty::before", ".loading #auto[hidden], .loading #cost[hidden] { display: inline-flex !important; visibility: hidden; }",
                     ".loading #history > * { visibility: hidden; }", ".loading #log:empty { height: 300px; }", ".sk-stage {"):
            self.assertIn(rule, PAGE, rule)

    def test_one_line_is_said_while_loading_and_the_waiting_parts_are_hidden_from_screen_readers(self):
        start, board = tt.function("startLoading"), tt.function("trWaiting")
        self.assertIn('room.setAttribute("aria-hidden", "true")', start)
        self.assertIn('b.setAttribute("aria-hidden", "true")', board)
        self.assertIn('<p class="notice" id="reading">Loading…</p>', PAGE)      # the one line said
        self.assertNotIn("aria-live", start + board)


class Landing(unittest.TestCase):
    def test_loading_ends_when_the_first_reading_lands_or_fails_and_when_the_floor_is_not_shown(self):
        read = PAGE[PAGE.index("async function read(again) {"):PAGE.index("\n}\n", PAGE.index("async function read(again) {"))]
        self.assertTrue(read.rstrip().endswith("stopLoading();"))       # after the try and its catch: landed or failed
        hide = tt.function("hideFloor")
        self.assertIn("stopLoading();", hide)

    def test_nothing_is_left_waiting_and_what_failed_shows_as_before(self):
        stop = tt.function("stopLoading")
        self.assertIn('document.body.classList.remove("loading");', stop)
        self.assertIn('for (const e of document.querySelectorAll("[aria-busy]")) e.removeAttribute("aria-busy");', stop)
        self.assertIn('for (const e of document.querySelectorAll(".sk-stage")) e.remove();', stop)
        self.assertIn('document.getElementById("history").hidden = !past;', stop)                  # no history: no bar, as before
        self.assertIn('document.getElementById("logbox").hidden = !(past && past.steps.length);', stop)
        self.assertIn('if (!shape) { const below = document.getElementById("transit-below"); below.replaceChildren(); below.hidden = true; document.getElementById("key").hidden = true; }', stop)
        self.assertIn('else if (tr && tr.board && tr.board.querySelector(".sk")) tr.board.replaceChildren();', stop)      # no reading: an empty board, as before

    def test_each_placeholder_is_replaced_by_its_own_data(self):
        self.assertIn("stage.replaceChildren(frame);", PAGE)                     # the drawing takes the stage's place
        self.assertIn("box.replaceChildren(add(el(\"div\", \"tr-board-head\")", tt.function("trBoard"))      # the board's numbers take its placeholders' place
        self.assertIn("if (loadingNow()) trWaiting(tr.board, plan);", tt.function("transitBuild"))
        self.assertIn('document.getElementById("history").hidden = !past && !loadingNow();', tt.function("words"))
        self.assertIn("log.replaceChildren();", tt.function("writeLog"))       # the history to read fills its box (its placeholder shows only while it is empty)


class Motion(unittest.TestCase):
    def test_less_motion_stops_the_pulse_and_leaves_the_placeholders(self):
        animated = re.search(r"\n  (\.sk, [^{]*) \{\n    background: [^}]*animation: sk-pulse", PAGE).group(1)
        still = re.search(r"@media \(prefers-reduced-motion: reduce\) \{ ([^{]*) \{ animation: none; \} \}", PAGE).group(1)
        self.assertEqual(still, animated)
        self.assertIn("color-mix(in srgb, currentColor 16%, transparent)", PAGE)     # in the colour of the words around: every theme, light and dark


class Sections(unittest.TestCase):
    """(0.160.30) A section that waits is its heading and grey rows, never a blank page, and nothing is left grey."""

    def test_a_section_has_its_rows_from_the_start_and_requests_until_its_answer(self):
        self.assertIn("startLoading();\nqueueMicrotask(drawSection);", PAGE)
        self.assertIn('document.body.classList.contains("loading")) add(panel, sectionHead(', tt.function("drawSection"))
        self.assertIn("top.append(waitRows(4)); list.append(waitRows(6));", tt.function("showAsk"))
        self.assertIn('if (section !== "floor" && !document.body.classList.contains("ready")) drawSection();', tt.function("stopLoading"))
        self.assertIn('box.append(el("span", "sk"))', tt.function("waitRows"))      # the one style, and its one rule for less motion


class NoNumbers(unittest.TestCase):
    def test_no_placeholder_says_anything_but_a_row_s_own_name(self):
        for rule in re.findall(r"\.loading [^{]*::before \{[^}]*\}", PAGE):
            self.assertNotRegex(rule, r'content: "[^"]', rule)                        # a bar, never words or a number
        self.assertNotRegex(tt.function("startLoading"), r"\d")

    @unittest.skipUnless(tt.NODE, "no node here to run the page's own functions")
    def test_the_waiting_board_names_its_rows_and_has_no_number_in_it(self):
        stub = """
const mk = (tag, cls, text) => ({tag, cls, text: text == null ? null : String(text), kids: [], attrs: {},
  setAttribute(k, v) { this.attrs[k] = v; }, append(...k) { this.kids.push(...k); }, replaceChildren(...k) { this.kids = k; }});
const el = mk, add = (p, ...k) => { for (const x of k) if (x) p.append(x); return p; };
const texts = n => typeof n === "string" ? [n] : [...(n.text != null ? [n.text] : []), ...n.kids.flatMap(texts)];
const bars = n => typeof n === "string" ? 0 : (n.cls && n.cls.split(" ")[0] === "sk" ? 1 : 0) + n.kids.reduce((a, k) => a + bars(k), 0);
"""
        driver = """
shape = given.shape;
const out = [];
for (const plan of [transitPlan(shape, 1200), null]) {
  const box = mk("section", "tr-board"); trWaiting(box, plan);
  out.push({texts: texts(box), bars: bars(box), rows: box.kids[1].kids.length, hidden: box.kids[1].kids.flatMap(li => li.kids).filter(k => k.cls && k.cls.startsWith("sk")).every(k => k.attrs["aria-hidden"] === "true")});
}
process.stdout.write(JSON.stringify(out));
"""
        shape = tt.shape_with([["staging", "gate", "production"], ["build", "publish"]])
        script = tt.HARNESS + "\n".join(tt.constant(c) for c in tt.CONSTANTS) + "\n" + "\n".join(tt.function(f) for f in tt.PURE) + "\n" + stub \
            + tt.function("trWaiting") + "const given = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n" + driver
        done = subprocess.run([tt.NODE, "-e", script], input=json.dumps({"shape": shape}), capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        named, unnamed = json.loads(done.stdout)
        # From the shape: the heading, and each row by its name; a bar where each count, and the total, will be.
        self.assertEqual(named["texts"][0], "Needs a person")
        self.assertIn("Merge · waiting for a person to merge", named["texts"])
        self.assertIn("line-0 gate · held for release", named["texts"])
        self.assertEqual(named["bars"], named["rows"] + 1)
        # Before the shape: the heading, and bars only.
        self.assertEqual(unnamed["texts"], ["Needs a person"])
        self.assertEqual(unnamed["bars"], unnamed["rows"] * 2 + 1)
        for got in (named, unnamed):
            self.assertTrue(got["hidden"])
            for words in got["texts"]:
                self.assertNotRegex(words, r"^\s*\d+\s*$", words)                     # never a count, and never a zero


if __name__ == "__main__":
    unittest.main()
