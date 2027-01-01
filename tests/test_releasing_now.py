"""(0.160.26) A release that is going says so, everywhere it was said to be held, and is not offered again. (0.160.27) So does a merge."""
import datetime
import json
import unittest
from unittest import mock

from factory import app, config, decide, status
from test_decide import projects, report
import test_floor_shell
import test_transit
from test_floor_shell import EVERY, HELD, NODE, STATE, run_node
from test_release_carries import A, B, RECORDED, RULES, Hub, gate, held, merge, released, run

NOW = datetime.datetime(2026, 1, 15, 13, 0, tzinfo=datetime.timezone.utc)
COMMITS = {f"commits/{A}": merge(5), f"commits/{B}": merge(7)}


def going(number, sha, **more):
    return {**run(number, sha, None, "workflow_dispatch"), "status": "in_progress", "run_started_at": "2026-01-15T12:58:00Z", **more}


def ago(seconds):
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def line(hub):
    lines = status.release_lines(hub, config.parse(RULES), "2026-01-01T00:00:00Z", RECORDED, NOW, batch=False)
    return next(ln for ln in lines if ln["line"] == "api")


class FromGitHub(unittest.TestCase):
    def test_a_release_started_by_hand_and_not_finished_is_releasing_with_nothing_more_asked(self):
        before, hub = Hub({"release.yml": [run(1, A)]}, {1: held("api", 1)}, COMMITS), Hub({"release.yml": [going(2, A), run(1, A)]}, {1: held("api", 1)}, COMMITS)
        self.assertEqual(line(before)["now"]["what"], "held")
        now = line(hub)["now"]
        self.assertEqual((now["what"], now["carries"], now["url"], now["when"]), ("releasing", [5], "https://github.test/runs/2", "2026-01-15T12:58:00Z"))
        self.assertEqual(hub.asked, before.asked)

    def test_a_merge_s_run_and_an_older_one_still_open_are_not_it(self):
        for other in (going(2, A, event="push"), going(0, A)):
            self.assertEqual(line(Hub({"release.yml": [other, run(1, A)]}, {1: held("api", 1)}, COMMITS))["now"]["what"], "held")

    def test_when_it_ends_it_is_released_or_failed(self):
        ended = line(Hub({"release.yml": [run(2, A, event="workflow_dispatch"), run(1, A)]}, {1: held("api", 1), 2: released("api", 2)}, COMMITS))
        self.assertEqual(ended["now"]["what"], "released")
        early = line(Hub({"release.yml": [run(2, A, "failure", "workflow_dispatch"), run(1, A)]}, {1: held("api", 1), 2: [{"name": "staging", "conclusion": "failure", "id": 4}]}, COMMITS))
        self.assertEqual((early["now"]["what"], early["now"]["tried"]["url"]), ("held", "https://github.test/runs/2"))

    def test_a_second_release_is_refused_while_one_is_going_and_a_failed_one_may_be_tried_again(self):
        cfg = config.parse(RULES)
        for what, words in (("releasing", "being released now"), ("released", "Nothing is held")):
            with self.assertRaises(decide.Refused) as said:
                decide.release_held(None, cfg, {"lines": [{"line": "api", "now": {"what": what}}]}, "api")
            self.assertIn(words, str(said.exception))
        now = {"what": "failed", "when": "2026-01-15T12:02:00Z", "carries": [5]}
        with mock.patch.object(decide, "_release_now", return_value=now), mock.patch.object(decide, "send") as sent:
            hub = Hub({}, {}, {})
            self.assertEqual(decide.release_held(hub, cfg, {"lines": [{"line": "api", "now": now}]}, "api")["carries"], [5])
            self.assertEqual(sent.call_count, 1)

    def test_github_s_own_answer_that_one_is_going_refuses_a_second(self):
        # The floor's kept reading still says held; GitHub, asked at the press, lists a run that has not finished.
        hub = Hub({"release.yml": [going(2, A), run(1, A)]}, {1: held("api", 1)}, COMMITS)
        kept = {"lines": [{"line": "api", "now": {"what": "held", "when": "2026-01-15T12:01:10Z", "carries": [5]}}]}
        with mock.patch.object(decide, "send") as sent, self.assertRaises(decide.Refused) as said:
            decide.release_held(hub, config.parse(RULES), kept, "api", shown={"when": "2026-01-15T12:01:10Z", "carries": [5]})
        self.assertIn("being released now", str(said.exception))
        self.assertTrue(hub.asked)
        self.assertEqual(sent.call_count, 0)


