"""The stored copy (factory/copied.py): what a reading costs with it and how long a change takes to be on the page, that
the floor drawn through it is the floor GitHub's whole answers draw, what is in it, who is shown it, and that nothing
is decided from it. On the made-up busy project (tests/made_up_busy.py), never a real one."""
import ast
import concurrent.futures
import json
import os
import pathlib
import subprocess
import sys
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import made_up_busy as mb  # noqa: E402
import test_github_news as told  # noqa: E402
import test_listed as tl  # noqa: E402
import test_read_what_changed as slice_one  # noqa: E402
from factory import app, copied, events, hoppers, kept, news, served, shared, store  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
ENTRY = served.Entry(mb.SHOP, 1, "always", True, None)
KEY = copied.key(1)              # (the made-up project's number, as its GitHub gives it)


class Floor(slice_one.Floor):
    """One person's floor on a hosted server that keeps the copy, over the made-up wire. `table`: the table of copies,
    which outlives a floor: another Floor given the same one is another copy of the server, just started."""

    def __init__(self, busy=None, table=None, deciding=False, copies=True, at=1000.0):
        super().__init__(busy, deciding)
        self.at[0], clock = at, lambda: mb.NOW.timestamp() + self.at[0] - 1000      # (the project's own "now", moved on with the floor's clock)
        self.clock = clock
        self.table = table or store.Memory(clock)
        self.table.clock = clock
        self.room = shared.Room(mb.SHOP, ("admin", "write"), store.Memory(clock), told.Place(), "h", "c", clock=clock, own_clock=clock)
        self.room.copies = copied.Copies(self.table, clock) if copies else None
        hub = lambda name, tok: kept.KeptHub(name, tok, kept.Store(), opener=self.wire)      # noqa: E731
        self.projects = shared.Projects({mb.SHOP: "t"}, hub=hub, deciding=deciding, opener=self.wire, clock=clock, whoami=lambda: {"login": "bob", "id": 8}, room=self.room,
                                        entry_of=lambda: ENTRY)

    def told(self, **about):
        """This floor is told by GitHub, and a delivery came now, about these numbers."""
        if self.room.news is None:
            self.marks = store.Memory(self.clock)
            self.room.news = news.News(self.marks, clock=self.clock)
        news.leave(self.marks, 1, self.clock(), about=about)

    def reading(self, later=30):
        """A reading behind the scenes, as a delivery starts one: (the report, charged, free, the paths asked)."""
        self.at[0] += later
        self.wire.asked.clear()
        self.wire.counted()
        self.projects.kept.pop((mb.SHOP, "report"), None)
        with self.timed():
            self.projects._still_let_in(mb.SHOP)
            report = self.projects._read(mb.SHOP)
        return (report, *self.wire.counted(), list(self.wire.asked))

    def held(self):
        return copied.unpack(self.table.get(KEY).value["answers"])


def drawn(report):
    """The report, but for what each reading says of itself, and when it wrote each event down."""
    def without(found):
        if isinstance(found, dict):
            return {k: without(v) for k, v in found.items() if k not in ("github", "serial", "as_of", "recorded")}
        return [without(one) for one in found] if isinstance(found, (list, tuple)) else found
    return without(report)


def comment(busy, number, words, minutes=-1):
    busy.edit_comment(number, words)
    busy.prs[number]["updated_at"] = mb.at(minutes)


