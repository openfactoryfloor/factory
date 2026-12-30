"""The floor reads again by itself while its tab is in front (docs/APP.md, "GitHub's hourly allowance").

- By reading the page: the constants, the control and its words, where the next ask is planned from.
- By running the page's own "reading again by itself" part under Node (where there is a `node`: GitHub's runners have
  one), with the clock, the timers, the server's answers and the document made up: when it asks and what (v0.144.0:
  "has it changed?" every half minute while somebody is at the page, the state only when the answer moves), that it
  never asks `fresh=1` or `watch=1`, stops while the tab is hidden and after hours with nobody at it, is turned off
  and on and remembered, backs off when the server cannot answer or the allowance is low, never asks while another
  reading or the watch after a decision is under way, and hands a reading that is being made to the page's own wait.
- On the server: however many times one person's tabs ask within the five minutes a reading is kept, GitHub is read
  once, in-process, on copies sharing a store, and on Lambda (one job, one run asked for)."""
import datetime
import json
import pathlib
import re
import shutil
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from factory import app, config, status  # noqa: E402

PARSE, GATHER = config.parse, status.gather       # the real ones, whatever a fixture patches later

PAGE = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
NODE = shutil.which("node")
SHOP = "example/shop"
BLOCK = PAGE[PAGE.index("/* ── reading again by itself"):PAGE.index("// The line is laid out to the width there is")]


def function(name):
    found = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", PAGE, re.M)
    return PAGE[found.start():PAGE.index("\n}\n", found.start()) + 2]


class Page(unittest.TestCase):
    def test_it_asks_whether_anything_changed_every_half_minute_and_backs_off_to_half_an_hour(self):
        # (0.144.0) how old a reading may be is the server's to decide (app.kept_for); the page only asks whether there
        # is a newer one, a question the server answers from what it holds
        self.assertIn("const AUTO_EVERY = 30 * 1000;", BLOCK)
        self.assertIn("const AUTO_QUIET = 2 * 60 * 1000;", BLOCK)
        self.assertIn("const AUTO_SLOW = 2 * 60 * 1000;", BLOCK)
        self.assertIn("const AUTO_SPREAD = [0, 5 * 1000];", BLOCK)
        self.assertIn("const AUTO_SOONEST = 15 * 1000;", BLOCK)
        self.assertIn("const AUTO_BACK = 5 * 60 * 1000;", BLOCK)
        self.assertIn("const AUTO_MOST = 30 * 60 * 1000;", BLOCK)
        self.assertIn("const AUTO_IDLE = 8 * 60 * 60 * 1000;", BLOCK)
        self.assertIn('const AUTO_KEY = "factory.refresh";', BLOCK)
        self.assertNotIn("setInterval", PAGE)                                    # no interval: each ask plans the next (the foot's half-minute wording timer asks nothing: Stamped)

    def test_it_asks_plainly_and_only_for_the_state_and_the_history(self):
        asked = re.findall(r'api\(([^)]*)\)', BLOCK)
        self.assertEqual(asked, ['"projects/" + project + "/version"', '"projects/" + project + "/state"', '"projects/" + project + "/history"'])
        code = "\n".join(line.split("//")[0] for line in BLOCK.splitlines() if not line.lstrip().startswith(("//", "/*")))
        self.assertEqual([s for s in re.findall(r'"[^"\n]*"', code) if "?" in s or "=1" in s], [])      # no `fresh=1`, no `watch=1`, nothing added to what is asked
        for never in ("forget", "watchFor(", "read(true)", "listed", "floorsNext"):
            self.assertNotIn(never, code, never)                                 # the same on a fixed list and a floor of records
        self.assertIn("autoPlan();", function("stamp"))                         # every reading shown plans the next ask from it
        self.assertIn("autoWake(); read(true);", PAGE)                           # "Read again" carries on after a pause or a back-off

    def test_the_control_is_a_labelled_checkbox_beside_the_readings_time_with_its_words_in_text(self):
        # (0.139.0) the reading's time is the foot's quiet line; the control is in the account's small menu, under it
        header = PAGE[PAGE.index('<div id="railfoot">'):PAGE.index("</nav>")]
        self.assertIn('<span id="asof"></span> <span id="auto-note" role="status"></span> <button id="refresh" class="textbtn"', header)
        # (0.140.0) paused, or could not check: said on the reading's own line, beside "Read again", without opening the menu
        say = function("autoSay")
        # (0.142.0) in plain words: "Paused while you were away", "Could not check just now"; and there is no switch to see
        self.assertIn('seen = !state || !autoOn ? "" : AUTO_WHY[autoWhy] || (box.hidden ? "" : autoPaused ? AUTO_WHY.away : autoFailures ? "Could not check just now" : "")', say)
        self.assertIn('note.textContent = seen', say)
        self.assertIn("#acct-pop #auto, #acct-pop #auto[hidden] { display: none !important; }", PAGE)
        self.assertIn('>Refresh</button>', header)
        self.assertIn('<div id="acct-pop" hidden><span id="signout-place"></span><span id="auto" hidden><label for="auto-on"', header)
        self.assertIn('<input type="checkbox" id="auto-on" checked> Update by itself</label> <span id="auto-said" role="status"></span>', header)
        for words in ("paused: press “Refresh” to carry on", "could not check just now: trying again in ", "waits while the history is shown", '"while this tab is in front"'):
            self.assertIn(words, BLOCK)
        self.assertIn("#auto input { width: 16px; height: 16px; margin: 0; accent-color: var(--accent);", PAGE)
        self.assertIn("select:focus-visible, input:focus-visible { outline: 2px solid var(--accent);", PAGE)      # a visible focus, in every theme
        self.assertIn('[data-drawing="transit"] #auto label { min-height: 44px; }', PAGE)
        for rule in re.findall(r"[^{}]*data-theme[^{}]*\{", PAGE):
            self.assertNotIn("#auto", rule)                                      # a theme changes how it looks, never whether it is there
        self.assertNotIn("innerHTML", BLOCK)

    def test_a_decision_being_confirmed_marks_its_window_and_the_mark_goes_with_the_answer(self):
        drawer = function("drawer")
        self.assertIn('d.dataset.deciding = "1";', drawer)
        self.assertIn("delete d.dataset.deciding;", drawer)
        self.assertIn('wins().some(d => d.dataset.deciding)', BLOCK)
        self.assertIn('document.getElementById("auto").hidden = true;', function("hideFloor"))

    def test_a_floor_that_only_aged_is_drawn_again_in_place_with_no_motion_no_history_and_no_window_marked(self):
        aged = "\n".join(line.split("//")[0] for line in function("autoAged").splitlines())      # its code, not its comments
        self.assertIn("snap();", aged)
        self.assertNotIn("snap(true)", aged)
        for never in ("api(", "takeUp(", "stale", "wins(", "notice("):
            self.assertNotIn(never, aged, never)
        self.assertIn("keeping(", aged)                                         # held where it is on the screen

    def test_the_watch_after_a_decision_is_as_it_was(self):
        self.assertIn('let fresh = await api("projects/" + project + "/state?watch=1");', function("watchOn"))
        self.assertIn("watching = {what, shows, until: Date.now() + 12 * 60 * 1000};", function("watchFor"))
        self.assertIn("if (reading || autoBusy || watching || state.reading) return \"busy\";", BLOCK)      # and the two never ask at once


