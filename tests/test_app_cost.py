"""The cost report in the app: worked out only when asked for, one at a time, kept for an hour, with a short history."""
import datetime
import json
import pathlib
import re
import tempfile
import unittest
import urllib.error
from unittest import mock

from factory import app, cost, history, kept
import made_up_http as httperror
from test_cost import Hub as GitHub
from test_cost import run

GATHER = cost.gather
DAY = [datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.timezone.utc)]      # when "now" is, for the report


def runs():
    return [{**run(1, "tests.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:02:01Z", pulls=[7]), "path": ".github/workflows/<img src=x onerror=alert(1)>.yml"},
            run(2, "deploy.yml", "2026-11-30T12:00:00Z", "2026-11-30T12:10:00Z")]


class Floor:
    """A `Projects` whose cost report is worked out from a made-up GitHub, on a day and by a clock the test sets."""

    def __init__(self, test, room=None, token="t", start=None, hub=None, histories=None):
        self.now, self.github, self.begun = [0.0], hub or GitHub(runs()), []
        patch = mock.patch.object(app.cost, "gather", lambda gh, cfg, days, prices, exact: GATHER(gh, cfg, days, prices, exact, DAY[0]))
        patch.start()
        test.addCleanup(patch.stop)
        wait = mock.patch.object(app, "COST_WAIT", 0)
        wait.start()
        test.addCleanup(wait.stop)
        self.projects = app.Projects({"example/shop": token}, clock=lambda: self.now[0], hub=lambda name, tok: self.github, start=start or (lambda work: work()), room=room, histories=histories)

    def ask(self):
        return self.projects.what_it_cost("example/shop")