class WhatItCosts(unittest.TestCase):
    def test_a_server_just_started_pays_for_nothing_it_already_holds(self):
        first = Floor()
        self.assertGreater(first.reading()[1], 150)
        again, paid, free, asked = Floor(first.busy, first.table, at=first.at[0]).reading()
        self.assertLessEqual(paid, 5, asked)             # the factory file, whether the person is let in, and what is on no list of fields
        self.assertLessEqual(paid + free, 60)
        self.assertEqual(drawn(again), drawn(Floor(first.busy, copies=False, at=first.at[0]).reading()[0]))

    def test_one_change_moved_and_only_what_that_needs_is_asked(self):
        floor = Floor()
        floor.reading()
        comment(floor.busy, 103, "Edited after all.")
        _, paid, free, asked = floor.reading()
        self.assertLessEqual(paid, 4, asked)
        self.assertLessEqual(paid + free, 60)
        self.assertIn("issues/103/comments?per_page=100&page=1", asked)
        self.assertNotIn("issues/104/comments?per_page=100&page=1", asked)

    def test_a_whole_reading_is_made_every_few_minutes_and_when_somebody_asks_for_one(self):
        floor = Floor()
        floor.reading()
        few = len(floor.reading()[3])
        self.assertLess(len(floor.reading(copied.WHOLE_SECONDS)[3]), 2 * few)      # the first after that long is put off once
        self.assertGreater(len(floor.reading()[3]), 2 * few)
        self.assertLessEqual(len(floor.reading()[3]), few)
        floor.projects.forget(mb.SHOP)
        self.assertGreater(len(floor.reading()[3]), 2 * few)
        self.assertLessEqual(len(floor.reading()[3]), few)

    def test_a_whole_reading_does_not_ask_again_for_the_jobs_of_a_run_that_has_ended(self):
        """A line's last release is looked for in the jobs of all its runs (`filter=all`), and each was asked for again."""
        def look(floor, whole=True):
            floor.at[0] += 30
            floor.wire.asked.clear()
            reading = copied.Reading(floor.projects.hubs[mb.SHOP], floor.held_)
            if not whole:
                reading.touched = copied.Touched(frozenset(), frozenset(), frozenset())
            runs = reading.get("actions/workflows/deploy.yml/runs?branch=main&per_page=100")["workflow_runs"]
            said = [reading.get(f"actions/runs/{run['id']}/jobs?per_page=100&filter=all") for run in runs]
            floor.held_ = reading.next_copy()
            return said, [int(p.split("/")[2]) for p in floor.wire.asked if "/jobs?" in p]
        floor = Floor()
        floor.held_, every = {}, {run["id"] for run in floor.busy.runs}
        first, asked = look(floor)
        self.assertEqual(set(asked), every)
        self.assertEqual(look(floor), (first, []))
        floor.busy.runs[3].update(run_attempt=2, updated_at=mb.at(1))      # run again, and ended: its jobs are others
        again, asked = look(floor)
        self.assertEqual(asked, [floor.busy.runs[3]["id"]])
        self.assertNotEqual(again, first)
        floor.busy.runs[4].update(run_attempt=2, status="in_progress", conclusion=None, updated_at=mb.at(1))      # going again
        for _ in range(2):
            self.assertEqual(look(floor)[1], [floor.busy.runs[4]["id"]])

    def test_two_lists_that_do_not_agree_about_a_run_leave_it_asked_for(self):
        path, jobs = "actions/runs/5/jobs?per_page=100&filter=all", json.dumps({"jobs": [{"status": "completed", "run_attempt": 1}]})
        run = lambda status, attempt: ["t", json.dumps({"workflow_runs": [{"id": 5, "status": status, "run_attempt": attempt}]})]      # noqa: E731
        for lists, ended in (([("completed", 1)], True), ([("completed", 1), ("completed", 1)], True), ([], False), ([("completed", 1), ("in_progress", 2)], False), ([("completed", 2)], False), ([("in_progress", 1)], False)):
            reading = copied.Reading(types.SimpleNamespace(conditional=print), {path: ["t", jobs], "actions/runs?before": run("completed", 1)})
            reading.got.update({f"actions/workflows/{k}.yml/runs?x": run(*one) for k, one in enumerate(lists)})
            self.assertIs(reading.ended(path), ended, lists)
        reading.held["actions/runs?x"] = reading.got["actions/runs?x"] = run("completed", 1)      # (a list not asked in this reading says nothing of now)
        reading.got.pop("actions/workflows/0.yml/runs?x")
        self.assertIs(reading.ended(path), False)
        for more in ({"jobs": []}, {"jobs": [{"status": "completed", "run_attempt": 1}, {"status": "queued", "run_attempt": 1}]}, {}):
            reading = copied.Reading(types.SimpleNamespace(conditional=print), {path: ["t", json.dumps(more)], "actions/runs?before": run("completed", 1)})
            reading.got["actions/runs?x"] = run("completed", 1)
            self.assertIs(reading.ended(path), False, more)

    def test_the_jobs_held_are_of_the_newest_attempt_among_them(self):
        """With `filter=all` the jobs of every attempt are there, the ones before as well."""
        path, jobs = "actions/runs/5/jobs?per_page=100&filter=all", json.dumps({"jobs": [{"status": "completed", "run_attempt": n} for n in (1, 2, 1)]})
        for attempt, ended in ((1, False), (2, True), (3, False)):
            run = ["t", json.dumps({"workflow_runs": [{"id": 5, "status": "completed", "run_attempt": attempt}]})]
            reading = copied.Reading(types.SimpleNamespace(conditional=print), {path: ["t", jobs], "actions/runs?before": run})
            reading.got["actions/runs?x"] = run
            self.assertEqual((reading.ended(path), reading.had_ended(path)), (ended, ended), attempt)

    def test_one_list_held_that_did_not_have_the_run_ended_is_enough_to_ask_once_more(self):
        """The last reading left two lists that disagree about it: from which of them the jobs held are is not known."""
        path, jobs = "actions/runs/5/jobs?per_page=100&filter=all", json.dumps({"jobs": [{"status": "completed", "run_attempt": 1}]})
        run = lambda status, attempt: ["t", json.dumps({"workflow_runs": [{"id": 5, "status": status, "run_attempt": attempt}]})]      # noqa: E731
        for other, had in ((("completed", 1), True), (("in_progress", 1), False), (("completed", 2), False), (("queued", 2), False)):
            for lists in ((run("completed", 1), run(*other)), (run(*other), run("completed", 1))):
                reading = copied.Reading(types.SimpleNamespace(conditional=print), {path: ["t", jobs], "actions/runs?x": lists[0], "actions/workflows/a.yml/runs?x": lists[1]})
                reading.got.update({"actions/runs?x": run("completed", 1), "actions/workflows/a.yml/runs?x": run("completed", 1)})
                self.assertEqual((reading.had_ended(path), reading.ended(path)), (had, had), other)

    def test_a_run_whose_status_changed_is_always_named_by_the_lists(self):
        """What the jobs held rest on in a reading of what moved: a run that ended since is asked about in the reading that first sees it
        so. Whichever list says it, whatever else is as it was, and however long ago GitHub dates it."""
        states = [("queued", None), ("in_progress", None), ("completed", "success"), ("completed", "failure")]
        rows = lambda *runs: json.dumps({"workflow_runs": list(runs)})      # noqa: E731
        run = lambda n, status, end, attempt=1: {"id": n, "status": status, "conclusion": end, "run_attempt": attempt, "updated_at": mb.at(600)}      # noqa: E731
        now, still = mb.NOW.timestamp(), run(6, "completed", "success")
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            for path in ("actions/runs?per_page=100", "actions/workflows/deploy.yml/runs?branch=main&per_page=100"):
                for was in (*states, None):
                    for new in (*states, ("completed", "success", 2), None):
                        held = {path: ["t", rows(still, *([run(5, *was)] if was else []))]}
                        after = json.loads(rows(*([run(5, *new)] if new else []), still))
                        named = copied.by_lists(types.SimpleNamespace(get=lambda asked, after=after: after), held, now, pool).runs
                        self.assertEqual(named, frozenset({5} if was != new else ()), (path, was, new))

    def test_jobs_held_from_while_the_run_was_going_are_asked_once_more_when_it_has_ended(self):
        """One job had ended and the next was not there yet: what was held looked like all there was, for good."""
        for path in ("actions/runs/5/jobs?per_page=100&filter=all", "actions/runs/5/jobs?per_page=100"):
            lists, jobs, asked = {"status": "in_progress"}, [{"id": 1, "name": "a", "status": "completed", "run_attempt": 1}], []

            def conditional(where, accept):
                asked.append(where)
                said = {"jobs": jobs} if "/jobs" in where else {"workflow_runs": [{"id": 5, "run_attempt": 1, "status": lists["status"]}]}
                return json.dumps(said).encode(), True, "t"
            hub, held, seen = types.SimpleNamespace(conditional=conditional, store=kept.Store(), repo=mb.SHOP), {}, []

            def look():
                nonlocal held
                asked.clear()
                reading = copied.Reading(hub, held)
                run = reading.get("actions/workflows/deploy.yml/runs?branch=main&per_page=100")["workflow_runs"][0]
                found = reading.get(path) if "filter" in path else events.run_jobs(reading, run)
                held = reading.next_copy()
                seen.append((len(found["jobs"]), path in asked))
            look()
            jobs.append({"id": 2, "name": "b", "status": "completed", "run_attempt": 1})
            lists["status"] = "completed"
            for _ in range(3):
                look()
            self.assertEqual(seen, [(1, True), (2, True), (2, False), (2, False)], path)

    def test_what_is_named_by_whole_commit_ids_is_asked_once_by_a_server(self):
        asked = []

        def opener(req, timeout=None):
            asked.append(req.full_url.partition("/repos/" + mb.SHOP + "/")[2])
            return kept._Answer(b'{"files": []}', {"ETag": "t"})
        hub, a, b = kept.KeptHub(mb.SHOP, "made-up", kept.Store(), opener=opener), "a" * 40, "b" * 40
        paths = [f"compare/{a}...{b}", f"contents/factory.yml?ref={a}", f"compare/{a}...main", "contents/factory.yml", "contents/factory.yml?ref=main"]
        for n in range(2):
            reading = copied.Reading(hub, {})
            for path in paths:
                self.assertEqual(reading.get(path), {"files": []})
            self.assertEqual(asked, paths if n == 0 else paths + paths[2:])      # (a branch's name may mean another commit now)
            self.assertEqual(reading.next_copy(), {})                            # and never kept in the copy

    def test_a_change_github_told_nobody_of_and_no_list_shows_is_seen_at_the_next_whole_reading(self):
        floor = Floor()
        floor.reading()
        shown = lambda later: [e["time"] for c in floor.reading(later)[0]["open"] if c["number"] == 103 for e in c["events"] if e["type"] == "change.updated"]      # noqa: E731
        was = shown(30)
        floor.busy.commits[103][0]["commit"]["committer"]["date"] = mb.at(2000)      # (its change's own time left as it was)
        self.assertEqual(shown(30), was)
        shown(copied.WHOLE_SECONDS)
        self.assertNotEqual(shown(5), was)

    def test_the_first_look_after_a_night_away_asks_only_the_lists_and_what_they_do_not_show(self):
        floor = Floor()
        floor.reading()
        floor.reading()
        comment(floor.busy, 104, "words")
        started = Floor(floor.busy, floor.table, at=floor.at[0] + 40_000)
        report, paid, free, _ = started.reading()
        self.assertLessEqual(paid, 8)                    # (the change that moved, and the lists that name the day)
        self.assertLessEqual(paid + free, 60)
        self.assertEqual(drawn(report), drawn(Floor(floor.busy, copies=False, at=floor.at[0] + 40_000).reading()[0]))

    def test_whole_readings_are_never_put_off_twice_while_the_page_is_read(self):
        for every in (5, 60, 300, 900):
            now = whole = at = 1000.0
            for _ in range(2000 // every + 6):
                now += every
                part, _ = copied.due(now, whole, at)
                self.assertLess(now - whole, copied.WHOLE_SECONDS + 2 * every + 1)
                at, whole = now, whole if part else now
        self.assertEqual(copied.due(5.0, 1000.0, 1000.0), (False, False))      # a clock put back: whole

    @staticmethod
    def stands(report, number):
        return next(c for c in report["open"] if c["number"] == number)["stands"]

    def test_a_status_set_is_seen_though_no_list_says_so(self):
        floor = Floor()
        self.assertEqual(self.stands(floor.reading()[0], 105), "ready")
        head = floor.busy.prs[105]["head"]["sha"]
        floor.busy.statuses[head].append({**floor.busy.statuses[head][-1], "id": 99, "created_at": mb.at(1), "state": "failure", "description": f"No independent review recorded for {head[:7]}"})
        self.assertEqual(self.stands(floor.reading()[0], 105), "waiting")

    def test_the_figures(self):
        """What the guide says (docs/SERVERLESS.md). FACTORY_SAY_FIGURES=0.15 prints them, with how long each reading
        takes when GitHub takes 0.15 of a second over every answer."""
        rows, wait = {}, float(os.environ.get("FACTORY_SAY_FIGURES") or 0)
        for copies in (False, True):
            floor = Floor(copies=copies)
            floor.told(changes=[100])
            floor.reading(copied.LATE + 1)
            floor.at[0] += copied.LATE + 60
            comment(floor.busy, 103, "Edited.")
            floor.told(changes=[103])
            started = Floor(floor.busy, floor.table, copies=copies, at=floor.at[0] + 30)      # another copy of the server, told by the same table
            started.room.news = floor.room.news
            for name, one, late in (("a comment", floor, 30), ("just started", started, 30)):
                answer = one.wire
                one.projects.hubs[mb.SHOP].opener = slow = lambda req, timeout=None, answer=answer: (time.sleep(wait), answer(req, timeout))[1]
                if copies:
                    hub = one.projects.reading_hub = one.projects.reading_hub or one.projects.costing(mb.SHOP)
                    hub.opener = slow
                began = time.monotonic()
                _, paid, free, _ = one.reading(late)
                rows[name, copies] = (paid, free, round(time.monotonic() - began, 1))
        self.assertLess(len(json.dumps(floor.table.get(KEY).value)), 20_000)
        for name in ("a comment", "just started"):
            self.assertLess(sum(rows[name, True][:2]) * 2.5, sum(rows[name, False][:2]))
        if wait:
            print(*rows.items(), f"stored: {len(json.dumps(floor.table.get(KEY).value))} bytes, {len(floor.held())} answers", sep="\n")


    def test_a_reading_a_mark_has_come_since_is_made_again_after_five_seconds_and_within_the_allowance(self):
        for copies, soonest in ((True, shared.COPIED_SECONDS), (False, shared.MARKED_SECONDS)):
            floor = Floor(copies=copies)
            marks = store.Memory(floor.clock)
            floor.room.news = news.News(marks, clock=floor.clock)
            report = {**floor.reading()[0], "github": {"last_reading": {"paid": 0}, "allowance": {"limit": 5000}}}
            floor.projects.kept[mb.SHOP, "report"] = (floor.clock(), report)
            floor.at[0] += 5
            news.leave(marks, 1, floor.clock(), False)
            floor.at[0] += news.REMEMBERED if hasattr(news, "REMEMBERED") else 5
            self.assertEqual(floor.projects._kept_for(mb.SHOP, report), soonest)
            dear = {**report, "github": {"last_reading": {"paid": 100}, "allowance": {"limit": 5000}}}
            floor.projects.kept[mb.SHOP, "report"] = (floor.clock(), dear)
            self.assertGreater(floor.projects._kept_for(mb.SHOP, dear), *((60 - 1,) if not copies else (shared.COPIED_SECONDS - 1,)))      # (with the copy it is what all of them cost that counts: tests/test_seconds.py)


class WhatDeliveriesSaid(unittest.TestCase):
    """The numbers GitHub's deliveries were about (news.py) spare the questions no list answers; without them, or with any
    doubt, all of those are asked."""

    def setUp(self):
        self.floor = Floor()
        self.floor.told(changes=[100])
        self.floor.reading(copied.LATE + 1)
        self.floor.at[0] += copied.LATE + 60

    def kinds(self, asked):
        return slice_one.kinds(asked)

    def test_only_what_they_named_is_asked_and_the_page_is_the_same(self):
        head = self.floor.busy.prs[105]["head"]["sha"]
        self.floor.busy.statuses[head].append({**self.floor.busy.statuses[head][-1], "id": 99, "created_at": mb.at(1), "state": "failure", "description": f"No independent review recorded for {head[:7]}"})
        self.floor.told(commits=[head])
        report, paid, free, asked = self.floor.reading(2)
        self.assertEqual(self.kinds(asked)["commits/SHA/statuses"], 1)
        self.assertLessEqual(paid + free, 12, asked)
        self.assertEqual(drawn(report), drawn(Floor(self.floor.busy, copies=False, at=self.floor.at[0] - 30).reading()[0]))
        comment(self.floor.busy, 103, "Edited.")
        self.floor.told(changes=[103])
        report, paid, free, asked = self.floor.reading(2)
        self.assertLessEqual(paid + free, 20, asked)
        self.assertIn("pulls/103", asked)
        self.assertEqual(drawn(report), drawn(Floor(self.floor.busy, copies=False, at=self.floor.at[0] - 30).reading()[0]))

    def same(self, report):
        self.assertEqual(drawn(report), drawn(Floor(self.floor.busy, copies=False, at=self.floor.at[0] - 30).reading()[0]))

    def test_the_pages_of_all_runs_are_asked_only_when_one_has_ended(self):
        pages = lambda asked: [p for p in asked if p.startswith("actions/runs?")]      # noqa: E731
        comment(self.floor.busy, 103, "Edited.")
        self.floor.told(changes=[103])
        self.assertEqual(len(pages(self.floor.reading(2)[3])), 2)      # (what came in the minute before the last reading is not all known yet)
        self.floor.told(changes=[11])
        report, *_, asked = self.floor.reading(2)
        self.assertEqual(pages(asked), [])
        self.assertIn("actions/workflows/deploy.yml/runs?branch=main&per_page=20", asked)      # a release line's own runs are, always: one may have begun
        self.same(report)
        self.floor.at[0] += copied.SETTLING
        run = {**self.floor.busy.ci[-1], "id": 7999, "created_at": mb.at(30), "run_started_at": mb.at(30), "updated_at": mb.at(2)}
        self.floor.busy.ci.append(run)
        self.floor.told(runs=[7999])                     # one begun today: on today's page, and on no page of the days before
        report, *_, asked = self.floor.reading(2)
        self.assertEqual([".." in p for p in pages(asked)], [False])
        self.same(report)
        self.floor.reading(2)
        self.assertEqual([".." in p for p in pages(self.floor.wire.asked)], [False])      # and again, within the minute that GitHub's list may be behind
        self.floor.at[0] += copied.SETTLING
        self.floor.busy.ci[0].update(run_attempt=2, updated_at=mb.at(1))      # one of the days before, run again: on the page it was on
        self.floor.told(runs=[self.floor.busy.ci[0]["id"]])
        report, *_, asked = self.floor.reading(2)
        self.assertEqual(sorted(".." in p for p in pages(asked)), [False, True])
        self.same(report)

    def test_a_review_record_is_asked_about_only_with_its_own_change(self):
        records = lambda asked: [p for p in asked if p.startswith("issues/comments/")]      # noqa: E731
        whole = Floor(self.floor.busy).reading()[3]
        self.assertGreater(len(records(whole)), 2)
        self.floor.told(changes=[11])
        self.assertEqual(records(self.floor.reading(2)[3]), [])
        said = self.floor.busy.comments[101][0]          # the record of a change sent back, edited
        said.update(body=said["body"].replace("Looked at it.", "Looked at it again."), updated_at=mb.at(-1))
        self.floor.busy.prs[101]["updated_at"] = mb.at(-1)
        self.floor.told(changes=[101])
        report, *_, asked = self.floor.reading(2)
        self.assertEqual(records(asked), [f"issues/comments/{said['id']}"])
        self.assertIn("Looked at it again.", json.dumps(report))
        self.same(report)

    def test_a_delivery_puts_the_whole_reading_off_but_not_for_ever(self):
        whole = 1000.0
        for ago, part in ((copied.WHOLE_SECONDS, True), (2 * copied.WHOLE_SECONDS, False)):
            self.assertEqual(copied.due(whole + ago, whole, whole + ago - 20, True)[0], part)
            self.assertFalse(copied.due(whole + ago, whole, whole + ago - 20)[0])

    def test_a_copy_that_cannot_be_written_is_said_in_the_log_once(self):
        said = []
        self.floor.room.say = said.append

        def refuse(*a, **k):
            raise store.Unreachable("words of its own")
        with mock.patch.object(self.floor.table, "put", refuse):
            for words in ("Edited.", "Edited again."):
                comment(self.floor.busy, 103, words)
                self.floor.told(changes=[103])
                self.assertEqual(len(self.floor.reading(2)[0]["open"]), 12)
        self.assertEqual(said, [f"The stored copy of {mb.SHOP} could not be written (Unreachable): until it can, a reading asks GitHub more than it need."])

    def test_with_any_doubt_every_open_change_is_asked_about(self):
        for doubt in (lambda: self.floor.told(), lambda: self.floor.told(changes=["a title"]), lambda: self.floor.marks.put("what/1", {"from": 1.0, "changes": "x"}),
                      lambda: self.floor.marks.delete("what/1"), lambda: setattr(self.floor.marks, "get", None)):
            self.floor.told(changes=[103])
            doubt()
            self.assertGreaterEqual(self.kinds(self.floor.reading(2)[3])["commits/SHA/statuses"], 12)

    def test_what_github_had_not_worked_out_is_asked_until_it_has(self):
        self.floor.busy.prs[105].update(mergeable=None, updated_at=mb.at(-3))
        self.floor.told(changes=[105])
        self.floor.reading(2)
        self.floor.at[0] += 100
        self.floor.busy.prs[105]["mergeable"] = False    # GitHub says nothing of it
        self.assertIn("pulls/105", self.floor.reading(2)[3])


class TheSameFloor(unittest.TestCase):
    """The floor drawn from cut answers is the floor drawn from whole ones."""

    def test_the_busy_project(self):
        busy = mb.Busy()
        whole, cut = Floor(busy, copies=False), Floor(busy)
        self.assertEqual(drawn(cut.reading()[0]), drawn(whole.reading()[0]))
        for n, change in enumerate((lambda: comment(busy, 104, "words"), lambda: busy.issues[11].update(labels=[{"name": "factory-bin"}], updated_at=mb.at(-1)), busy.push,
                                    lambda: busy.prs.pop(107), lambda: busy.issues.pop(12), lambda: busy.runs.append({**busy.runs[-1], "id": 5100, "run_number": 60, "created_at": mb.at(5), "run_started_at": mb.at(5), "updated_at": mb.at(4)}))):
            change()
            self.assertEqual(drawn(cut.reading()[0]), drawn(whole.reading()[0]), n)

    def test_the_reports_own_tests_pass_over_cut_answers(self):
        """Every test of the report, the hoppers, the release lines and the lessons, with each answer cut to its fields."""
        script = """
import sys, unittest
sys.path[:0] = [%r, %r]
from factory import copied, status
class Cut:
    def __init__(self, gh): object.__setattr__(self, "gh", gh)
    def __getattr__(self, name): return getattr(self.gh, name)
    def __setattr__(self, name, value): setattr(self.gh, name, value)
    def cut(self, path, said):
        fields = copied.fields_of(path) or copied.fields_of(path + "?")
        if fields is None: return said
        once = copied.pick(said, fields)
        assert copied.pick(once, fields) == once, path
        cuts.append(path)
        return once
    def get(self, path): return self.cut(path, self.gh.get(path))
    def pages(self, path, limit): return self.cut(path, self.gh.pages(path, limit))
cuts, real = [], status.gather
status.gather = lambda gh, *a, **k: real(Cut(gh), *a, **k)
done = unittest.TextTestRunner(verbosity=0).run(unittest.defaultTestLoader.loadTestsFromNames(["test_status", "test_hoppers", "test_lessons_hopper", "test_release_events", "test_report_numbers"]))
sys.exit(0 if done.wasSuccessful() and len(cuts) > 500 else 1)""" % (str(ROOT), str(ROOT / "tests"))
        done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr[-4000:])