HARNESS = r"""
"use strict";
const realImmediate = setImmediate;
let now = Date.parse("2026-12-08T12:00:00Z"), timers = [], tid = 0, asked = [], said = [], drawn = 0, stamped = 0, signedIn = 0, looked = [];
Date.now = () => now; Math.random = () => 0.5;
globalThis.setTimeout = (f, ms) => { const t = {id: ++tid, at: now + Math.max(0, ms || 0), f}; timers.push(t); return t.id; };
globalThis.clearTimeout = id => { timers = timers.filter(t => t.id !== id); };
const flush = async () => { for (let i = 0; i < 6; i++) await new Promise(r => realImmediate(r)); };
async function advance(ms) {
  const end = now + ms;
  for (;;) { timers.sort((a, b) => a.at - b.at); const t = timers[0]; if (!t || t.at > end) break; timers.shift(); now = Math.max(now, t.at); t.f(); await flush(); }
  now = end;
}
const listeners = {}, els = {};
let writes = 0;
const fake = id => { const e = {id, hidden: ["notsetup", "signin", "nofloor", "looking"].includes(id), checked: true, scrollTop: 0, dataset: {}, contains: () => false, addEventListener(type, f) { (this.on = this.on || {})[type] = f; }, _text: ""};
  Object.defineProperty(e, "textContent", {get() { return this._text; }, set(v) { if (id === "auto-said") writes++; this._text = String(v); }}); return e; };
const document = {hidden: false, activeElement: null, body: {}, getElementById: id => els[id] || (els[id] = fake(id)), addEventListener(type, f) { (listeners[type] = listeners[type] || []).push(f); }};
let picked = "";
const window = {getSelection: () => ({toString: () => picked})};
let kept = given.kept || {}, keeps = given.keeps !== false;
const localStorage = {getItem(k) { if (!keeps) throw new Error("no"); return k in kept ? kept[k] : null; }, setItem(k, v) { if (!keeps) throw new Error("no"); kept[k] = String(v); }, removeItem(k) { if (!keeps) throw new Error("no"); delete kept[k]; }};
const plural = (n, one, many) => n + " " + (n === 1 ? one : many || one + "s");
const el = (tag, cls, text) => ({tag, cls, text});
let project = "example/shop", state = null, past = null, reading = false, watching = null, playing = false, at = null, me = {sign_in: true}, open = [];
let newer = null, tries = 0, lookBegan = 0;
const waitFor = i => 2000;
const wins = () => open;
let setUp = 0;
function notSetUp(guide) { setUp++; els["notsetup"].hidden = false; }
function notice(text, stop) { said.push(text); const n = {isConnected: true, text}; return text ? n : null; }
function stamp() { stamped++; autoPlan(); }
let retold = 0; function stampLine() { retold++; }
function takeUp(fresh, again) { drawn++; state = fresh; past = again; stamp(); }
let svg = null, running = 0, builds = 0, shownAges = [], snaps = [];
const drawingIs = name => false, partY = () => 0;
function keeping(still, draw) { draw(); }
function build() { builds++; shownAges.push(state.open && state.open[0] ? state.open[0].waited : null); }      // what the drawing would show
function snap(moving) { snaps.push(moving === true); }
function lookForNewer() { looked.push(now); }
function askToSignIn() { signedIn++; }
async function closedToMe() { return false; }
function leaveFloor() {}
// What the server answers: `answer(path)` -> a body, or throws as `api` does.
let answer = path => path.endsWith("/history") ? {steps: []} : {...state};
// "Has it changed?" (`version`): asked of the server first; counted apart (`checks`), so that `asked` is what it always
// was, the state and the history. Answered as the server would: the word of the reading it would hand out now, from
// `answer`, unless a test gives `answerVersion`.
let checks = [], answerVersion = null;
async function api(path) {
  if (path.endsWith("/version")) {
    checks.push(path);
    if (answerVersion) return answerVersion();
    const s = await answer(path.slice(0, -"/version".length) + "/state");
    return {version: s && (s.version || (s.as_of && "v" + s.as_of + "/" + (s.serial || ""))) || null, reading: !!(s && s.reading), failed: !!(s && s.reading_failed)};
  }
  asked.push(path); return answer(path);
}
const iso = ms => new Date(ms).toISOString().replace(/\.\d+Z$/, "Z");
const floor = (n, made) => ({as_of: iso(made), open: [{number: n}], accepted: [], closed: [], lines: null, github: {last_reading: {paid: 1}}, version: "v" + iso(made) + "/"});
const fails = (how) => () => { const e = new Error(how.error || "The server could not answer."); Object.assign(e, {signIn: false, gone: false, reading: false, notSetUp: false}, how); throw e; };      // as api() makes them for an answer that is not ok
const broken = (message) => () => { throw new TypeError(message); };      // the network, or an answer that was not JSON: api() adds nothing
const later = () => { let done; const p = new Promise(r => { done = r; }); return [p, done]; };
const show = fresh => { state = fresh; stamp(); };
const fire = type => { for (const f of listeners[type] || []) f({}); };
const minutes = ms => Math.round(ms / 60000);
"""


