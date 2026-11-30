"""The kept history: steps added reading by reading, the hoppers and the bin, and the floor shown at once."""
import json
import pathlib
import tempfile
import unittest

from factory import app, history


def report(as_of, waiting=(), binned=(), cut=False):
    return {"as_of": as_of, "days": 7, "open": [], "accepted": [], "closed": [], "lines": [],
            "hoppers": {"cut_short": cut, "hoppers": [{"id": "bugs", "waiting": [{"number": n, "title": f"request {n}", "since": f"2026-01-0{n}T10:00:00Z", "url": None} for n in waiting]}],
                        "bin": {"items": [{"number": n, "title": f"binned {n}", "since": "2026-01-09T10:00:00Z", "why": "nobody could build it", **({"change": True} if c else {})} for n, c in binned]}}}


class Steps(unittest.TestCase):
    def test_a_step_seen_by_two_readings_is_kept_once_and_an_older_one_is_not_lost(self):
        h = history.History()
        old = {"when": "2026-01-01T09:00:00Z", "change": 3, "step": "opened", "by": None}
        new = {"when": "2026-01-08T09:00:00Z", "line": "api", "step": "stopped", "carries": [3], "station": "staging"}
        h.add(report("2026-01-02T00:00:00Z"), [old], {3: {"title": "A change"}})
        h.add(report("2026-01-09T00:00:00Z"), [old, new], {})                 # the second reading no longer names #3
        said = h.answer(report("2026-01-09T00:00:00Z"))
        self.assertEqual([s["step"] for s in said["steps"]], ["opened", "stopped"])
        self.assertEqual(said["changes"][3]["title"], "A change")
        self.assertEqual((said["from"], said["kept_since"]), ("2026-01-01T09:00:00Z", "2026-01-02T00:00:00Z"))

    def test_a_later_reading_that_knows_who_did_it_says_so(self):
        h = history.History()
        was = {"when": "2026-01-08T09:00:00Z", "line": "api", "step": "released", "carries": [3], "by": "a person"}
        h.add(report("2026-01-08T10:00:00Z"), [was], {})
        h.add(report("2026-01-09T10:00:00Z"), [{**was, "by": "@bob"}], {})
        self.assertEqual([s["by"] for s in h.answer(report("x"))["steps"]], ["@bob"])

    def test_requests_arrive_land_in_the_bin_and_leave(self):
        h = history.History()
        h.add(report("2026-01-05T00:00:00Z", waiting=(1, 2)), [], {})
        h.add(report("2026-01-10T00:00:00Z", waiting=(2,), binned=((1, False), (7, True))), [], {})
        h.add(report("2026-01-11T00:00:00Z", waiting=(2,)), [], {})
        told = [(s["step"], s.get("request"), s.get("change")) for s in h.answer(report("2026-01-11T00:00:00Z"))["steps"]]
        self.assertEqual(told, [("arrived", 1, None), ("arrived", 2, None), ("binned", 1, None), ("binned", None, 7), ("left", 1, None)])
        self.assertEqual(h.answer(report("x"))["requests"][1]["title"], "binned 1")

    def test_a_reading_that_did_not_name_everything_says_nothing_has_left(self):
        h = history.History()
        h.add(report("2026-01-05T00:00:00Z", waiting=(1, 2)), [], {})
        h.add(report("2026-01-06T00:00:00Z", waiting=(2,), cut=True), [], {})
        self.assertNotIn("left", [s["step"] for s in h.answer(report("x"))["steps"]])

    def test_a_reading_that_could_not_read_the_hoppers_says_nothing_has_left(self):
        for broken in (None, {"error": "the hoppers cannot be used"}, {"hoppers": None}):
            h = history.History()
            h.add(report("2026-01-05T00:00:00Z", waiting=(1, 2, 3)), [], {})
            h.add({**report("2026-01-06T00:00:00Z"), "hoppers": broken}, [], {})
            self.assertNotIn("left", [s["step"] for s in h.answer(report("x"))["steps"]], broken)
            h.add(report("2026-01-07T00:00:00Z", waiting=(1, 3)), [], {})
            self.assertEqual([(s["step"], s["request"]) for s in h.answer(report("x"))["steps"] if s["step"] == "left"], [("left", 2)])

    def test_a_long_hopper_still_says_what_left(self):
        h = history.History()
        h.add(report("2026-01-05T00:00:00Z", waiting=tuple(range(1, 10))), [], {})
        h.add(report("2026-01-06T00:00:00Z", waiting=tuple(range(2, 10))), [], {})
        self.assertEqual([s["request"] for s in h.answer(report("x"))["steps"] if s["step"] == "left"], [1])

    def test_it_is_kept_in_a_file_only_its_owner_can_read_and_a_spoiled_file_is_empty(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "deep" / "example__shop.history.json"
            h = history.History(path)
            h.add(report("2026-01-05T00:00:00Z", waiting=(1,)), [], {})
            h.save()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            again = history.History(path)
            self.assertEqual(again.reading["as_of"], "2026-01-05T00:00:00Z")
            self.assertEqual(len(again.steps), 1)
            self.assertTrue(again.answer(report("x"))["kept"])
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(history.History(path).steps, {})
            self.assertNotIn("ghp_", json.dumps(again.answer(report("x"))))


class AtOnce(unittest.TestCase):
    def test_an_older_reading_is_handed_out_at_once_and_github_is_read_behind_it(self):
        kept_one = history.History()
        kept_one.reading = report("2026-01-05T00:00:00Z")
        waiting, read = [], []
        projects = app.Projects({"example/shop": "t"}, hub=lambda n, t: object(), histories=lambda n: kept_one, start=waiting.append)
        projects._read = lambda project: read.append(project) or projects.kept.__setitem__((project, "report"), (projects.clock(), report("2026-01-06T00:00:00Z")))
        first = projects.state("example/shop")
        self.assertEqual((first["as_of"], first["reading"]), ("2026-01-05T00:00:00Z", True))
        self.assertEqual(projects.history("example/shop")["reading"], True)
        self.assertEqual((len(waiting), read), (1, []))                     # asked twice, one reading begun, nobody waited
        waiting[0]()
        self.assertEqual(projects.state("example/shop")["as_of"], "2026-01-06T00:00:00Z")
        self.assertNotIn("reading", projects.state("example/shop"))

    def test_a_reading_behind_the_scenes_that_fails_says_so_and_is_not_tried_again_at_once(self):
        kept_one = history.History()
        kept_one.reading = report("2026-01-05T00:00:00Z")
        waiting = []
        projects = app.Projects({"example/shop": "t"}, hub=lambda n, t: object(), histories=lambda n: kept_one, start=waiting.append)

        def fails(project):
            raise app.CannotAnswer("GitHub could not be reached.")
        projects._read = fails
        projects.state("example/shop")
        waiting[0]()
        said = projects.state("example/shop")
        self.assertEqual((said["as_of"], said["reading"], said["reading_failed"]), ("2026-01-05T00:00:00Z", False, "GitHub could not be reached."))
        self.assertEqual(len(waiting), 1)

    def test_watching_after_a_decision_reads_again_behind_however_young_the_reading(self):
        waiting = []
        projects = app.Projects({"example/shop": "t"}, hub=lambda n, t: object(), histories=lambda n: history.History(), start=waiting.append)
        projects.kept[("example/shop", "report")] = (projects.clock(), report("2026-01-05T00:00:00Z"))
        self.assertNotIn("reading", projects.state("example/shop"))            # young: handed out, nothing read
        self.assertEqual(waiting, [])
        said = app.answer(projects, "/api/v1/projects/example/shop/state?watch=1", {})[1]
        self.assertEqual((said["as_of"], said["reading"], len(waiting)), ("2026-01-05T00:00:00Z", True, 1))
        app.answer(projects, "/api/v1/projects/example/shop/state?watch=1", {})  # while that one is going, no second is begun
        self.assertEqual(len(waiting), 1)

    def test_read_again_waits_for_github(self):
        kept_one = history.History()
        kept_one.reading = report("2026-01-05T00:00:00Z")
        projects = app.Projects({"example/shop": "t"}, hub=lambda n, t: object(), histories=lambda n: kept_one, start=lambda work: self.fail("nothing is read behind"))
        projects._read = lambda project: report("2026-01-07T00:00:00Z")
        projects.forget("example/shop")
        self.assertEqual(projects.state("example/shop")["as_of"], "2026-01-07T00:00:00Z")


if __name__ == "__main__":
    unittest.main()