SECRET = "a-private-word"


class Everything(dict):
    """An answer of GitHub's with every field there could be: what is cut from it names every field that is kept."""

    def __contains__(self, name): return True
    def __missing__(self, name): return Everything()
    def get(self, name, other=None): return self[name]


def named(cut) -> set[str]:
    """The names in an answer already cut, `outer.inner`, of whatever is at the end of each."""
    if isinstance(cut, dict) and cut:
        return {name + ("." + more if more else "") for name, inner in cut.items() for more in named(inner)}
    return set().union(*map(named, cut)) if isinstance(cut, list) and cut else {""}


def kept_of(fields) -> set[str]:
    """Every field that `fields` lets through, found by giving them everything."""
    whole = Everything(event="issue_comment", display_title="x", name=copied.STEPS[0], title=copied.NOTICES[0], context=copied.OURS[0], pull_requests=[Everything()],
                       body=f"<!-- independent-review sha={'c' * 40} verdict=pass by=person -->")
    def under(fields):                                   # noqa: E306
        if isinstance(fields, dict):
            return {name + ("." + more if more else "") for name, inner in fields.items() for more in under(inner)}
        if isinstance(fields, list) and not callable(fields[0]):
            return under(fields[0])
        given = [whole, Everything({**whole, "event": "labeled"})]
        if isinstance(fields, list):                     # a function of each in a list
            return set().union(*(named(fields[0](one)) for one in given)) - {""}
        if callable(fields):                             # a function of the field, which may be one thing or a list
            found = set().union(*(named(fields(one)) for one in (*given, [whole])))
            return found - {""} or {""}
        return {""}
    return under(fields) - {""}


