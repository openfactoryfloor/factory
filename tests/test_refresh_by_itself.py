"""The floor reads again by itself while its tab is in front (docs/APP.md, "GitHub's hourly allowance").

- By reading the page: the constants, the control and its words, where the next ask is planned from.
- By running the page's own "reading again by itself" part under Node (where there is a `node`: GitHub's runners have
  one), with the clock, the timers, the server's answers and the document made up: when it asks and what, that it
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

from factory import app  # noqa: E402

PAGE = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
NODE = shutil.which("node")
SHOP = "example/shop"
BLOCK = PAGE[PAGE.index("/* ── reading again by itself"):PAGE.index("// The line is laid out to the width there is")]


def function(name):
    found = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", PAGE, re.M)
    return PAGE[found.start():PAGE.index("\n}\n", found.start()) + 2]


class Page(unittest.TestCase):
    def test_it_asks_a_little_after_the_servers_five_minutes_and_backs_off_to_half_an_hour(self):
        self.assertIn("const AUTO_EVERY = 5 * 60 * 1000;", BLOCK)
        self.assertEqual(app.KEPT_SECONDS * 1000, 5 * 60 * 1000)                 # the server's own five minutes
        self.assertIn("const AUTO_SPREAD = [15 * 1000, 60 * 1000];", BLOCK)
        self.assertIn("const AUTO_SOONEST = 60 * 1000;", BLOCK)
        self.assertIn("const AUTO_MOST = 30 * 60 * 1000;", BLOCK)
        self.assertIn("const AUTO_IDLE = 8 * 60 * 60 * 1000;", BLOCK)
        self.assertIn('const AUTO_KEY = "factory.refresh";', BLOCK)
        self.assertNotIn("setInterval", PAGE)                                    # nothing ticks: each ask plans the next

    def test_it_asks_plainly_and_only_for_the_state_and_the_history(self):
        asked = re.findall(r'api\(([^)]*)\)', BLOCK)
        self.assertEqual(asked, ['"projects/" + project + "/state"', '"projects/" + project + "/history"'])
        code = "\n".join(line.split("//")[0] for line in BLOCK.splitlines() if not line.lstrip().startswith(("//", "/*")))
        self.assertEqual([s for s in re.findall(r'"[^"\n]*"', code) if "?" in s or "=1" in s], [])      # no `fresh=1`, no `watch=1`, nothing added to what is asked
        for never in ("forget", "watchFor(", "read(true)", "listed", "floorsNext"):
            self.assertNotIn(never, code, never)                                 # the same on a fixed list and a floor of records
        self.assertIn("autoPlan();", function("stamp"))                         # every reading shown plans the next ask from it
        self.assertIn("autoWake(); read(true);", PAGE)                           # "Read again" carries on after a pause or a back-off

    def test_the_control_is_a_labelled_checkbox_beside_the_readings_time_with_its_words_in_text(self):
        header = PAGE[PAGE.index("<header>"):PAGE.index("</header>")]
        self.assertIn('<span id="asof"></span><span id="auto" hidden><label for="auto-on"', header)
        self.assertIn('<input type="checkbox" id="auto-on" checked> Update by itself</label> <span id="auto-said" role="status"></span>', header)
        for words in ("paused: press “Read again” to carry on", "could not check just now: trying again in ", "waits while the history is shown", '"every " + minutes(AUTO_EVERY)'):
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
const fake = id => ({id, hidden: false, textContent: "", checked: true, scrollTop: 0, dataset: {}, contains: () => false, addEventListener(type, f) { (this.on = this.on || {})[type] = f; }});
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
function notice(text, stop) { said.push(text); const n = {isConnected: true, text}; return text ? n : null; }
function stamp() { stamped++; autoPlan(); }
function takeUp(fresh, again) { drawn++; state = fresh; past = again; stamp(); }
function lookForNewer() { looked.push(now); }
function askToSignIn() { signedIn++; }
async function closedToMe() { return false; }
function leaveFloor() {}
// What the server answers: `answer(path)` -> a body, or throws as `api` does.
let answer = path => path.endsWith("/history") ? {steps: []} : {...state};
async function api(path) { asked.push(path); return answer(path); }
const iso = ms => new Date(ms).toISOString().replace(/\.\d+Z$/, "Z");
const floor = (n, made) => ({as_of: iso(made), open: [{number: n}], accepted: [], closed: [], lines: null, github: {last_reading: {paid: 1}}});
const fails = (how) => () => { const e = new Error(how.error || "The server could not answer."); Object.assign(e, how); throw e; };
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
    def test_it_asks_plainly_a_little_after_the_reading_lapses_and_a_reading_unchanged_changes_nothing(self):
        out = run_node("""
          show(floor(1, now));
          const plan = [];
          await advance(5 * 60 * 1000); plan.push(asked.length);                    // not before the five minutes are up
          await advance(40 * 1000); plan.push(asked.length);                        // 15 to 60 seconds after: here 37.5
          const before = stamped;
          answer = path => ({...state});                                          // the same reading: nothing changes, not even the time
          const shownBefore = state;
          await advance(10 * 60 * 1000);
          console.log(JSON.stringify({plan, asked, drawn, restamped: stamped - before, same: state === shownBefore, text: els["auto-said"].textContent, hidden: els["auto"].hidden}));
        """)
        self.assertEqual(out["plan"], [0, 1])
        self.assertTrue(all(p == "projects/example/shop/state" for p in out["asked"]), out["asked"])
        self.assertEqual((out["drawn"], out["restamped"], out["same"]), (0, 0, True))
        self.assertLessEqual(len(out["asked"]), 1 + 10 * 60 // 97 + 1)            # the same reading back: asked again no sooner than a minute and a little after
        self.assertEqual((out["text"], out["hidden"]), ("every 5 minutes", False))

    def test_a_changed_floor_is_taken_up_with_its_history_and_a_new_time_alone_only_restamped(self):
        out = run_node("""
          show(floor(1, now));
          answer = path => path.endsWith("/history") ? {steps: [1]} : floor(2, now);
          await advance(6 * 60 * 1000);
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
          const whileHidden = asked.length;
          document.hidden = false; fire("visibilitychange");
          await advance(2000);
          console.log(JSON.stringify({pending, whileHidden, after: asked.length}));
        """)
        self.assertEqual(out, {"pending": 0, "whileHidden": 0, "after": 1})

    def test_shown_again_before_the_reading_lapses_it_waits_for_it(self):
        out = run_node("""
          show(floor(1, now));
          await advance(60 * 1000);
          document.hidden = true; fire("visibilitychange");
          await advance(60 * 1000);
          document.hidden = false; fire("visibilitychange");
          await advance(2 * 60 * 1000); const early = asked.length;
          await advance(2 * 60 * 1000);
          console.log(JSON.stringify({early, later: asked.length}));
        """)
        self.assertEqual(out, {"early": 0, "later": 1})

    def test_turned_off_it_asks_nothing_and_that_is_kept_in_this_browser_and_a_browser_that_keeps_nothing_is_on(self):
        out = run_node("""
          show(floor(1, now));
          const box = els["auto-on"]; box.checked = false; box.on.change({target: box});
          await advance(60 * 60 * 1000);
          const off = {asked: asked.length, kept: {...kept}, text: els["auto-said"].textContent, checked: els["auto-on"].checked};
          box.checked = true; box.on.change({target: box});
          await advance(5 * 60 * 1000);                                           // the reading lapsed long ago: asked at once, then not for five minutes
          console.log(JSON.stringify({off, on: {asked: asked.length, kept}}));
        """)
        self.assertEqual(out["off"], {"asked": 0, "kept": {"factory.refresh": "off"}, "text": "", "checked": False})
        self.assertEqual(out["on"], {"asked": 1, "kept": {}})
        remembered = run_node("""show(floor(1, now)); await advance(60 * 60 * 1000); console.log(JSON.stringify({asked: asked.length, checked: els["auto-on"].checked}));""", {"kept": {"factory.refresh": "off"}})
        self.assertEqual(remembered, {"asked": 0, "checked": False})
        nothing = run_node("""show(floor(1, now)); await advance(6 * 60 * 1000); const box = els["auto-on"]; box.checked = false; box.on.change({target: box}); await advance(60 * 60 * 1000);
          console.log(JSON.stringify({asked: asked.length, on: autoOn}));""", {"keeps": False})
        self.assertEqual(nothing, {"asked": 1, "on": False})                      # on by default; turned off, it stays off while the page is open

    def test_it_backs_off_when_the_server_cannot_answer_and_comes_back_after_a_good_answer(self):
        for failing in ('fails({error: "GitHub could not be reached, or its answer could not be read."})',
                        'path => ({...state, as_of: state.as_of, reading: false, reading_failed: "GitHub\'s hourly allowance for your login is nearly used (12 of 5,000 requests left)."})'):
            out = run_node("""
              show(floor(1, now));
              answer = %s;
              const at = [];
              for (let i = 0; i < 5; i++) { const n = asked.length; const from = now; while (asked.length === n) await advance(10 * 1000); at.push(minutes(now - from)); }
              const text = els["auto-said"].textContent, kept = state.open, words = said.filter(Boolean);
              answer = path => ({...state});
              const n = asked.length; await advance(31 * 60 * 1000);
              const back = els["auto-said"].textContent, cleared = said[said.length - 1];
              const m = asked.length; const from = now; while (asked.length === m) await advance(10 * 1000);
              console.log(JSON.stringify({at, text, kept, words, back, cleared, drawn, next: minutes(now - from)}));
            """ % failing)
            self.assertEqual(out["at"][1:], [10, 20, 30, 30], out)                 # twice as long each time, up to half an hour
            self.assertEqual(out["text"], "could not check just now: trying again in 30 minutes")
            self.assertEqual((out["kept"], out["drawn"]), ([{"number": 1}], 0))     # what is shown is kept
            self.assertTrue(all(w.startswith("Could not check for a newer reading just now: ") for w in out["words"]), out["words"])
            self.assertEqual((out["back"], out["cleared"]), ("every 5 minutes", ""))
            self.assertLessEqual(out["next"], 7)                                    # and back to every five minutes or so

    def test_it_never_asks_while_another_reading_or_the_watch_is_under_way_or_its_own_ask_is_unanswered(self):
        out = run_node("""
          show(floor(1, now));
          const counts = {};
          for (const [name, on, off] of [["reading", () => { reading = true; }, () => { reading = false; }], ["watching", () => { watching = {}; }, () => { watching = null; }],
                                          ["being read", () => { state = {...state, reading: true}; }, () => { state = {...state, reading: false}; }],
                                          ["history", () => { at = 3; }, () => { at = null; }], ["playing", () => { playing = true; }, () => { playing = false; }],
                                          ["deciding", () => { open = [{dataset: {deciding: "1"}}]; }, () => { open = []; }], ["selecting", () => { picked = "a title"; }, () => { picked = ""; }]]) {
            on(); const n = asked.length; await advance(60 * 60 * 1000); counts[name] = asked.length - n; off();
          }
          await advance(2 * 60 * 1000); const free = asked.length;
          answer = () => new Promise(() => {});                                    // an ask that is never answered
          const n = asked.length; await advance(3 * 60 * 60 * 1000);
          console.log(JSON.stringify({counts, free, unanswered: asked.length - n}));
        """)
        self.assertEqual(out["counts"], {"reading": 0, "watching": 0, "being read": 0, "history": 0, "playing": 0, "deciding": 0, "selecting": 0})
        self.assertEqual(out["free"], 1)                                            # and then it carries on by itself
        self.assertEqual(out["unanswered"], 1)

    def test_the_history_being_shown_is_said(self):
        out = run_node("""show(floor(1, now)); at = 2; autoSay(); const then = els["auto-said"].textContent; at = null; autoSay(); console.log(JSON.stringify([then, els["auto-said"].textContent]));""")
        self.assertEqual(out, ["waits while the history is shown", "every 5 minutes"])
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
        self.assertEqual((out["asked"], out["looked"]), (2, 2))

    def test_signed_out_or_the_floor_gone_it_stops_and_the_pages_own_handling_applies(self):
        out = run_node("""
          show(floor(1, now));
          answer = fails({signIn: true, error: "Sign in with GitHub first."});
          await advance(6 * 60 * 1000);
          const n = asked.length; await advance(5 * 60 * 60 * 1000);
          const signed = {asked: asked.length - n, signedIn};
          autoWake(); answer = fails({gone: true, error: "This server does not answer for that project."}); stamp();
          await advance(6 * 60 * 1000);
          const m = asked.length; await advance(5 * 60 * 60 * 1000);
          console.log(JSON.stringify({signed, gone: asked.length - m, said: said[said.length - 1], text: els["auto-said"].textContent}));
        """)
        self.assertEqual(out["signed"], {"asked": 0, "signedIn": 1})
        self.assertEqual(out["gone"], 0)
        self.assertEqual(out["said"], "This server does not answer for that project.")
        self.assertEqual(out["text"], "paused: press “Read again” to carry on")

    def test_after_eight_hours_with_nobody_at_it_it_stops_until_read_again_and_a_person_keeps_it_going(self):
        out = run_node("""
          show(floor(1, now));
          answer = path => path.endsWith("/history") ? {steps: []} : floor(1, now);
          await advance(7.9 * 60 * 60 * 1000); const going = asked.length;
          await advance(10 * 60 * 1000); const text = els["auto-said"].textContent;
          const n = asked.length; await advance(24 * 60 * 60 * 1000); const asleep = asked.length - n;
          autoWake(); stamp(); await advance(5 * 60 * 1000); const woken = asked.length - n;
          for (let h = 0; h < 12; h++) { fire("pointermove"); await advance(60 * 60 * 1000); }
          console.log(JSON.stringify({going, text, asleep, woken, still: els["auto-said"].textContent}));
        """)
        self.assertGreater(out["going"], 70)                                        # about one every five and a half minutes for eight hours
        self.assertLessEqual(out["going"], 8 * 60 // 5)
        self.assertEqual((out["text"], out["asleep"], out["woken"]), ("paused: press “Read again” to carry on", 0, 1))
        self.assertEqual(out["still"], "every 5 minutes")                          # somebody about: it goes on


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