class Asked(unittest.TestCase):
    def setUp(self):
        DAY[0] = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.timezone.utc)

    def test_it_is_worked_out_when_asked_for_and_handed_out_again_for_an_hour_with_its_age(self):
        floor = Floor(self)
        first = floor.ask()
        self.assertEqual((first["report"]["days"], first["report"]["exact"], first["report"]["runs"], first["report"]["machine_usd"]), (7, False, 2, 0.08))
        self.assertEqual((first["age_seconds"], first["working"], first["failed"], first["kept_seconds"]), (0, False, None, 3600))
        self.assertEqual(first["report"]["repository"], "example/shop")
        json.dumps(first)                                                    # plain data, all of it
        asked = len(floor.github.asked)
        floor.now[0] = 3599
        again = floor.ask()
        self.assertIs(again["report"], first["report"])                      # the kept answer,
        self.assertEqual((again["age_seconds"], len(floor.github.asked)), (3599, asked))      # its age, and GitHub not asked a thing
        floor.now[0] = 3601
        later = floor.ask()                                                  # past the hour, whoever asks has it worked out afresh
        self.assertIsNot(later["report"], first["report"])
        self.assertEqual((later["age_seconds"], len(floor.github.asked)), (0, 2 * asked))

    def test_the_tables_by_line_and_by_hopper_are_in_it_when_the_factory_file_has_them(self):
        hub = GitHub([{**run(1, "tests.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z"), "event": "pull_request", "head_branch": "fix", "head_repository": {"full_name": "example/shop"}}],
                     pulls=[{"number": 4, "head": {"ref": "fix", "repo": {"full_name": "example/shop"}}, "created_at": "2026-11-30T09:00:00Z", "closed_at": None, "updated_at": "2026-11-30T09:00:00Z", "state": "open"}])
        hub.files, hub.changed = {"factory.yml": "spec: factory/0.1\nlines:\n  - id: api\n    feeds: [api/**]\nhoppers:\n  - {id: bugs, label: bug}\nbin: {}\n"}, {4: ["api/x.py"]}
        real = hub.raw_file
        hub.raw_file = lambda path, ref: hub.files["factory.yml"] if path == "factory.yml" else real(path, ref)
        found = Floor(self, hub=hub).ask()["report"]
        self.assertEqual(([(t["line"], t["changes"]) for t in found["by_line"]["lines"]], found["by_hopper"]["asked"]), ([("api", 1)], 0))

    def test_only_its_own_request_works_it_out_never_a_reading(self):
        class Counting:
            asked = []

            def names(self):
                return ["example/shop"]

            def __getattr__(self, name):
                return lambda project: self.asked.append(name) or {}
        counting = Counting()
        for what in ("describe", "state", "history", "access"):
            self.assertEqual(app.answer(counting, f"/api/v1/projects/example/shop/{what}", {})[0], 200)
        self.assertNotIn("what_it_cost", counting.asked)
        self.assertEqual((app.answer(counting, "/api/v1/projects/example/shop/cost", {})[0], counting.asked[-1]), (200, "what_it_cost"))
        # And the real thing: a reading of the floor, its history and its shape leave the cost's own GitHub unasked.
        source = pathlib.Path(app.__file__).read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"cost\.gather\(", source)), 1)
        self.assertEqual(len(re.findall(r"\.what_it_cost\(|\"what_it_cost\"", source)), 1)      # reached from the route alone

    def test_one_is_worked_out_at_a_time_and_nobody_waits_long_for_it(self):
        waiting = []
        floor = Floor(self, start=waiting.append)                            # the work is begun, and not yet done
        first = floor.ask()
        self.assertEqual((first["report"], first["working"], first["age_seconds"], len(waiting)), (None, True, None, 1))
        self.assertEqual((floor.ask()["working"], len(waiting), floor.github.asked), (True, 1, []))      # a second ask begins no second one
        waiting[0]()
        done = floor.ask()
        self.assertEqual((done["working"], done["report"]["runs"], len(waiting)), (False, 2, 1))
        # Past the hour the old answer is handed out, said to be old, while the new one is worked out.
        floor.now[0] = 4000
        old = floor.ask()
        self.assertEqual((old["working"], old["age_seconds"], old["report"] is done["report"], len(waiting)), (True, 4000, True, 2))
        waiting[1]()
        self.assertEqual((floor.ask()["age_seconds"], floor.ask()["working"]), (0, False))

    def test_what_goes_wrong_is_said_in_words_and_a_failing_github_is_not_asked_over_and_over(self):
        class Failing(GitHub):
            fail = None

            def get(self, path):
                if self.fail:
                    self.asked.append(path)
                    raise self.fail
                return super().get(path)
        for fail, words in ((httperror.HTTPError("https://api.github.test/secret-path", 403, "x", None, None), "GitHub refused a request (HTTP 403)"),
                            (httperror.HTTPError("u", 502, "x", None, None), "GitHub failed on a request (HTTP 502)"), (OSError("down"), "could not be reached"),
                            (kept.LowAllowance("GitHub's hourly allowance for your login is nearly used."), "nearly used"), (KeyError("odd"), "could not be worked out (KeyError)")):
            hub = Failing(runs())
            hub.fail = fail
            floor = Floor(self, hub=hub)
            code, body = app.answer(floor.projects, "/api/v1/projects/example/shop/cost", {})
            self.assertEqual(code, 503, fail)
            self.assertIn(words, body["error"])
            self.assertNotIn("secret-path", body["error"])
            asked = len(hub.asked)
            floor.now[0] = 59
            self.assertEqual((app.answer(floor.projects, "/api/v1/projects/example/shop/cost", {})[0], len(hub.asked)), (503, asked))      # not again within the minute
            hub.fail, floor.now[0] = None, 61
            self.assertEqual(floor.ask()["report"]["runs"], 2)                 # and then it is tried again
            # With an older report in hand, a failure is said beside it, and the report still shown.
            hub.fail, floor.now[0] = fail, 61 + 3601
            late = floor.ask()
            self.assertEqual((late["report"]["runs"], late["age_seconds"], late["working"]), (2, 3601, False))
            self.assertIn(words, late["failed"])
        self.assertEqual(app.answer(Floor(self).projects, "/api/v1/projects/other/thing/cost", {})[0], 404)

    def test_a_factory_file_that_cannot_be_used_still_gets_a_report(self):
        hub = GitHub(runs())
        real = hub.raw_file
        hub.raw_file = lambda path, ref: "not: [a factory file" if path == "factory.yml" else real(path, ref)
        self.assertEqual(Floor(self, hub=hub).ask()["report"]["runs"], 2)

    def test_what_other_people_named_is_handed_on_as_data_and_never_reaches_the_summary(self):
        found = Floor(self).ask()
        self.assertIn("<img src=x onerror=alert(1)>.yml", [w["workflow"] for w in found["report"]["workflows"]])      # as written: the page shows it as text
        self.assertNotIn("<img", json.dumps(found["history"]))