class WhatIsKept(unittest.TestCase):
    def test_none_of_the_words_people_wrote_and_nothing_with_no_fields(self):
        busy = mb.Busy()
        for pr in busy.prs.values():
            pr["body"] = f"{SECRET}\n\nFixes #10\nmore {SECRET}"
            pr["head"]["repo"] = {"full_name": mb.SHOP, "description": SECRET}
        for issue in busy.issues.values():
            issue["body"] = f"{SECRET}\n<!-- {SECRET} -->\n"
        for said in busy.comments.values():
            said[1]["body"] = SECRET
            said[0]["body"] += f"\n{SECRET}\n"
        for commits in busy.commits.values():
            for one in commits:
                one["commit"].update(message=SECRET, author={"email": f"{SECRET}@example.com"})
        for run in busy.runs + busy.ci:
            run.update(display_title=SECRET, head_commit={"message": SECRET})
        for said in busy.statuses.values():
            said.append({"id": 1, "context": "other", "state": "success", "description": SECRET, "created_at": mb.at(9), "target_url": f"https://ci.example/{SECRET}"})
        floor = Floor(busy)
        floor.reading()
        held = floor.held()
        self.assertGreater(len(held), 50)
        self.assertNotIn(SECRET, json.dumps(held))
        self.assertNotIn(SECRET, json.dumps(floor.table.get(KEY).value))
        self.assertFalse([path for path in held if path.startswith("contents/")])
        for path in held:
            self.assertTrue(copied.fields_of(path.removeprefix("final ")) or copied.fields_of(path.removeprefix("final "), copied.FINAL), path)

    def test_the_marks_are_where_they_were_and_cutting_twice_is_cutting_once(self):
        key = "0" * 32
        for body in ("words", f"{hoppers.DOOR}\n\nwords {hoppers.DOOR}", "<!-- factory-release-hold line=api -->", "a\n<!-- factory-release-hold line=api -->\nb",
                     "a\r\n\r\n<!-- factory-timer line=api -->\r\n", hoppers.builds_line(3) + "\nwords", key):
            once = copied.request_bones(body)
            self.assertEqual(copied.request_bones(once), once, body)
            self.assertNotIn("words", once)
        self.assertIsNone(copied.request_bones(None))

    def test_what_is_not_text_is_not_kept(self):
        for wrong in ({"words": SECRET}, [SECRET], 7, True):
            for cut in (copied.change_bones, copied.request_bones):
                self.assertIsNone(cut(wrong))
            self.assertEqual(copied.labels([{"name": wrong}]), [{"name": None}])
            self.assertNotIn(SECRET, copied.record_lines(wrong))
        self.assertEqual([copied.change_bones(""), copied.request_bones(""), copied.change_bones(None)], ["", "", None])

    def test_the_fields_kept_are_these_and_no_others(self):
        # TO ADD A FIELD here is to keep more of what people wrote or are: say so in docs/SERVERLESS.md, "The stored copy", too.
        user = ("user.id", "user.login", "user.type")
        change = {"auto_merge", "base.ref", "body", "closed_at", "commits", "created_at", "draft", "head.ref", "head.repo.full_name", "head.sha", "html_url", "labels.name", "merge_commit_sha",
                  "mergeable", "mergeable_state", "merged_at", "merged_by.id", "merged_by.login", "merged_by.type", "number", "state", "title", "updated_at", *user}
        request = {"body", "closed_at", "created_at", "html_url", "labels.name", "number", "pull_request", "state", "state_reason", "title", "updated_at", *user}
        self.assertEqual({shape.pattern: kept_of(fields) for shape, fields in copied.FIELDS + copied.FINAL}, {
            r"pulls\?.*": change, r"pulls/\d+": change, r"issues\?.*": request, r"issues/\d+": request,
            r"pulls/\d+/commits\?.*": {"sha", "commit.committer.date", "author.id", "author.login", "author.type"},
            r"issues/\d+/comments\?.*": {"id", "html_url", "created_at", "updated_at", "body", *user},
            r"issues/\d+/events\?.*": {"event", "label.name", "actor.login"},
            r"issues/comments/\d+": {"body"},
            rf"commits/{copied.SHA}/statuses\?.*": {"id", "context", "state", "created_at", "updated_at", "target_url", "description", "creator.id", "creator.login", "creator.type"},
            rf"commits/{copied.SHA}/check-runs\?.*": {"check_runs." + one for one in ("id", "name", "status", "conclusion", "started_at", "completed_at", "html_url", "check_suite.id")},
            r"actions/(workflows/[^/?]+/)?runs\?.*": {"workflow_runs." + one for one in (
                "id", "run_number", "run_attempt", "status", "conclusion", "event", "head_branch", "head_sha", "created_at", "run_started_at", "updated_at", "path", "html_url", "display_title",
                "triggering_actor.login", "actor.login", "pull_requests.number", "repository.full_name", "head_repository.full_name")},
            r"actions/runs/\d+/jobs\?.*": {"jobs." + one for one in ("id", "name", "status", "conclusion", "run_attempt", "completed_at", "steps.name", "steps.conclusion")},
            r"check-runs/\d+/annotations\?.*": {"title", "message"},
            r"collaborators/[^/]+/permission": {"permission"}, r"branches/[^/]+": {"commit.sha"}, r"commits\?path=.*": {"commit.committer.date"},
            rf"compare/{copied.SHA}\.\.\.{copied.SHA}": {"commits.commit.message"}, rf"commits/{copied.SHA}": {"commit.message"}})
        # and of the words that are not cut to a title: whose, or which
        self.assertNotIn("description", copied.commit_status({"context": "other", "description": SECRET}))
        self.assertEqual(copied.notes([{"title": "other", "message": SECRET}]), [])
        self.assertNotIn("display_title", copied.run({"event": "push", "display_title": SECRET}))
        self.assertEqual(copied.merges(f"{SECRET} (#7)\n\n{SECRET}"), "(#7)")

    def test_it_lapses_and_is_removed_whole(self):
        floor = Floor()
        floor.reading()
        item = floor.table.get(KEY)
        self.assertEqual(item.until, floor.clock() + 14 * 86_400)      # as docs/SERVERLESS.md and the hosting tool say. (With the feed: tests/test_feed.py)
        self.assertEqual(sorted(item.value), ["answers", "at", "format", "of", "whole"])
        copied.remove(floor.table, 1)
        self.assertFalse(floor.table.there(KEY))

    def test_a_very_large_one_leaves_the_largest_out_and_one_that_cannot_be_read_is_none(self):
        answers = {f"issues/{n}": ["t", os.urandom(n * 10).hex()] for n in range(1, 400)}
        text = copied.pack(answers)
        kept_ = copied.unpack(text)
        self.assertLessEqual(len(text), copied.PACKED)
        self.assertIn("issues/1", kept_)
        self.assertNotIn("issues/399", kept_)
        for bad in (None, "", "%%%", "aGVsbG8=", copied.pack({})[:-6]):
            self.assertRaises(ValueError, copied.unpack, bad)
        floor = Floor()
        floor.reading()
        floor.table.put(KEY, {**floor.table.get(KEY).value, "answers": "%%%"})
        self.assertGreater(floor.reading()[2], 100)      # everything is asked again (and, here, answered "not modified")


    def test_the_lists_of_changes_and_requests_are_left_out_last_and_how_many_were_is_said(self):
        lists = {name: ["t", os.urandom(30_000).hex()] for name in ("pulls?state=closed&sort=updated&direction=desc&per_page=100", "issues?state=open&per_page=100&page=1")}
        answers = {**lists, **{f"actions/runs/{n}/jobs?per_page=100": ["t", os.urandom(5_000).hex()] for n in range(60)}}
        text, out = copied.fitted(answers)
        kept_ = copied.unpack(text)
        self.assertLessEqual(lists.keys(), kept_.keys())
        self.assertEqual((out > 0, out), (True, len(answers) - len(kept_)))
        self.assertEqual(copied.fitted(lists)[1], 0)
        self.assertEqual(copied.unpack(copied.pack({name: ["t", os.urandom(200_000).hex()] for name in lists})), {})      # (even they, when nothing else is left)
        floor, said = Floor(), []
        floor.room.say = said.append
        with mock.patch.object(copied, "PACKED", 5_000):
            floor.reading(), floor.reading()
        floor.at[0] += 400
        floor.reading()
        for line in said:
            self.assertRegex(line, r"^Stored copy of 1: \d+ answers left out, too large\.$")
        counts = [int(line.split()[4]) for line in said]
        self.assertGreater(counts[0], 0)
        self.assertEqual(counts[-1], 0)                  # said again when it is so no longer, and only when it is another number
        self.assertTrue(all(one != after for one, after in zip(counts, counts[1:])), counts)
        self.assertNotIn(mb.SHOP, " ".join(said))

    def test_an_answer_too_large_to_keep_whole_is_in_the_copy_all_the_same(self):
        """GitHub's list of a hundred changes is some millions of bytes, most of them about the repository, once over for each. The copy needs few."""
        closed = "pulls?state=closed&sort=updated&direction=desc&per_page=100"
        with mock.patch.object(copied.kept, "MAX_BODY", 3_000):
            floor = Floor()
            self.assertGreater(len(json.dumps(floor.busy.answer(closed))), 3_000)
            first = floor.reading()[0]
            self.assertIn(closed, floor.held())
            self.assertFalse([key for key, (_, body, _) in floor.projects.reading_hub.store.kept.items() if len(body) > 3_000 and closed not in key])      # whole, it is kept nowhere
            floor.told(changes=[103])
            again, paid, free, asked = floor.reading()
            self.assertEqual((asked.count(closed), drawn(again)["closed"]), (1, drawn(first)["closed"]))
            self.assertLessEqual(paid, 5, asked)         # "not modified", and not charged
            floor.busy.prs[112].update(title="Another title", updated_at=mb.at(-9))
            floor.told(changes=[112])
            self.assertIn("Another title", json.dumps(floor.reading()[0]))
        with mock.patch.object(copied.kept, "MAX_BODY", 3_000):      # another copy of the server, just started, pays for none of it
            other = Floor(floor.busy, floor.table, at=floor.at[0])
            other.told()
            self.assertLessEqual(other.reading()[1], 5)


