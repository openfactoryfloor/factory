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
        self.assertEqual(told, [("arrived", 1, None), ("arrived", 2, None), ("binned", None, 7), ("binned", 1, None), ("left", 1, None)])
        self.assertEqual(h.answer(report("x"))["requests"][1]["title"], "binned 1")

    def test_a_request_moved_between_a_hopper_and_the_bin_is_timed_by_the_reading_that_saw_it(self):
        h = history.History()
        h.add(report("2026-01-05T00:00:00Z", waiting=(1,)), [], {})
        h.add(report("2026-01-10T00:00:00Z", binned=((1, False),)), [], {})          # into the bin, some time before this reading
        h.add(report("2026-01-11T00:00:00Z", binned=((1, False),)), [], {})          # still there: nothing new
        h.add(report("2026-01-12T00:00:00Z", waiting=(1,)), [], {})                  # and back to its hopper
        told = [(s["when"], s["step"], s.get("from"), s.get("hopper")) for s in h.answer(report("x"))["steps"]]
        self.assertEqual(told, [("2026-01-01T10:00:00Z", "arrived", None, "bugs"), ("2026-01-10T00:00:00Z", "binned", "bugs", None),
                                ("2026-01-12T00:00:00Z", "arrived", "bin", "bugs")])

    def test_a_request_that_left_and_waits_again_is_timed_by_the_reading_that_saw_it_back(self):
        h = history.History()
        h.add(report("2026-01-05T00:00:00Z", waiting=(1,)), [], {})
        h.add(report("2026-01-06T00:00:00Z"), [], {})                                # gone: closed
        h.add(report("2026-01-08T00:00:00Z", waiting=(1,)), [], {})                  # reopened
        self.assertEqual([(s["when"], s["step"]) for s in h.answer(report("x"))["steps"]],
                         [("2026-01-01T10:00:00Z", "arrived"), ("2026-01-06T00:00:00Z", "left"), ("2026-01-08T00:00:00Z", "arrived")])

    def test_a_temporary_file_left_by_a_run_that_was_stopped_is_swept(self):
        import os
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "example__shop.history.json"
            old, new = path.with_suffix(".123.tmp"), path.with_suffix(".456.tmp")
            old.write_text("x"); new.write_text("y")
            os.utime(old, (0, 0))
            history.History(path)
            self.assertEqual((old.exists(), new.exists()), (False, True))

    def test_a_request_first_seen_in_the_bin_is_timed_by_when_it_was_made(self):
        h = history.History()
        h.add(report("2026-01-10T00:00:00Z", binned=((4, False),)), [], {})
        h.add(report("2026-01-11T00:00:00Z", binned=((4, False),)), [], {})
        self.assertEqual([(s["when"], s["step"]) for s in h.answer(report("x"))["steps"]], [("2026-01-09T10:00:00Z", "binned")])

    def test_a_reading_that_cannot_name_the_person_does_not_unname_them(self):
        h = history.History()
        step = {"when": "2026-01-08T09:00:00Z", "line": "api", "step": "released", "carries": [3]}
        h.add(report("2026-01-08T10:00:00Z"), [{**step, "by": "@bob"}], {})
        h.add(report("2026-01-09T10:00:00Z"), [{**step, "by": "a person"}], {})
        self.assertEqual([s["by"] for s in h.answer(report("x"))["steps"]], ["@bob"])

    def test_a_note_that_cannot_be_read_does_not_hide_one_that_can(self):
        import datetime
        h = history.History()
        h.note({"when": "nonsense", "line": "api", "step": "asked_release"})
        h.note({"when": 7, "line": "api", "step": "asked_release"})
        h.note({"when": "2026-01-08T09:00:00Z", "line": "api", "step": "asked_release"})
        now = datetime.datetime(2026, 1, 8, 9, 3, tzinfo=datetime.timezone.utc)
        self.assertEqual(h.asked_ago("release", "api", now), 180.0)
        self.assertIsNone(h.asked_ago("release", "web", now))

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

    def test_read_again_while_a_reading_is_under_way_waits_for_that_one(self):
        kept_one = history.History()
        kept_one.reading = report("2026-01-05T00:00:00Z")
        waiting, read = [], []
        projects = app.Projects({"example/shop": "t"}, hub=lambda n, t: object(), histories=lambda n: kept_one, start=waiting.append)
        projects._read = lambda project: read.append(project) or projects.kept.__setitem__((project, "report"), (projects.clock(), report("2026-01-06T00:00:00Z")))
        projects.state("example/shop")                                       # a reading begins behind the scenes
        projects.forget("example/shop")                                      # "Read again" while it is going
        waiting[0]()                                                         # it finishes
        self.assertEqual(projects.state("example/shop")["as_of"], "2026-01-06T00:00:00Z")
        self.assertEqual(len(read), 1)                                       # one reading, not two

    def test_a_watch_does_not_read_again_straight_after_a_reading_that_failed(self):
        kept_one = history.History()
        kept_one.reading = report("2026-01-05T00:00:00Z")
        now, waiting = [0.0], []
        projects = app.Projects({"example/shop": "t"}, clock=lambda: now[0], hub=lambda n, t: object(), histories=lambda n: kept_one, start=waiting.append)

        def fails(project):
            raise app.CannotAnswer("GitHub could not be reached.")
        projects._read = fails
        projects.kept[("example/shop", "report")] = (0.0, report("2026-01-05T00:00:00Z"))
        for path in ("state?watch=1", "state"):
            app.answer(projects, "/api/v1/projects/example/shop/" + path, {})
        waiting[0]()
        now[0] = 30.0
        app.answer(projects, "/api/v1/projects/example/shop/state?watch=1", {})
        self.assertEqual(len(waiting), 1)                                    # half a minute after a failure: not again
        now[0] = 100.0
        app.answer(projects, "/api/v1/projects/example/shop/state?watch=1", {})
        self.assertEqual(len(waiting), 2)

    def test_what_is_remembered_of_ended_changes_begins_from_the_kept_reading(self):
        kept_one = history.History()
        kept_one.reading = {**report("2026-01-05T00:00:00Z"), "rules": "abc", "accepted": [{"number": 9, "updated": "u9", "events": [{"type": "change.merged"}]}, {"number": 8, "events": []}],
                            "closed": [{"number": 7, "updated": "u7", "events": []}]}
        projects = app.Projects({"example/shop": "t", "example/other": "t"}, hub=lambda n, t: object(), histories=lambda n: kept_one if n == "example/shop" else history.History())
        seeded = projects._settled("example/shop")
        self.assertEqual(seeded, {9: ("u9", [{"type": "change.merged"}], "2026-01-05T00:00:00Z", None), 7: ("u7", [], "2026-01-05T00:00:00Z", None), "rules": "abc"})
        self.assertEqual(projects._settled("example/other"), {})             # each project its own; a kept reading without `updated` seeds nothing

    def test_read_again_waits_for_github(self):
        kept_one = history.History()
        kept_one.reading = report("2026-01-05T00:00:00Z")
        projects = app.Projects({"example/shop": "t"}, hub=lambda n, t: object(), histories=lambda n: kept_one, start=lambda work: self.fail("nothing is read behind"))
        projects._read = lambda project: report("2026-01-07T00:00:00Z")
        projects.forget("example/shop")
        self.assertEqual(projects.state("example/shop")["as_of"], "2026-01-07T00:00:00Z")


if __name__ == "__main__":
    unittest.main()