class FromThePress(unittest.TestCase):
    def test_a_merge_is_merging_at_once_then_what_github_says(self):
        made, reading = projects(True), {**report(), "as_of": ago(200), "accepted": [], "closed": []}
        made._report = lambda project: reading
        says = lambda: [k for k in ("merging", "merge_failed") if made.state("example/shop")["open"][0].get(k)]      # noqa: E731
        press = lambda: app.act(made, "/api/v1/projects/example/shop/merge", {}, b'{"change": 12}')[0]      # noqa: E731
        self.assertEqual(says(), [])
        self.assertEqual((press(), says()), (200, ["merging"]))
        self.assertEqual(press(), 409)                                  # not twice while it is going
        steps = made.histories["example/shop"].steps
        name = next(k for k, s in steps.items() if s["step"] == "asked_merge")
        steps["earlier"] = {**steps.pop(name), "when": ago(120)}        # pressed two minutes ago...
        self.assertEqual(says(), ["merging"])
        reading["as_of"] = ago(5)                                       # ...and read since: GitHub still has it open
        self.assertEqual(says(), ["merge_failed"])
        self.assertEqual((press(), says()), (200, ["merging"]))         # so it may be tried again

    def test_it_is_releasing_at_once_and_a_later_reading_is_believed(self):
        made, hold = projects(True), {"what": "held", "when": "2026-01-15T10:00:00Z", "carries": [7, 9]}
        reading = {"as_of": ago(200), "open": [], "accepted": [], "closed": [], "lines": [{"line": "api", "now": hold}]}
        made._report = lambda project: reading
        still = mock.patch.object(decide, "_release_now", return_value=hold)      # GitHub still holds that one
        still.start()
        self.addCleanup(still.stop)
        says = lambda: made.state("example/shop")["lines"][0]["now"]["what"]      # noqa: E731
        self.assertEqual(says(), "held")
        body = json.dumps({"line": "api", "held": {"when": hold["when"], "carries": [7, 9]}}).encode()
        self.assertEqual(app.act(made, "/api/v1/projects/example/shop/release", {}, body)[0], 200)
        self.assertEqual(says(), "releasing")
        note = next(s for s in made.histories["example/shop"].steps.values() if s["step"] == "asked_release")
        note["when"] = ago(120)                                         # pressed two minutes ago...
        self.assertEqual(says(), "releasing")
        reading["as_of"] = ago(5)                                       # ...and read since: what GitHub says is what is shown
        self.assertEqual(says(), "held")
        reading["lines"][0]["now"] = {**hold, "tried": {"when": ago(30), "ago": "30 seconds", "url": None}}      # that run failed
        self.assertEqual(app.act(made, "/api/v1/projects/example/shop/release", {}, body)[0], 200)      # it may be tried again at once


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class OnThePage(unittest.TestCase):
    def floor(self, now):
        state = {**STATE, "lines": [{**STATE["lines"][0], "now": now}]}
        return run_node("""showSection("floor"); const waits = els.waiting.text(), spins = els.waiting.all().filter(n => n.className === "spin").length;
showSection("releases"); console.log(JSON.stringify({waits, spins, text: els.panel.text(), buttons: els.panel.all().filter(n => n.tag === "button").map(n => n.textContent)}));""",
                        **{**EVERY, "state": state})

    def test_no_card_and_no_button_while_it_goes(self):
        out = self.floor({"what": "releasing", "when": "2026-01-16T11:59:00Z", "ago": "a moment", "carries": [9], "why": None, "url": "https://github.test/runs/2"})
        self.assertIn("Releasing “web” now", out["waits"])
        self.assertNotIn("held", out["waits"])
        self.assertEqual((out["spins"], out["buttons"]), (1, []))
        self.assertIn("Open on GitHub", out["text"])

    def test_a_failed_one_says_so_with_its_link_and_the_button(self):
        for now in ({**HELD, "what": "failed", "url": "https://github.test/runs/2"}, {**HELD, "tried": {"when": "2026-01-16T11:00:00Z", "ago": "1 hour", "url": "https://github.test/runs/2"}}):
            out = self.floor(now)
            self.assertIn("Release failed on “web”", out["waits"])
            self.assertIn("Release failed", out["text"])
            self.assertIn("Open on GitHub", out["text"])
            self.assertEqual(out["buttons"], ["Release this change"])

    def changes(self, **more):
        state = {**STATE, "lines": [], "open": [{**next(c for c in STATE["open"] if c["number"] == 13), **more}]}
        return run_node("""showSection("floor"); const waits = els.waiting.text();
showSection("changes"); console.log(JSON.stringify({waits, text: els.panel.text(), spins: els.panel.all().filter(n => n.className === "spin").length, buttons: els.panel.all().filter(n => n.tag === "button").map(n => n.textContent)}));""",
                        **{**EVERY, "state": state})

    def test_a_change_being_merged_waits_for_nobody_and_a_failed_merge_is_offered_again(self):
        before, during, failed = self.changes(), self.changes(merging=True), self.changes(merge_failed=True)
        self.assertEqual((before["buttons"], during["buttons"], failed["buttons"]), (["Merge"], ["See"], ["Merge"]))
        self.assertIn("ready to merge", before["waits"])
        self.assertNotIn("ready to merge", during["waits"])
        self.assertIn("Merging #13 now", during["waits"])
        self.assertIn("Merging now", during["text"])
        self.assertEqual(during["spins"], 1)
        self.assertIn("Merge failed", failed["text"])

    def test_the_window_of_a_change_being_merged_has_no_button(self):
        pressing = test_floor_shell.BeforeADecidingPress()
        out = pressing.run_page("""const c = state.open.find(x => x.number === 13); openChange({...c, merging: true});
console.log(JSON.stringify([!!press("Merge this change"), !!press("Send back…"), els.wins.text().includes("Merging now")]));""", pressing.MAY)
        self.assertEqual(out, [False, False, True])

    def test_finish_setup_says_what_it_does(self):
        drive = """showSection("settings"); console.log(JSON.stringify(els.panel.text().includes("Adds this project to your factory's list and switches on its merger.")));"""
        for by_hand in (True, None):
            access = {"standing": "admin", "archived": False, "may": ["look"], "by_hand": by_hand}
            self.assertEqual(run_node(drive, **{**EVERY, "access": access}, repos=test_floor_shell.Runs.REPOS), bool(by_hand))

    def test_the_press_shows_it_at_once_and_takes_the_button_away(self):
        pressing = test_floor_shell.BeforeADecidingPress()
        out = pressing.run_page("""globalThis.showReleasing = (id, back) => { const l = state.lines.find(x => x.line === id); l.now = {what: "releasing", carries: back.carries, url: null}; };
answer = () => ({ok: true, json: async () => ({did: "release", line: "web", carries: [9], when: "2026-01-16T12:00:00Z"})});
openGate({id: "web"}, {gate: {holds_when: [], always_holds_when: []}}); press("Release this change").click(); press("Yes, release").click(); await new Promise(r => setTimeout(r, 5));
console.log(JSON.stringify([!!press("Release this change"), !!press("Yes, release"), state.lines[0].now.what, els.wins.children.length]));""", pressing.MAY)
        self.assertEqual(out, [False, False, "releasing", 1])

    def test_the_map_says_releasing_now_and_asks_nobody(self):
        shape, state, history = test_transit.a_floor()
        state["lines"][0]["now"] = {"what": "releasing", "ago": "a moment", "carries": [59], "why": None, "url": None}
        out = test_transit.run_node(test_transit.Facts.DRIVER, {"shape": shape, "history": history, "cases": [{"name": "going", "state": state}]})["out"][0]
        self.assertEqual((out["gateWords"], out["gate"], out["note"], out["hold"]), ("Releasing now", False, "Releasing now", False))
        self.assertTrue(out["lineNow"].startswith("Releasing now"))
        self.assertEqual(dict((k, n) for k, n, _ in out["board"])["gate|line-0"], 0)


if __name__ == "__main__":
    unittest.main()