class WhoIsShownIt(unittest.TestCase):
    def setUp(self):
        self.floor = Floor()
        self.floor.reading()
        self.other = Floor(self.floor.busy, self.floor.table, at=self.floor.at[0])
        self.asked = []
        real = self.floor.table.get
        patch = mock.patch.object(self.floor.table, "get", lambda key: (self.asked.append(key), real(key))[1])
        patch.start()
        self.addCleanup(patch.stop)

    def test_somebody_github_does_not_let_in_is_shown_nothing_and_the_copy_is_not_even_read(self):
        self.other.busy.repo = None
        with self.assertRaises(app.CannotAnswer):
            self.other.reading()
        with self.assertRaises(app.CannotAnswer):
            self.other.room.copies.read(self.other.projects, mb.SHOP)
        self.assertEqual(self.asked, [])

    def test_somebody_who_may_only_read_neither_reads_nor_writes_it(self):
        # GitHub lets them in, and says which repository it is: what keeps them from the copy is that they may only read.
        before = json.dumps(self.floor.table.get(KEY).value)
        self.asked.clear()
        self.other.busy.repo["permissions"] = {"admin": False, "push": False, "pull": True}
        self.other.room.allowed = (*self.other.room.allowed, "read")
        self.other.projects._still_let_in(mb.SHOP)
        self.assertEqual((self.other.projects.standing, self.other.projects.repository[0]), ("read", 1))
        self.assertEqual(self.other.room.copies.read(self.other.projects, mb.SHOP), ({}, 0.0, 0.0))
        self.other.room.copies.write(self.other.projects, mb.SHOP, {}, 1.0, 1.0)
        with mock.patch.object(self.other.projects, "_through_the_copy", side_effect=AssertionError("a reader's reading goes nowhere near the copy")):
            self.assertTrue(self.other.reading()[0]["open"])                      # they have a floor, read from GitHub
        self.assertEqual(self.asked, [])
        self.assertEqual(json.dumps(self.floor.table.get(KEY).value), before)

    def test_one_made_when_the_repository_was_seen_by_others_or_had_another_name_is_not_used(self):
        self.other.busy.repo["private"] = True
        self.other.projects._still_let_in(mb.SHOP)
        public = self.other.projects.repository[1]
        for of in ([mb.SHOP, not public], ["example/before", public]):
            self.floor.table.put(KEY, {**self.floor.table.get(KEY).value, "of": of})
            self.assertEqual(self.other.room.copies.read(self.other.projects, mb.SHOP), ({}, 0.0, 0.0))
        self.floor.table.put(KEY, {**self.floor.table.get(KEY).value, "of": [mb.SHOP, public]})
        self.assertTrue(self.other.room.copies.read(self.other.projects, mb.SHOP)[0])

    def test_one_that_has_lapsed_is_not_there(self):
        self.other.at[0] += 14 * 86_400
        self.assertEqual(self.other.room.copies.read(self.other.projects, mb.SHOP), ({}, 0.0, 0.0))