class ShortHistory(unittest.TestCase):
    def setUp(self):
        DAY[0] = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.timezone.utc)

    def test_each_fresh_report_leaves_a_small_dated_summary_one_a_day(self):
        floor = Floor(self)
        first = floor.ask()["history"]
        self.assertEqual(first, [{"day": "2026-12-01", "as_of": "2026-12-01T12:00:00Z", "days": 7, "runs": 2, "machine_usd": 0.08, "model_usd": 0.0, "model_calls": 0,
                                  "outcomes": [{"ended": "still open", "changes": 1, "runs": 1, "machine_usd": 0.018, "model_usd": 0.0}],
                                  "on_no_change": {"runs": 1, "machine_usd": 0.06, "model_usd": 0.0}}])
        floor.now[0], DAY[0] = 3601, DAY[0] + datetime.timedelta(hours=2)    # a second report the same day takes the first one's place
        self.assertEqual([(h["day"], h["as_of"]) for h in floor.ask()["history"]], [("2026-12-01", "2026-12-01T14:00:00Z")])
        floor.now[0], DAY[0] = 7202, DAY[0] + datetime.timedelta(days=1)
        self.assertEqual([h["day"] for h in floor.ask()["history"]], ["2026-12-01", "2026-12-02"])
        floor.now[0] = 7300
        self.assertEqual(len(floor.ask()["history"]), 2)                     # the kept answer adds nothing

    def test_at_most_ninety_are_kept_and_they_are_kept_with_the_history(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "example__shop.history.json"
            h = history.History(path)
            report = Floor(self).ask()["report"]
            for n in range(100):
                when = (DAY[0] + datetime.timedelta(days=n)).strftime("%Y-%m-%dT%H:%M:%SZ")
                h.add_cost({**report, "as_of": when, "runs": n})
            h.save()
            again = history.History(path)
            self.assertEqual((len(again.costs), again.costs[0]["runs"], again.costs[-1]["runs"]), (history.MAX_COSTS, 10, 99))      # the oldest went first
            self.assertEqual(again.cost_history(), h.cost_history())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            # The app's own history keeps them in that file: a new run of the app shows how the cost has moved.
            floor = Floor(self, histories=lambda name: history.History(path))
            DAY[0] += datetime.timedelta(days=200)
            self.assertEqual((len(floor.ask()["history"]), len(history.History(path).costs)), (90, 90))
            self.assertEqual(history.History(path).costs[-1]["day"], "2027-06-19")

    def test_a_summary_carries_the_totals_and_the_rows_by_outcome_and_no_change_or_workflow(self):
        report = Floor(self).ask()["report"]
        made = cost.summary(report)
        self.assertEqual(sorted(made), ["as_of", "day", "days", "machine_usd", "model_calls", "model_usd", "on_no_change", "outcomes", "runs"])
        self.assertEqual(cost.well_summed(made), made)
        self.assertEqual(cost.well_summed(json.loads(json.dumps(made))), made)

    def test_what_was_kept_is_not_trusted_to_be_well_made(self):
        good = cost.summary(Floor(self).ask()["report"])
        other = {**good, "day": "2026-12-02", "as_of": "2026-12-02T09:00:00Z"}
        ill = ["x", None, 7, [], {}, {**good, "day": "2026-12-03"}, {**good, "as_of": "yesterday", "day": "yesterday"[:10]}, {**good, "runs": -1}, {**good, "runs": True}, {**good, "runs": "2"},
               {**good, "machine_usd": float("nan")}, {**good, "model_usd": float("inf")}, {**good, "machine_usd": "<b>1</b>"}, {**good, "days": 0}, {**good, "days": 1000}, {**good, "model_calls": None},
               {**good, "outcomes": "x"}, {**good, "outcomes": [{**good["outcomes"][0], "ended": "<script>alert(1)</script>"}]}, {**good, "outcomes": [good["outcomes"][0]] * 2},
               {**good, "outcomes": [{**good["outcomes"][0], "changes": 0}]}, {**good, "outcomes": [3]}, {**good, "on_no_change": None}, {**good, "on_no_change": {"runs": 1}}]
        for one in ill:
            self.assertIsNone(cost.well_summed(one), one)
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "p.history.json"
            for costs, kept_days in (([*ill, good, {**other, "more": "<i>x</i>", "outcomes": [{**o, "title": "theirs"} for o in other["outcomes"]]}], ["2026-12-01", "2026-12-02"]),
                                     ("not a list", []), ({"0": good}, []), ([other, good, {**good, "runs": 5}], ["2026-12-01", "2026-12-02"])):
                path.write_text(json.dumps({"format": 1, "steps": {"a": {"when": "2026-01-01T00:00:00Z", "step": "opened", "change": 1}}, "costs": costs}).replace("NaN", "1e999").replace("Infinity", "1e999"), encoding="utf-8")
                h = history.History(path)
                self.assertEqual([c["day"] for c in h.costs], kept_days, costs)      # what is ill made is dropped; the rest is kept, oldest first
                self.assertEqual(len(h.steps), 1)                                # and nothing else that was kept is lost for it
                self.assertNotIn("theirs", json.dumps(h.costs))                  # only what a summary is made of comes back
                self.assertNotIn("<i>", json.dumps(h.costs))
            self.assertEqual(history.History(path).costs[0]["runs"], 5)      # one for a day: the last given
        # A report that cannot be summed up is not kept, and stops nothing.
        h = history.History()
        for odd in ({}, {"as_of": 5}, None):
            h.add_cost(odd)
        self.assertEqual(h.costs, [])
        # A history kept before there were any begins with none.
        self.assertEqual(history.costs_kept(None), [])


class Shared(unittest.TestCase):
    """On a hosted floor the report is everybody's who is let in: one person's access pays for it, once an hour."""

    def setUp(self):
        DAY[0] = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.timezone.utc)

    def people(self, let_in="read"):
        room, rights = app.Room(app.LET_IN[let_in]), {}
        made = {}
        for token in ("A", "B"):
            floor = Floor(self, room=room, token=token)
            floor.github.get = (lambda real, token: lambda path: self.standing(rights, token) if path == "" else real(path))(floor.github.get, token)
            floor.projects._config = lambda project: {}
            made[token] = floor
        made["A"].now = made["B"].now                                    # one clock for both
        made["A"].projects.clock = made["B"].projects.clock
        return room, rights, made["A"], made["B"]

    @staticmethod
    def standing(rights, token):
        if rights.get(token) == "gone":
            raise httperror.HTTPError("u", 404, "gone", {}, None)
        if rights.get(token) == "down":
            raise OSError("unreachable")
        return {"permissions": rights.get(token, {"push": True, "pull": True})}

    def test_the_second_person_is_given_the_first_ones_report_and_its_age_and_github_is_not_asked(self):
        room, rights, a, b = self.people()
        rights["B"] = {"pull": True}                                         # B may only look: the cost is theirs to see too
        first = a.ask()
        b.now[0] = 600
        asked = len(b.github.asked)
        second = b.ask()
        self.assertIs(second["report"], first["report"])
        self.assertEqual((second["age_seconds"], second["history"]), (600, first["history"]))
        self.assertFalse([q for q in b.github.asked[asked:] if q])           # B's access was asked whether they are still let in, and nothing of the cost
        self.assertEqual(len(room.history.costs), 1)                         # the summary is kept with the room's history (and so in whatever --keep names)
        # Nothing in it is one person's: no allowance, no login, no token.
        said = json.dumps(second)
        for private in ("allowance", "remaining", "login", '"A"', '"token"', "standing"):
            self.assertNotIn(private, said)

    def test_somebody_github_no_longer_lets_in_is_shown_no_cost(self):
        for let_in, now, why in (("write", {"pull": True}, "no longer lets you in"), ("read", "gone", "cannot be read"), ("read", "down", "could not be reached")):
            room, rights, a, b = self.people(let_in)
            a.ask()
            rights["B"] = now
            with self.assertRaises(app.CannotAnswer) as said:                # the report is there, kept and young: it is still not theirs
                b.ask()
            self.assertIn(why, str(said.exception))
            self.assertEqual(app.answer(b.projects, "/api/v1/projects/example/shop/cost", {})[0], 503)
            self.assertNotIn("report", app.answer(b.projects, "/api/v1/projects/example/shop/cost", {})[1])

    def test_without_a_door_each_persons_report_is_their_own(self):
        a, b = Floor(self), Floor(self)
        self.assertIsNot(a.ask()["report"], b.ask()["report"])
        self.assertIsNot(a.projects.costs["example/shop"], b.projects.costs["example/shop"])


if __name__ == "__main__":
    unittest.main()