def run_node(driver, given=None):
    script = HARNESS + BLOCK + "\n(async () => {\n" + driver + "\n})().catch(e => { console.error(e && e.stack || e); process.exit(1); });"
    done = subprocess.run([NODE, "-e", "const given = " + json.dumps(given or {}) + ";\n" + script], capture_output=True, text=True, timeout=60)
    if done.returncode:
        raise AssertionError(done.stderr[-3000:])
    return json.loads(done.stdout)


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class Runs(unittest.TestCase):
    def test_it_asks_whether_anything_changed_and_asks_for_the_state_only_when_it_has(self):
        out = run_node("""
          show(floor(1, now));
          const shownBefore = state, before = stamped;
          await advance(10 * 60 * 1000);                                           // nothing newer on the server
          const quiet = {asked: asked.length, checks: checks.length, drawn, restamped: stamped - before, same: state === shownBefore};
          const made = now; answer = path => ({...floor(1, made)});                 // a newer reading of the same floor
          await advance(3 * 60 * 1000);
          console.log(JSON.stringify({quiet, asked, drawn, checks: checks.length, text: els["auto-said"].textContent, hidden: els["auto"].hidden}));
        """)
        self.assertEqual({k: v for k, v in out["quiet"].items() if k != "checks"}, {"asked": 0, "drawn": 0, "restamped": 0, "same": True})
        self.assertTrue(5 <= out["quiet"]["checks"] <= 9, out)                    # every half minute, then every two and a half with nobody at it
        self.assertEqual(out["asked"], ["projects/example/shop/state"])           # the newer reading, asked for once, plainly
        self.assertEqual(out["drawn"], 0)                                          # the same floor: nothing drawn again
        self.assertEqual((out["text"], out["hidden"]), ("while this tab is in front", False))

    def test_a_changed_floor_is_taken_up_with_its_history_and_a_new_time_alone_only_restamped(self):
        out = run_node("""
          show(floor(1, now));
          answer = path => path.endsWith("/history") ? {steps: [1]} : floor(2, now);
          await advance(60 * 1000);
          const first = {drawn, asked: asked.slice(), open: state.open};
          answer = path => floor(2, now);                                          // the same floor, a newer reading of it
          const before = stamped;
          await advance(6 * 60 * 1000);
          console.log(JSON.stringify({first, drawn, restamped: stamped - before, asked}));
        """)
        self.assertEqual(out["first"], {"drawn": 1, "asked": ["projects/example/shop/state", "projects/example/shop/history"], "open": [{"number": 2}]})
        self.assertEqual(out["drawn"], 1)                                          # nothing drawn again for the same floor
        self.assertGreaterEqual(out["restamped"], 1)                               # only the reading's time
        self.assertNotIn(True, ["?" in p for p in out["asked"]])

    def test_a_hidden_tab_asks_nothing_and_asks_at_once_when_shown_after_the_reading_has_lapsed(self):
        out = run_node("""
          show(floor(1, now));
          document.hidden = true; fire("visibilitychange");
          const pending = timers.length;
          await advance(3 * 60 * 60 * 1000);
          const whileHidden = asked.length - checks.length;
          document.hidden = false; fire("visibilitychange");
          await advance(3000);
          console.log(JSON.stringify({pending, whileHidden: whileHidden + checks.length, after: asked.length + checks.length}));
        """)
        self.assertEqual(out, {"pending": 0, "whileHidden": 1, "after": 1})      # (the one: asked at once on being shown, after the three hours)

    def test_shown_again_soon_it_keeps_to_its_own_half_minute(self):
        out = run_node("""
          show(floor(1, now));
          await advance(10 * 1000);
          document.hidden = true; fire("visibilitychange");
          await advance(10 * 1000);
          document.hidden = false; fire("visibilitychange");
          await advance(5 * 1000); const early = checks.length;
          await advance(10 * 1000);
          console.log(JSON.stringify({early, later: checks.length}));
        """)
        self.assertEqual(out, {"early": 0, "later": 1})

    def test_it_is_always_on_and_a_choice_kept_from_before_to_turn_it_off_is_let_go(self):
        # (0.142.0) there is no switch to see: a browser that kept "off" from an earlier version updates all the same
        remembered = run_node("""show(floor(1, now)); await advance(60 * 60 * 1000); console.log(JSON.stringify({asked: checks.length, on: autoOn, kept}));""", {"kept": {"factory.refresh": "off"}})
        self.assertGreaterEqual(remembered["asked"], 1)
        self.assertEqual((remembered["on"], remembered["kept"]), (True, {}))
        nothing = run_node("""show(floor(1, now)); await advance(40 * 1000); console.log(JSON.stringify({asked: checks.length, on: autoOn}));""", {"keeps": False})
        self.assertEqual(nothing, {"asked": 1, "on": True})                       # a browser that keeps nothing: on

    def test_it_backs_off_when_the_server_cannot_answer_and_comes_back_after_a_good_answer(self):
        for failing in ('fails({error: "GitHub could not be reached, or its answer could not be read."})',
                        'path => ({...state, as_of: state.as_of, reading: false, reading_failed: "GitHub\'s hourly allowance for your login is nearly used (12 of 5,000 requests left)."})'):
            out = run_node("""
              show(floor(1, now));
              answer = %s;
              const at = [];
              for (let i = 0; i < 5; i++) { const n = checks.length; const from = now; while (checks.length === n) await advance(10 * 1000); at.push(minutes(now - from)); }
              const text = els["auto-said"].textContent, kept = state.open, words = said.filter(Boolean);
              answer = path => ({...state});
              const n = asked.length; await advance(31 * 60 * 1000);
              const back = els["auto-said"].textContent, cleared = said[said.length - 1];
              const m = checks.length; const from = now; while (checks.length === m) await advance(10 * 1000);
              console.log(JSON.stringify({at, text, kept, words, back, cleared, drawn, next: minutes(now - from)}));
            """ % failing)
            self.assertEqual(out["at"][1:], [10, 20, 30, 30], out)                 # twice as long each time, up to half an hour
            self.assertEqual(out["text"], "could not check just now: trying again in 30 minutes")
            self.assertEqual((out["kept"], out["drawn"]), ([{"number": 1}], 0))     # what is shown is kept
            self.assertTrue(all(w.startswith("Could not check for a newer reading just now: ") for w in out["words"]), out["words"])
            self.assertEqual((out["back"], out["cleared"]), ("while this tab is in front", ""))
            self.assertLessEqual(out["next"], 3)                                    # and back to its own pace

    def test_it_never_asks_while_another_reading_or_the_watch_is_under_way_or_its_own_ask_is_unanswered(self):
        out = run_node("""
          show(floor(1, now));
          const counts = {};
          for (const [name, on, off] of [["reading", () => { reading = true; }, () => { reading = false; }], ["watching", () => { watching = {}; }, () => { watching = null; }],
                                          ["being read", () => { state = {...state, reading: true}; }, () => { state = {...state, reading: false}; }],
                                          ["history", () => { at = 3; }, () => { at = null; }], ["playing", () => { playing = true; }, () => { playing = false; }],
                                          ["deciding", () => { open = [{dataset: {deciding: "1"}}]; }, () => { open = []; }], ["selecting", () => { picked = "a title"; }, () => { picked = ""; }]]) {
            on(); const n = asked.length + checks.length; await advance(60 * 60 * 1000); counts[name] = asked.length + checks.length - n; off();
          }
          const was = checks.length; await advance(10 * 1000); const free = checks.length - was;
          answer = () => new Promise(() => {});                                    // an ask that is never answered
          const n = checks.length; await advance(3 * 60 * 60 * 1000);
          console.log(JSON.stringify({counts, free, unanswered: checks.length - n}));
        """)
        self.assertEqual(out["counts"], {"reading": 0, "watching": 0, "being read": 0, "history": 0, "playing": 0, "deciding": 0, "selecting": 0})
        self.assertEqual(out["free"], 1)                                            # and then it carries on by itself
        self.assertEqual(out["unanswered"], 1)

    def test_the_history_being_shown_is_said(self):
        out = run_node("""show(floor(1, now)); at = 2; autoSay(); const then = els["auto-said"].textContent; at = null; autoSay(); console.log(JSON.stringify([then, els["auto-said"].textContent]));""")
        self.assertEqual(out, ["waits while the history is shown", "while this tab is in front"])
        self.assertIn("autoSay();", function("words"))                          # said as soon as a step of the history is shown, and as soon as it is left

    def test_a_reading_being_made_is_left_to_the_pages_own_wait_and_ask_again(self):
        out = run_node("""
          show(floor(1, now));
          answer = path => ({...state, reading: true, progress: {stage: "changes"}});
          await advance(6 * 60 * 1000);
          const first = {asked: asked.length, reading: state.reading, looked: looked.length};
          state = {...state, reading: true};                                        // lookForNewer has it, and has not landed yet
          await advance(60 * 60 * 1000);
          answer = fails({reading: true, error: "This project is being read from GitHub for the first time here."});
          state = {...state, reading: false}; stamp();
          await advance(6 * 60 * 1000);
          console.log(JSON.stringify({first, asked: asked.length, looked: looked.length}));
        """)
        self.assertEqual(out["first"], {"asked": 1, "reading": True, "looked": 1})
        self.assertEqual((out["asked"], out["looked"]), (1, 2))                   # (the second said so to "has it changed?" itself)

    def test_signed_out_or_the_floor_gone_it_stops_and_the_pages_own_handling_applies(self):
        out = run_node("""
          show(floor(1, now));
          answer = fails({signIn: true, error: "Sign in with GitHub first."});
          await advance(6 * 60 * 1000);
          const n = checks.length; await advance(5 * 60 * 60 * 1000);
          const signed = {asked: checks.length - n, signedIn};
          autoWake(); answer = fails({gone: true, error: "This server does not answer for that project."}); stamp();
          await advance(6 * 60 * 1000);
          const m = checks.length; await advance(5 * 60 * 60 * 1000);
          console.log(JSON.stringify({signed, gone: checks.length - m, said: said[said.length - 1], text: els["auto-said"].textContent}));
        """)
        self.assertEqual(out["signed"], {"asked": 0, "signedIn": 1})
        self.assertEqual(out["gone"], 0)
        self.assertEqual(out["said"], "This server does not answer for that project.")
        self.assertEqual(out["text"], "paused: press “Refresh” to carry on")

    def test_after_eight_hours_with_nobody_at_it_it_stops_until_read_again_and_a_person_keeps_it_going(self):
        out = run_node("""
          show(floor(1, now));
          answer = path => path.endsWith("/history") ? {steps: []} : floor(1, now);
          await advance(7.9 * 60 * 60 * 1000); const going = asked.length;
          await advance(10 * 60 * 1000); const text = els["auto-said"].textContent;
          const n = asked.length; await advance(24 * 60 * 60 * 1000); const asleep = asked.length - n + 0 * checks.length;
          autoWake(); stamp(); await advance(5 * 60 * 1000); const woken = asked.length - n;
          for (let h = 0; h < 12; h++) { fire("pointermove"); await advance(60 * 60 * 1000); }
          console.log(JSON.stringify({going, text, asleep, woken, still: els["auto-said"].textContent}));
        """)
        self.assertGreater(out["going"], 150)                                       # a newer reading at every "has it changed?": about one every two and a half minutes with nobody at it
        self.assertLessEqual(out["going"], 8 * 60 * 60 // 120)
        self.assertEqual((out["text"], out["asleep"]), ("paused: press “Refresh” to carry on", 0))
        self.assertGreaterEqual(out["woken"], 1)
        self.assertEqual(out["still"], "while this tab is in front")              # somebody about: it goes on

    def test_paused_while_you_were_away_is_said_only_when_that_is_why(self):
        # (0.142.0, review) a floor no longer open to you, a project no longer set up, a sign-in ended: each said as itself
        out = run_node("""
          const note = () => els["auto-note"].textContent, notes = {};
          show(floor(1, now)); answer = path => path.endsWith("/history") ? {steps: []} : floor(1, now);
          await advance(8.2 * 60 * 60 * 1000); notes.away = note();
          autoWake(); stamp(); notes.woken = note();
          answer = fails({signIn: true, error: "Sign in with GitHub first."}); await advance(6 * 60 * 1000); notes.signin = note();
          autoWake(); answer = fails({gone: true, error: "This server does not answer for that project."}); stamp(); await advance(6 * 60 * 1000); notes.gone = note();
          autoWake(); answer = fails({notSetUp: true, guide: "https://openfactoryfloor.org/SETUP", error: "No factory.yml"}); stamp(); await advance(6 * 60 * 1000); notes.notsetup = note();
          els["notsetup"].hidden = true; autoWake(); answer = fails({error: "GitHub could not be reached."}); stamp(); await advance(6 * 60 * 1000); notes.failed = note();
          console.log(JSON.stringify(notes));
        """)
        self.assertEqual(out, {"away": "Paused while you were away", "woken": "", "signin": "Your sign-in has ended",
                               "gone": "This floor is no longer open to you", "notsetup": "This project is no longer set up",
                               "failed": "Could not check just now"})

    def test_numbered_readings_of_an_unchanged_floor_change_only_the_time(self):
        out = run_node("""
          let n = 0;
          const numbered = () => ({...floor(1, now), serial: ++n, github: {last_reading: {paid: n}}, open: [{number: 1, waited: n + " min", since: "2026-12-08T11:00:00Z"}]});
          show(numbered());
          answer = path => path.endsWith("/history") ? {steps: []} : numbered();
          answerVersion = () => ({version: "newer at " + now});                    // a newer reading at every "has it changed?"
          const before = stamped, firstWrites = writes; open = [{dataset: {}, isConnected: true, querySelector: () => null, marked: 0}];
          const heldPast = past = {steps: ["kept"]};
          await advance(60 * 60 * 1000);
          console.log(JSON.stringify({drawn, history: asked.filter(p => p.endsWith("/history")).length, asks: asked.length, restamped: stamped - before, serial: state.serial, waited: state.open[0].waited,
            builds, shownAges, moved: snaps.some(Boolean), statusWrites: writes - firstWrites, samePast: past === heldPast}));
        """)
        self.assertEqual((out["drawn"], out["history"], out["samePast"]), (0, 0, True))      # not taken up as a change, the history not asked for and the one held kept
        self.assertEqual(out["builds"], out["asks"])                               # drawn again in place at each newer reading,
        self.assertEqual(out["shownAges"], [f"{n + 2} min" for n in range(out["asks"])])      # showing the newer ages each time
        self.assertEqual((out["moved"], out["statusWrites"]), (False, 0))          # with nothing riding, and the status not said again
        self.assertTrue(20 <= out["asks"] <= 36, out)                              # one at every "has it changed?": half a minute, then two and a half with nobody at it
        self.assertGreaterEqual(out["restamped"], out["asks"])                     # each time, only "as of" (and what it cost) is said again
        self.assertEqual(out["serial"], out["asks"] + 1)                           # the newest reading is the one kept, ages and all
        self.assertEqual(out["waited"], f"{out['asks'] + 1} min")

    def test_the_status_is_written_only_when_its_words_change(self):
        out = run_node("""
          show(floor(1, now)); const first = writes;
          for (let i = 0; i < 20; i++) stamp();
          const stamped20 = writes - first;
          at = 2; for (let i = 0; i < 10; i++) autoSay(); const history = writes - first;
          at = null; autoSay();
          console.log(JSON.stringify({first, stamped20, history, last: writes - first}));
        """)
        self.assertEqual(out, {"first": 1, "stamped20": 0, "history": 1, "last": 2})

    def test_not_set_up_shows_the_pages_card_and_nothing_is_asked_behind_it_or_signed_out_or_with_no_floor(self):
        out = run_node("""
          show(floor(1, now));
          answer = fails({notSetUp: true, guide: "https://openfactoryfloor.org/SETUP", error: "No factory.yml on the default branch: this project is not set up yet."});
          await advance(6 * 60 * 1000);
          const card = {setUp, asked: asked.length + checks.length, pending: timers.length, hidden: els["auto"].hidden, said: said.filter(Boolean)};
          await advance(5 * 60 * 60 * 1000);
          card.later = asked.length + checks.length;
          const ways = {};
          for (const id of ["notsetup", "signin", "nofloor", "looking"]) {        // a timer planned before the page turned to one of these never asks
            for (const other of ["notsetup", "signin", "nofloor", "looking"]) els[other].hidden = true;
            answer = path => ({...state}); autoWake(); show({...floor(1, now - 10 * 60 * 1000)}); const n = asked.length + checks.length; const planned = timers.length;
            els[id].hidden = false; await advance(60 * 60 * 1000);
            ways[id] = {planned, asked: asked.length + checks.length - n, hidden: els["auto"].hidden};
          }
          console.log(JSON.stringify({card, ways}));
        """)
        self.assertEqual(out["card"], {"setUp": 1, "asked": 1, "pending": 0, "hidden": True, "said": [], "later": 1})      # (asked: "has it changed?", which said so)
        for id_, way in out["ways"].items():
            self.assertEqual(way, {"planned": 1, "asked": 0, "hidden": True}, id_)

    def test_a_failure_the_server_did_not_word_is_said_in_the_pages_words_and_every_reason_ends_its_sentence(self):
        out = run_node("""
          show(floor(1, now));
          const got = [];
          for (const how of [broken("Failed to fetch"), broken("JSON.parse: unexpected character at line 1 column 1"), fails({error: "This floor cannot answer just now"}), fails({error: "GitHub could not be reached."})]) {
            answer = how; autoFailures = 0; autoLast = 0; autoGot = 0; state = floor(1, now - 10 * 60 * 1000); autoPlan(); const n = said.length; await advance(3000); got.push(said[said.length - 1]);
          }
          console.log(JSON.stringify(got));
        """)
        self.assertEqual(out[0], "Could not check for a newer reading just now: The server could not be reached, or its answer could not be read. What is shown is kept, and it is asked again in 10 minutes.")
        self.assertEqual(out[1], out[0])                                           # never the browser's parser message
        self.assertEqual(out[2], "Could not check for a newer reading just now: This floor cannot answer just now. What is shown is kept, and it is asked again in 10 minutes.")
        self.assertEqual(out[3], "Could not check for a newer reading just now: GitHub could not be reached. What is shown is kept, and it is asked again in 10 minutes.")

    def test_a_newer_kept_reading_beside_a_failure_is_taken_up_and_the_failure_still_said(self):
        out = run_node("""
          show(floor(1, now - 6 * 60 * 1000));
          answer = path => path.endsWith("/history") ? {steps: [1]} : {...floor(2, now), reading: false, reading_failed: "GitHub's hourly allowance for your login is nearly used."};
          await advance(6 * 60 * 1000);
          console.log(JSON.stringify({drawn, open: state.open, text: els["auto-said"].textContent, said: said[said.length - 1]}));
        """)
        self.assertEqual((out["drawn"], out["open"]), (1, [{"number": 2}]))
        self.assertEqual(out["text"], "could not check just now: trying again in 10 minutes")
        self.assertIn("hourly allowance", out["said"])

    def test_never_sooner_than_its_half_minute_after_the_last_ask_whatever_the_answers_say(self):
        out = run_node("""
          show(floor(1, now));
          await advance(29 * 1000); const early = checks.length;
          await advance(10 * 1000); const first = checks.length;
          console.log(JSON.stringify({early, first}));
        """)
        self.assertEqual(out, {"early": 0, "first": 1})
        gap = run_node("""
          show(floor(1, now));
          answer = path => path.endsWith("/history") ? {steps: []} : {...floor(1, now)};      // a newer reading every time
          const times = [];
          for (let i = 0; i < 6; i++) { const n = asked.length; while (asked.length === n) await advance(1000); times.push(now); }
          console.log(JSON.stringify(times.slice(1).map((t, i) => (t - times[i]) / 1000)));
        """)
        self.assertTrue(all(g >= 30 for g in gap), gap)

    def test_an_answer_that_comes_after_read_again_has_shown_a_newer_floor_is_dropped(self):
        out = run_node("""
          show(floor(1, now));
          const [slow, answerIt] = later();
          answer = path => path.endsWith("/history") ? {steps: []} : slow;
          await advance(6 * 60 * 1000);                                             // the ask by itself is out, and slow
          reading = true; state = floor(9, now); reading = false; stamp();           // "Read again" meanwhile shows a newer floor
          answerIt(floor(5, now - 1000)); await flush(); await advance(1000);
          console.log(JSON.stringify({open: state.open, drawn, history: asked.filter(p => p.endsWith("/history")).length}));
        """)
        self.assertEqual(out, {"open": [{"number": 9}], "drawn": 0, "history": 0})


# ── Is it the same floor? The page's own comparison, given real readings from each kind of server. ──
SAME = PAGE[PAGE.index("const AUTO_FLOOR = "):PAGE.index("\n}\n", PAGE.index("function autoSame(")) + 3]
FLOOR = json.loads(re.search(r"const AUTO_FLOOR = (\[[^\]]*\]);", PAGE).group(1))
READING = json.loads(re.search(r"const AUTO_READING = (\[[^\]]*\]);", PAGE).group(1))


def same_as_page(pairs):
    """The page's autoSame for each (shown, fresh): "same", "aged" or "changed"."""
    script = SAME + "\nconst pairs = JSON.parse(require('fs').readFileSync(0, 'utf8'));\nconsole.log(JSON.stringify(pairs.map(([a, b]) => autoSame(b, a))));"
    done = subprocess.run([NODE, "-e", script], input=json.dumps(pairs), capture_output=True, text=True, timeout=60)
    if done.returncode:
        raise AssertionError(done.stderr[-2000:])
    return json.loads(done.stdout)


def real_gather(world, clock):
    """status.gather itself, over a made-up GitHub with open, passed and merged changes, at the clock's time."""
    import test_events
    import test_status
    real = GATHER
    prs = [test_events.pull(number=12, title="Change 12"), test_events.pull(number=13, title="Change 13"),
           {**test_events.pull(14, state="closed", merged_at="2026-01-15T10:10:00Z", closed_at="2026-01-15T10:10:00Z"), "created_at": "2026-01-15T10:00:00Z"}]

    def gather(gh, cfg, days, keep_events=True, remembered=None, **more):
        hub = test_status.Hub(world.get("prs", prs), statuses={test_events.A: [test_events.status("2026-01-15T12:20:00Z", "pending", test_status.WAIT)]})
        now = datetime.datetime.fromtimestamp(clock(), datetime.timezone.utc)
        return real(hub, PARSE(test_events.RULES), days, now, keep_events=keep_events, **more)
    return gather


T0 = datetime.datetime(2026, 1, 16, 12, 0, tzinfo=datetime.timezone.utc).timestamp()


STAMP = r"""
"use strict";
let now = Date.parse("2026-12-08T12:00:00Z"), timers = [], tid = 0, asked = 0;
Date.now = () => now;
const RealDate = Date;
globalThis.setTimeout = (f, ms) => { timers.push({id: ++tid, at: now + ms, f}); return tid; };
globalThis.fetch = () => { asked++; };
function advance(ms) { const end = now + ms; for (;;) { timers.sort((a, b) => a.at - b.at); const t = timers[0]; if (!t || t.at > end) break; timers.shift(); now = t.at; t.f(); } now = end; }
const text = n => n == null ? "" : typeof n === "string" ? n : (n.text || "") + (n.kids || []).map(text).join("");
const fake = () => ({_t: "", kids: [], writes: 0, classList: {remove() {}}, querySelector: () => null, querySelectorAll: () => [],
  set textContent(v) { this._t = String(v); this.writes++; }, get textContent() { return this._t; }, replaceChildren(...k) { this.kids = k; this.writes++; }});
const els = {}, document = {getElementById: id => els[id] || (els[id] = fake())};
const plural = (n, one) => n + " " + (n === 1 ? one : one + "s");
const el = (tag, cls, t) => ({text: t || ""}), add = (n, ...k) => (n.kids = k.filter(Boolean), n);
let roomKept = null, state = null;
const inRoom = () => { throw new Error("not reached"); }, farWords = () => [];
"""


class Stamped(unittest.TestCase):
    """(0.142.0, review) The line says how long ago the reading shown was made, and stays true as time goes by."""

    def test_the_line_says_how_long_ago_and_is_said_again_as_the_clock_moves_with_nothing_asked(self):
        if not NODE:
            self.skipTest("node is not installed")
        code = "\n".join(function(n) for n in ("updatedWords", "readingAt", "stampLine"))
        start = PAGE.index("function retell() {")
        code += "\nlet stampSaid = null;\n" + "\n".join(PAGE[start:].split("\n")[:2])      # the page's own timer: retell, and its first planning
        driver = r"""
          state = {as_of: new RealDate(now).toISOString()}; stampLine(true);
          const line = () => [text(els["asof"].kids[0]), els["where-asof"].textContent], seen = {};
          seen.at0 = line(); advance(59 * 1000); seen.at59s = line();
          advance(2 * 60 * 1000 + 1000); seen.at3m = line(); const writes = els["asof"].writes; advance(50 * 1000); seen.quiet = els["asof"].writes - writes;
          advance(57 * 60 * 1000); seen.at1h = line(); advance(60 * 60 * 1000); seen.at2h = line();
          advance(22 * 60 * 60 * 1000); seen.at1d = line();
          state = {...state, gaveUp: true}; stampLine(true); seen.gaveUp = line();
          console.log(JSON.stringify({seen, asked, made: new RealDate(Date.parse("2026-12-08T12:00:00Z")).toLocaleDateString([], {weekday: "short", day: "numeric", month: "short"})
            + " " + new RealDate(Date.parse("2026-12-08T12:00:00Z")).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"})}));
        """
        done = subprocess.run([NODE, "-e", STAMP + code + "\n" + driver], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        out = json.loads(done.stdout)
        seen = out["seen"]
        self.assertEqual(seen["at0"], ["Updated just now"] * 2)
        self.assertEqual(seen["at59s"], ["Updated just now"] * 2)
        self.assertEqual(seen["at3m"], ["Updated 3 minutes ago"] * 2)
        self.assertEqual(seen["quiet"], 0)                                     # the same words are not written again
        self.assertEqual(seen["at1h"], ["Updated 1 hour ago"] * 2)
        self.assertEqual(seen["at2h"], ["Updated 2 hours ago"] * 2)
        self.assertEqual(seen["at1d"], ["Updated " + out["made"]] * 2)          # a day old: its day and clock time
        self.assertEqual(seen["gaveUp"][0], "Updated " + out["made"] + " · no newer reading came · Refresh to try again")
        self.assertEqual(out["asked"], 0)                                      # nothing asked of anything to say it


    def test_the_wording_timer_never_asks_the_server_or_github_anything(self):
        # (0.143.0, review of #224) the one timer that ticks: it rewrites the foot from the clock, and nothing else
        if not NODE:
            self.skipTest("node is not installed")
        start = PAGE.index("function retell() {")
        timer = "\n".join(PAGE[start:].split("\n")[:2])
        for never in ("api(", "fetch(", "read(", "autoAsk", "XMLHttpRequest", "sendBeacon"):
            self.assertNotIn(never, timer, never)
        code = "\n".join(function(n) for n in ("updatedWords", "readingAt", "stampLine")) + "\nlet stampSaid = null;\n" + timer
        driver = r"""
          let apiAsked = 0; globalThis.api = () => { apiAsked++; };
          state = {as_of: new RealDate(now).toISOString()}; stampLine(true);
          for (let i = 0; i < 2 * 60 * 24; i++) advance(30 * 1000);        // a day of half minutes
          console.log(JSON.stringify({asked, apiAsked, planned: timers.length, said: text(els["asof"].kids[0])}));
        """
        done = subprocess.run([NODE, "-e", STAMP + code + "\n" + driver], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        out = json.loads(done.stdout)
        self.assertEqual((out["asked"], out["apiAsked"]), (0, 0))         # neither the server nor GitHub, in a day of ticks
        self.assertEqual(out["planned"], 1)                                 # each rewrite plans only the next
        self.assertTrue(out["said"].startswith("Updated "))


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class SameFloor(unittest.TestCase):
    def test_every_key_a_state_answer_carries_is_named_as_the_floors_or_the_readings(self):
        self.assertEqual(set(FLOOR) & set(READING), set())
        import test_app
        now, left = [T0], []
        with mock.patch.object(app.status, "gather", real_gather({}, lambda: now[0])):
            projects = app.Projects({SHOP: "t"}, clock=lambda: now[0], hub=test_app.Hub, start=lambda work: work())
            first = app.answer(projects, f"/api/v1/projects/{SHOP}/state", {})[1]
            now[0] += app.KEPT_SECONDS + 60
            aged = app.answer(projects, f"/api/v1/projects/{SHOP}/state", {})[1]      # handed out marked `reading`, read behind it
            second = app.answer(projects, f"/api/v1/projects/{SHOP}/state", {})[1]
        for one in (first, aged, second):
            self.assertLessEqual(set(one), set(FLOOR) | set(READING), set(one) - set(FLOOR) - set(READING))      # a key in neither list: name it in the page
        self.assertNotEqual(first["as_of"], second["as_of"])
        self.assertNotEqual(first["open"][0]["waited"], second["open"][0]["waited"])      # the floor is the same; how long ago is not
        self.assertNotIn("changed", same_as_page([[first, aged], [aged, second], [first, second]]))

    def test_in_process_two_readings_of_an_unchanged_floor_are_the_same_floor(self):
        import test_app
        now = [T0]
        world = {}
        with mock.patch.object(app.status, "gather", real_gather(world, lambda: now[0])):
            projects = app.Projects({SHOP: "t"}, clock=lambda: now[0], hub=test_app.Hub, start=lambda work: work())
            readings = []
            for _ in range(3):
                app.answer(projects, f"/api/v1/projects/{SHOP}/state", {})
                readings.append(app.answer(projects, f"/api/v1/projects/{SHOP}/state", {})[1])
                now[0] += app.KEPT_SECONDS + 1
            # and the reverse: each kind of real change is a change
            import test_events
            world["prs"] = [test_events.pull(number=12, title="Change 12"), test_events.pull(number=13, title="Change 13"), test_events.pull(number=15, title="Change 15"),
                            {**test_events.pull(14, state="closed", merged_at="2026-01-15T10:10:00Z", closed_at="2026-01-15T10:10:00Z"), "created_at": "2026-01-15T10:00:00Z"}]
            app.answer(projects, f"/api/v1/projects/{SHOP}/state", {})
            opened = app.answer(projects, f"/api/v1/projects/{SHOP}/state", {})[1]
        self.assertEqual(len({r["as_of"] for r in readings}), 3)
        self.assertEqual(same_as_page([[readings[0], readings[1]], [readings[1], readings[2]], [readings[2], opened]]), ["aged", "same", "changed"])      # the second pair: read within the same minute of "waiting" words
        shown = readings[2]

        def changed(how):
            fresh = json.loads(json.dumps(shown))
            how(fresh)
            return [shown, fresh]
        moved = lambda r: r["open"][0].update(stands="ready")                       # noqa: E731  a change moves station
        held = lambda r: r.update(lines=[{"line": "api", "now": {"what": "held", "ago": "1 min", "carries": [12]}, "last_released": None, "stopped_by": []}])      # noqa: E731  a hold appears
        counted = lambda r: r["summary"].update(accepted=r["summary"]["accepted"] + 1)      # noqa: E731  a count changes
        hoppers = lambda r: r.update(hoppers={"hoppers": [{"id": "bugs", "waiting": [{"number": 7, "title": "x", "waited": "2 hours"}]}], "bin": None})      # noqa: E731  a hopper's count
        verdicts = same_as_page([changed(moved), changed(held), changed(counted), changed(hoppers)])
        self.assertEqual(verdicts, ["changed"] * 4)
        with_line = json.loads(json.dumps(shown)); with_line["lines"] = [{"line": "api", "now": None, "released": 1, "last_released": {"ago": "3 hours", "carries": [14]}, "stopped_by": []}]
        released = json.loads(json.dumps(with_line)); released["lines"][0].update(released=2, last_released={"ago": "1 min", "carries": [15]})
        aged_line = json.loads(json.dumps(with_line)); aged_line["lines"][0]["last_released"]["ago"] = "4 hours"
        bumped = json.loads(json.dumps(shown)); bumped["serial"] = 99; bumped["github"] = {"last_reading": {"paid": 9}}; bumped["progress"] = {"stage": "lines"}
        self.assertEqual(same_as_page([[with_line, released], [with_line, aged_line], [shown, bumped]]), ["changed", "aged", "same"])      # a release line changes; only its "ago" is not a change; a new number is not


try:
    from test_shared_rooms import Rooms as _Rooms
except ImportError:                                                                 # pragma: no cover
    _Rooms = None

if _Rooms is not None and NODE:
    class SameFloorShared(_Rooms):
        def test_on_copies_sharing_a_store_numbered_readings_of_an_unchanged_floor_are_the_same_floor(self):
            gather = real_gather({}, lambda: self.world.now[0])
            with mock.patch.object(app.status, "gather", lambda gh, cfg, days, keep_events=True, remembered=None, **more: (self.world.read.append(gh.token), gather(gh, cfg, days, keep_events, remembered, **more))[1]):
                answers = [self.a.ask(self.ann, "state")[1]]
                for one, who in ((self.b, self.bob), (self.a, self.ann)):
                    self.world.later(app.QUIET_SECONDS + 60)       # (a project where nothing has happened for a day is read again after a quarter of an hour: app.kept_for)
                    self.a.runs = self.b.runs = "nobody"
                    one.ask(who, "state")
                    self.b.signins.run_jobs()
                    answers.append(one.ask(who, "state")[1])
            self.assertEqual(len({a["serial"] for a in answers}), 3)              # every reading numbered afresh by the store
            for one in answers:
                self.assertLessEqual(set(one), set(FLOOR) | set(READING), set(one) - set(FLOOR) - set(READING))
            self.assertNotIn("changed", same_as_page([[answers[0], answers[1]], [answers[1], answers[2]], [answers[0], answers[2]]]))      # numbered afresh, the same floor


class Server(unittest.TestCase):
    """However often one person's tabs ask within the five minutes, GitHub is read once; after them, once more."""

    def test_in_process(self):
        import test_app
        read = []

        def gather(gh, cfg, days, keep_events=True, remembered=None):
            read.append(1)
            return {"repository": SHOP, "as_of": f"2026-01-16T12:{len(read):02d}:00Z", "days": 7, "rules": "r", "open": [], "accepted": [], "closed": [], "lines": None}
        now, left = [0.0], []
        with mock.patch.object(app.status, "gather", gather):
            projects = app.Projects({SHOP: "t"}, clock=lambda: now[0], hub=test_app.Hub, start=left.append)
            for _ in range(10):                                                     # ten tabs, each asking as it opens
                code, said = app.answer(projects, f"/api/v1/projects/{SHOP}/state", {})
                self.assertEqual(code, 200)
            now[0] += app.KEPT_SECONDS - 1
            for _ in range(10):
                app.answer(projects, f"/api/v1/projects/{SHOP}/state", {})
            self.assertEqual((len(read), left), (1, []))
            now[0] += 2                                                             # lapsed: the tabs ask, over a minute
            answers = []
            for _ in range(10):
                answers.append(app.answer(projects, f"/api/v1/projects/{SHOP}/state", {})[1])
                now[0] += 6
            self.assertEqual(len(left), 1)                                          # one reading behind the scenes for all of them
            self.assertTrue(all(a["reading"] for a in answers))
            left.pop()()
            said = app.answer(projects, f"/api/v1/projects/{SHOP}/state", {})[1]
            self.assertEqual((len(read), said["as_of"], said.get("reading")), (2, "2026-01-16T12:02:00Z", None))


try:
    from test_shared_rooms import Rooms
except ImportError:                                                                 # pragma: no cover
    Rooms = None

if Rooms is not None:
    class SharedStore(Rooms):
        def test_on_copies_sharing_a_store(self):
            self.a.ask(self.ann, "state")
            for one, who in ((self.a, self.ann), (self.b, self.ann), (self.b, self.bob)) * 4:
                self.assertEqual(one.ask(who, "state")[0], 200)
            self.assertEqual(len(self.world.read), 1)
            self.world.later(app.KEPT_SECONDS + 1)
            self.a.runs = self.b.runs = "nobody"
            for one, who in ((self.a, self.ann), (self.b, self.ann), (self.a, self.bob)) * 4:      # Ann's tabs and Bob's, through either copy
                self.assertTrue(one.ask(who, "state")[1]["reading"])
            self.assertEqual(list(self.world.room()["jobs"]), ["reading"])        # one job, left by the first to ask
            self.assertEqual(sorted([self.a.signins.run_jobs(), self.b.signins.run_jobs()]), [0, 1])
            self.assertEqual(len(self.world.read), 2)
            self.assertFalse(self.b.ask(self.bob, "state")[1].get("reading"))


try:
    import test_on_lambda
except ImportError:                                                                 # pragma: no cover
    test_on_lambda = None

if test_on_lambda is not None:
    class OnLambda(test_on_lambda.OnLambda):
        def test_on_lambda_one_job_and_one_run_asked_for(self):
            mine = self.world.sign_in(self.copy)
            self.get("state", mine)
            self.copy(test_on_lambda.on_lambda.JOBS)
            asked, read = self.world.api.asked, len(self.world.read)
            for _ in range(12):                                                    # open tabs asking within the five minutes
                self.later(20)
                self.assertEqual(self.get("state", mine)[0], 200)
            self.assertEqual((self.world.api.asked, len(self.world.read)), (asked, read))
            self.later(app.KEPT_SECONDS)
            for _ in range(6):                                                     # lapsed: the tabs ask, a few seconds apart
                status, said, _, _ = self.get("state", mine)
                self.assertEqual((status, said["reading"]), (200, True))
                self.later(2)
            self.assertEqual(self.world.api.asked, asked + 1)                      # one run asked for
            self.assertEqual(self.copy(test_on_lambda.on_lambda.JOBS), {"factory": "jobs", "done": 1})
            self.assertEqual(len(self.world.read), read + 1)


if __name__ == "__main__":
    unittest.main()