class APersonsOwnRequests(unittest.TestCase):
    """(0.160.40) The list a person's Requests page last had, kept to show that person at once while GitHub is read."""
    LISTED = {"ready": True, "may": True, "today": 1, "per_day": 10, "talk_needs": "key", "requests": [
        {"number": 31, "title": "A banner", "url": "u", "status": "being built", "stage": "ready", "why": "it passed", "pr": 61, "head": "a" * 40, "may_cancel": True, "built": {"did": ["words of the builder"]}},
        {"number": 32, "title": "Another", "url": "u", "status": "stuck", "why": "it tried to change private/file.py"}]}

    def setUp(self):
        self.floor = Floor()
        self.floor.projects.deciding = True
        self.copies = self.floor.room.copies
        self.copies.keep_asks(self.floor.projects, mb.SHOP, 8, self.LISTED)

    def test_it_is_shown_cut_down_to_the_same_person_alone_and_lapses(self):
        kept = self.floor.projects.last_requests(mb.SHOP)
        self.assertEqual(kept, {"at": self.floor.clock(), "ready": True, "may": True, "today": 1, "per_day": 10, "requests": [
            {"number": 31, "title": "A banner", "url": "u", "status": "being built", "stage": "ready", "why": "it passed", "pr": 61}, {"number": 32, "title": "Another", "url": "u", "status": "stuck"}]})
        self.assertEqual(app.opening(self.floor.projects, mb.SHOP)["requests"], kept)
        self.assertIsNone(self.copies.last_asked(self.floor.projects, mb.SHOP, 9))
        self.copies.keep_asks(self.floor.projects, mb.SHOP, 9, {**self.LISTED, "requests": []})
        self.assertEqual([len(self.copies.last_asked(self.floor.projects, mb.SHOP, who)["requests"]) for who in (8, 9)], [2, 0])
        self.floor.at[0] += copied.ASKS
        self.assertIsNone(self.floor.projects.last_requests(mb.SHOP))

    def test_somebody_not_let_in_any_more_is_shown_none_and_it_goes_with_the_project(self):
        self.floor.busy.repo = None
        self.floor.projects.kept.clear()
        self.assertIsNone(self.floor.projects.last_requests(mb.SHOP))
        for gone in (lambda: copied.wipe(self.floor.table, [1]), lambda: copied.remove(self.floor.table, 1)):
            self.floor.table.put(copied.asks_of(1), {"x": 1})
            gone()
            self.assertIsNone(self.floor.table.get(copied.asks_of(1)))


class NothingIsDecidedFromTheCopy(slice_one.DecidedOnGitHubNotOnWhatIsKept):
    """[F1] Every one of the guards of 0.145.0 again, on a floor whose page is drawn through the copy."""

    def floor(self):
        with mock.patch.object(app, "Projects", self.copying):
            return super().floor()

    @staticmethod
    def copying(tokens, hub, histories, deciding, opener, clock, whoami):
        room = shared.Room(mb.SHOP, ("admin", "write"), store.Memory(clock), told.Place(), "h", "c", clock=clock, own_clock=clock)
        room.copies = copied.Copies(store.Memory(clock), clock)
        room.news = news.News(store.Memory(clock), clock=clock)      # wrong on purpose: nothing has come but a change that is not there
        news.leave(room.news.store, 1, clock(), about={"changes": [999]})
        return shared.Projects(tokens, hub=hub, deciding=deciding, opener=opener, clock=clock, whoami=whoami, room=room, entry_of=lambda: ENTRY)

    def test_what_a_press_reads_through_has_never_been_near_the_copy(self):
        floor = Floor(deciding=True)
        floor.reading()
        floor.reading()
        deciding = floor.projects.hubs[mb.SHOP]
        self.assertIsNot(deciding, floor.projects.reading_hub)
        self.assertEqual({key.split(" ", 1)[1] for key in deciding.store.kept}, {"", "contents/factory.yml"})

    def test_no_deciding_route_reaches_what_a_mark_holds(self):
        """The numbers in a mark are read by the page's reading alone: every press goes through with that way shut."""
        with mock.patch.object(news.News, "numbers_since", side_effect=AssertionError("a press read a mark's numbers")) as read:
            self.test_each_route_does_what_is_asked_when_github_agrees_with_what_was_shown()
            read.assert_not_called()
        found = set()
        for path in sorted((ROOT / "factory").glob("*.py")):
            for one in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(one, ast.FunctionDef) and any(isinstance(n, ast.Attribute) and n.attr == "numbers_since" for n in ast.walk(one)):
                    found.add((path.name, one.name))
        self.assertEqual(found, {("shared.py", "_through_the_copy"), ("shared.py", "page_reading")})      # (the one is inside the other)
        self.assertEqual([p.name for p in sorted((ROOT / "factory").glob("*.py")) if "what/{" in p.read_text(encoding="utf-8")], ["news.py"])

    def test_it_is_used_in_one_place(self):
        """Who loads the copy, and who uses it, in the whole package: a new one is a reviewed change to this list."""
        loads, uses = set(), set()

        def walk(node, path, where):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.ImportFrom) and child.level == 1 and "copied" in {a.name for a in child.names} | {child.module}:
                    loads.add((path.name, where))
                if isinstance(child, ast.Attribute) and child.attr in ("copies", "reading_hub"):
                    uses.add((path.name, where, child.attr))
                walk(child, path, child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else where)
        for path in sorted((ROOT / "factory").glob("*.py")):
            walk(ast.parse(path.read_text(encoding="utf-8")), path, "")
        # Widened by `_behind` on the owner's word of 1 January 2027: what the reader kept (docs/READER.md), through the same door (Copies.behind).
        # Widened by one use, on the owner's word of 31 December 2026 (in its docstring below): the function GitHub's deliveries come to.
        self.assertEqual(loads, {("app.py", "build"), ("shared.py", "_through_the_copy"), ("served.py", "main"), ("github_events.py", "forgetting_from"), ("reader.py", "")})
        self.assertEqual(uses, {("shared.py", "room_for", "copies"), ("shared.py", "__init__", "copies"),      # handed on
                                ("shared.py", "_read", "copies"), ("shared.py", "page_reading", "copies"),            # a page's reading
                                ("shared.py", "_kept_for", "copies"), ("shared.py", "forget", "copies"),        # whether there is one
                                ("shared.py", "my_requests", "copies"), ("shared.py", "last_requests", "copies"),      # a person's own requests as last listed, kept and shown to them alone
                                ("shared.py", "last_reading", "copies"),                                              # the list of projects, through the same door (Copies.behind)
                                ("shared.py", "_behind", "copies"),                                                    # the page, opened from the reader's reading
                                ("shared.py", "page_reading", "reading_hub"), ("shared.py", "renew", "reading_hub")})


    def test_what_hears_from_github_may_delete_a_copy_and_nothing_else(self):
        """The one public door with no sign-in. It may delete the stored copy of a project GitHub says was taken away, and
        never read, write or list one: `copied.wipe`, in one function, and the table is handed no further."""
        path = ROOT / "factory" / "github_events.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        used = {(where.name, child.attr) for where in ast.walk(tree) if isinstance(where, ast.FunctionDef) for child in ast.walk(where)
                if isinstance(child, ast.Attribute) and isinstance(child.value, ast.Name) and child.value.id == "copied"}
        self.assertEqual(used, {("forgetting_from", "wipe")})
        named = [where.name for where in ast.walk(tree) if isinstance(where, ast.FunctionDef) for child in ast.walk(where) if isinstance(child, ast.Constant) and child.value == "FACTORY_COPY"]
        self.assertEqual(set(named), {"forgetting_from"})
        inside = next(one for one in ast.walk(tree) if isinstance(one, ast.FunctionDef) and one.name == "forgetting_from")
        self.assertEqual([type(one.ctx).__name__ for one in ast.walk(inside) if isinstance(one, ast.Name) and one.id == "table"], ["Store", "Load"])      # made, and given to that alone


COPY = {"FACTORY_COPY": "dynamodb://factory-floor"}      # (the made-up AWS has one table)


class Settings(unittest.TestCase):
    refused = tl.Settings.refused

    def test_what_cannot_be_is_refused_at_start(self):
        self.refused("goes with --projects store", **COPY)
        self.refused("takes dynamodb://TABLE", FACTORY_PROJECTS="store", GITHUB_REPOSITORY=None, FACTORY_COPY="factory-copy")

    def test_a_listed_floor_given_one_has_it_and_one_that_is_not_loads_nothing(self):
        floor = tl.Floor(self, **COPY)
        mine = floor.sign_in()[2]
        floor.about(mine, tl.SHOP, "state")
        self.assertTrue(all(isinstance(room.copies, copied.Copies) for room in floor.copy.signins.rooms.values()))
        done = subprocess.run([sys.executable, "-c", "import sys; from factory import app, on_lambda, shared, served; print('factory.copied' in sys.modules)"], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "False"), done.stderr)

    def test_a_project_taken_off_takes_its_copy_with_it(self):
        tables = {"dynamodb://a": store.Memory(), "dynamodb://b": store.Memory()}
        tables["dynamodb://a"].put(served.key(mb.SHOP), served.record(mb.SHOP, 1, "always", True))
        tables["dynamodb://b"].put(KEY, {"format": 1})
        made = lambda where, environ, space=None: tables[where]      # noqa: E731
        with mock.patch("builtins.print"):
            self.assertEqual(served.main(["--store", "dynamodb://a", "--hosted", "https://floor.example", "--copy", "dynamodb://b", "remove", mb.SHOP], environ={}, make=made, sleep=lambda seconds: None), 0)
        self.assertFalse(tables["dynamodb://a"].there(served.key(mb.SHOP)) or tables["dynamodb://b"].there(KEY))


if __name__ == "__main__":
    unittest.main()
