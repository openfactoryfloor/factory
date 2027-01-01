"""Read only what changed (0.145.0): a reading of the floor asks GitHub conditionally, so what has not changed costs
nothing; asks nothing twice; does not ask again what has finished and cannot change; and what the floor keeps is
for showing only, never for deciding. Counted on a made-up busy project (tests/made_up_busy.py), never a real one."""
import collections
import contextlib
import io
import os
import unittest
from unittest import mock

import made_up_busy as mb
from factory import app, decide, events, intake, kept, review_gate

OPEN = list(range(100, 112))


class Floor:
    """One person's floor on the made-up busy project, reading through the real KeptHub over the made-up wire."""

    def __init__(self, busy=None, deciding=False):
        self.busy = busy or mb.Busy()
        self.wire = mb.GitHub(self.busy)
        self.at = [1000.0]
        real = app.status.gather
        self.timed = lambda: mock.patch.object(app.status, "gather", lambda *a, **k: real(*a, now=mb.NOW + app.datetime.timedelta(seconds=self.at[0] - 1000), **k))
        self.projects = app.Projects({mb.SHOP: "t"}, hub=lambda name, tok: kept.KeptHub(name, tok, kept.Store(), opener=self.wire),
                                     histories=lambda name: app.kept_history.History(), deciding=deciding, opener=self.wire,
                                     clock=lambda: self.at[0], whoami=lambda: {"login": "bob", "id": 8})

    def read(self, later=400):
        """A new reading, `later` seconds on: (charged, free, the paths asked). The reading's own time moves with the clock."""
        self.at[0] += later
        self.wire.asked.clear()
        self.projects.forget(mb.SHOP)
        with self.timed():
            self.projects.state(mb.SHOP)
        paid, free = self.wire.counted()
        return paid, free, list(self.wire.asked)


def kinds(paths):
    return collections.Counter(kept.path_kind(p) for p in paths)


class WhatAReadingCosts(unittest.TestCase):
    def test_a_second_reading_of_an_unchanged_project_costs_nothing(self):
        floor = Floor()
        first, _, asked = floor.read()
        self.assertGreater(first, 150)                               # the first reading reads everything once
        self.assertEqual(floor.wire.unknown, [])                    # (the made-up project answers everything a reading asks)
        paid, free, asked = floor.read()
        self.assertEqual(paid, 0)
        self.assertEqual(free, len(asked))                           # every question was asked, and answered "not modified"

    def test_after_one_comment_is_edited_only_what_that_needs_is_paid_for(self):
        floor = Floor()
        floor.read()
        floor.read()
        floor.busy.edit_comment(103, "Edited after all.")
        paid, free, asked = floor.read()
        charged = {p for p in asked} - set()
        self.assertEqual(paid, 3)
        # The change's comments, the list of open changes (its time moved), and the change itself (it has passed, so it is asked
        # whether it clashes): nothing else is paid for.
        self.assertLessEqual(paid, 3)
        self.assertIn("issues/103/comments?per_page=100&page=1", charged)

    def test_not_read_again_means_asked_again_for_everything_the_gates_decision_is_drawn_from(self):
        # [F2] Each open change's comments, its head's statuses and test results, and the change as GitHub lists it,
        # are asked at EVERY reading: conditionally (free when unchanged), never skipped on the strength of a time.
        floor = Floor()
        floor.read()
        _, _, asked = floor.read()
        for n in OPEN:
            head = floor.busy.prs[n]["head"]["sha"]
            for path in (f"issues/{n}/comments?per_page=100&page=1", f"pulls/{n}/commits?per_page=100&page=1",
                         f"commits/{head}/statuses?per_page=100&page=1", f"commits/{head}/check-runs?filter=latest&per_page=100&page=1"):
                self.assertIn(path, asked, path)
        self.assertIn("pulls?state=open&sort=created&direction=desc&per_page=100", asked)
        self.assertIn("contents/factory.yml", asked)                 # the factory file, every reading

    def test_an_unchanged_change_is_not_worked_out_again_and_an_edited_one_alone_is(self):
        floor = Floor()
        worked, real = [], events.pull_request_events

        def counting(out, gh, pr, *a, **k):
            worked.append(pr["number"])
            return real(out, gh, pr, *a, **k)
        with mock.patch.object(events, "pull_request_events", counting):
            floor.read()
            self.assertEqual(sorted(set(worked) & set(OPEN)), OPEN)
            worked.clear()
            floor.read()
            self.assertEqual([n for n in worked if n in OPEN], [])   # every answer "not modified": nothing worked out again
            floor.busy.edit_comment(103, "A record edited or withdrawn is seen.")
            worked.clear()
            floor.read()
            self.assertEqual([n for n in worked if n in OPEN], [103])

    def test_what_is_shown_after_an_unchanged_reading_is_what_was_shown_before(self):
        floor = Floor()
        floor.read()
        before = floor.projects.state(mb.SHOP)
        floor.read()
        after = floor.projects.state(mb.SHOP)
        floor_of = lambda s: ([(c["number"], c["stands"], c["tests"], c.get("clashes"), c["labels"], c["sent_back"], c["title"]) for c in s["open"]],      # noqa: E731
                              [c["number"] for c in s["accepted"]], [(ln["line"], (ln["now"] or {}).get("what"), (ln["now"] or {}).get("carries")) for ln in s["lines"]],
                              [[i["number"] for i in h["waiting"]] for h in s["hoppers"]["hoppers"]], s["summary"])
        self.assertEqual(floor_of(after), floor_of(before))         # the same floor (only how long ago things were has moved on)

    def test_a_status_that_moves_without_the_changes_time_moving_is_seen(self):
        floor = Floor()
        floor.read()
        n = 105                                                      # passed: ready to merge
        self.assertEqual(next(c for c in floor.projects.state(mb.SHOP)["open"] if c["number"] == n)["stands"], "ready")
        head = floor.busy.prs[n]["head"]["sha"]
        floor.busy.statuses[head].append({**floor.busy.statuses[head][-1], "id": 99, "created_at": mb.at(1), "state": "failure",
                                          "description": f"No independent review recorded for {head[:7]}"})
        floor.read()
        self.assertEqual(next(c for c in floor.projects.state(mb.SHOP)["open"] if c["number"] == n)["stands"], "waiting")

    def test_two_open_changes_sharing_a_head_both_see_its_status_move(self):
        # One head on two changes (one branch built on another): its statuses are asked once in a reading, and the answer
        # is new to both, not only to the one that asked first.
        busy = mb.Busy()
        shared = busy.prs[103]["head"]["sha"]
        busy.prs[105]["head"] = {"sha": shared, "ref": "change-105"}
        busy.commits[105] = busy.commits[105][:-1] + [busy.commits[103][-1]]
        busy.comments[105][0]["body"] = busy.comments[105][0]["body"].replace(busy.comments[105][0]["body"].split("sha=")[1].split(" ")[0], shared)
        floor = Floor(busy)
        floor.read()
        floor.read()
        stands = lambda: {c["number"]: c["stands"] for c in floor.projects.state(mb.SHOP)["open"] if c["number"] in (103, 105)}      # noqa: E731
        self.assertEqual(stands(), {103: "ready", 105: "ready"})
        busy.statuses[shared].append({**busy.statuses[shared][-1], "id": 99, "created_at": mb.at(1), "state": "failure",
                                      "description": f"No independent review recorded for {shared[:7]}"})
        floor.read()
        self.assertEqual(stands(), {103: "waiting", 105: "waiting"})

    def test_an_answer_shared_in_one_reading_is_new_to_every_change_that_asks_for_it(self):
        side = mb.GitHub(mb.Busy())
        hub = kept.KeptHub(mb.SHOP, "t", opener=side)
        hub.get("issues/10")                                         # held, with its tag
        side.busy.issues[10] = {**side.busy.issues[10], "title": "Other words"}
        reading = kept.Reading(hub)
        with reading.watching() as first:
            reading.get("issues/10")
        with reading.watching() as second:
            reading.get("issues/10")                                 # answered from the first, in the same reading
        self.assertEqual(([c for _, c in first], [c for _, c in second]), ([True], [True]))
        self.assertEqual(side.counted()[0], 2)                       # (asked of GitHub once in the reading, after the first time)

    def test_a_readings_tag_is_the_tag_of_the_answer_it_was_given_whatever_another_reading_was_told_since(self):
        side = mb.GitHub(mb.Busy())
        hub = kept.KeptHub(mb.SHOP, "t", opener=side)
        one, two = kept.Reading(hub), kept.Reading(hub)
        key = ("application/vnd.github+json", "issues/10")
        first = one.get("issues/10")
        tag = one.tag(key)
        side.busy.issues[10] = {**side.busy.issues[10], "title": "Other words"}
        self.assertEqual(two.get("issues/10")["title"], "Other words")      # the other reading, on the same hub, is told the new answer
        self.assertNotEqual(two.tag(key), tag)
        self.assertEqual((one.get("issues/10"), one.tag(key)), (first, tag))  # and this one keeps the answer, and the tag, it was given
        self.assertEqual(hub.store.get(key[0] + " " + key[1])[0], two.tag(key))      # (the hub's own now holds the newer)
        held = kept.Reading(hub)
        held.final("issues/10")
        self.assertEqual(held.tag(key), two.tag(key))                # a final answer is known by the tag it was held with

    def test_what_is_kept_for_a_change_is_tied_to_the_tags_of_the_answers_it_came_from(self):
        floor = Floor()
        floor.read()
        held = floor.projects.settled[mb.SHOP]["open"][103]
        self.assertTrue(held["asked"] and all(held["asked"].values()))      # every answer it was worked out from, by GitHub's tag
        held["asked"][next(iter(held["asked"]))] = 'W/"another answer"'      # what was kept no longer matches what is held for that address
        worked, real = [], events.pull_request_events
        with mock.patch.object(events, "pull_request_events", lambda out, gh, pr, *a, **k: (worked.append(pr["number"]), real(out, gh, pr, *a, **k))[1]):
            floor.read()
        self.assertEqual([n for n in worked if n in OPEN], [103])

    def test_a_reading_that_fails_part_way_leaves_nothing_kept_for_the_change_that_failed(self):
        floor = Floor()
        floor.read()
        floor.busy.edit_comment(103, "Edited.")
        real = floor.busy.answer
        floor.busy.answer = lambda path: (_ for _ in ()).throw(OSError("cut off")) if path.startswith("issues/103/comments") else real(path)
        with self.assertRaises(app.CannotAnswer):
            floor.read()
        kept_now = floor.projects.settled[mb.SHOP]["open"]
        self.assertNotIn(103, kept_now)                              # dropped before it was worked out again, and not put back
        self.assertIn(105, kept_now)                                 # the others worked out in that reading stand
        floor.busy.answer = real
        worked, real_events = [], events.pull_request_events
        with mock.patch.object(events, "pull_request_events", lambda out, gh, pr, *a, **k: (worked.append(pr["number"]), real_events(out, gh, pr, *a, **k))[1]):
            floor.read()
        self.assertEqual([n for n in worked if n in OPEN], [103])

    def test_the_factory_file_changing_works_every_change_out_again(self):
        floor = Floor()
        worked, real = [], events.pull_request_events
        floor.read()
        rules = mb.RULES
        with mock.patch.object(mb, "RULES", rules + "merge: squash\n"), \
                mock.patch.object(events, "pull_request_events", lambda out, gh, pr, *a, **k: (worked.append(pr["number"]), real(out, gh, pr, *a, **k))[1]):
            floor.read()
        self.assertEqual(sorted(set(worked) & set(OPEN)), OPEN)

    def test_a_push_elsewhere_costs_only_the_answers_that_carry_the_repositorys_own_fields(self):
        # A pull request as GitHub gives it carries the whole repository (when it was last pushed to, its counts): any
        # push changes it. Only the two lists, and the changes that have passed (asked whether they clash), are paid for.
        floor = Floor()
        floor.read()
        floor.read()
        floor.busy.push()
        paid, _, asked = floor.read()
        ready = [n for n in OPEN if (n - 100) % 3 != 1]
        self.assertEqual(paid, 2 + len(ready))
        self.assertNotIn("commits/SHA/status", kinds(asked))        # GitHub's combined status carries the repository too: not asked at all

    def test_nothing_is_asked_twice_in_one_reading(self):
        floor = Floor()
        _, _, asked = floor.read()
        self.assertEqual([p for p, n in collections.Counter(asked).items() if n > 1], [])

    def test_a_finished_runs_jobs_are_not_asked_again_and_a_run_run_again_is(self):
        floor = Floor()
        _, _, asked = floor.read()
        self.assertEqual(kinds(asked)["actions/runs/N/jobs"], 10)
        _, _, asked = floor.read()
        self.assertEqual(kinds(asked)["actions/runs/N/jobs"], 0)     # a finished attempt's jobs cannot change: held, not asked
        run = floor.busy.runs[3]
        run.update(run_attempt=2, updated_at=mb.at(1))               # run again, and finished again
        _, _, asked = floor.read()
        self.assertEqual([p for p in asked if p.startswith("actions/runs/") and "/jobs" in p], [f"actions/runs/{run['id']}/jobs?per_page=100"])

    def test_an_unchanged_reading_across_the_turn_of_an_hour_costs_nothing(self):
        # The lists asked with a time in them are asked from the start of the day: their addresses do not turn with the
        # hour (in 0.145.0 they did, and every page of the week's runs was paid for again once an hour).
        floor = Floor()
        floor.at[0] = 1000 + 35 * 60 - 400                           # readings at 12:55:00 and 13:01:40 by the project's clock
        floor.read()
        paid, free, asked = floor.read()
        self.assertEqual(paid, 0)
        self.assertEqual(free, len(asked))

    def test_across_midnight_only_the_new_days_addresses_are_paid_for(self):
        floor = Floor()
        floor.at[0] = 1000 + (11 * 60 + 35) * 60 - 400               # 23:55:00, then 00:01:40, by the project's clock
        floor.read()
        paid, _, asked = floor.read()
        timed = [p for p in asked if p.startswith("actions/runs?") or p.startswith("issues?state=closed")]
        self.assertTrue(0 < paid <= len(timed), (paid, timed))      # once a day: the new day's addresses, and nothing else

    def test_lists_asked_with_a_time_in_them_are_asked_at_an_address_that_stays(self):
        floor = Floor()
        _, _, first = floor.read()
        _, _, again = floor.read(later=60)
        timed = [p for p in first if p.startswith("actions/runs?") or p.startswith("issues?state=closed")]
        self.assertTrue(timed)
        self.assertEqual([p for p in again if p.startswith("actions/runs?") or p.startswith("issues?state=closed")], timed)

    def test_the_log_line_of_an_unchanged_reading_says_nothing_was_charged(self):
        with mock.patch.dict(os.environ, {kept.MEASURE: "1"}):
            floor = Floor()
            floor.read()
            said = io.StringIO()
            with contextlib.redirect_stderr(said):
                floor.read()
        self.assertRegex(said.getvalue(), r"Reading of example/shop: 0 charged, \d+ free \(not modified\)")


class HowOldAReadingMayBe(unittest.TestCase):
    def report(self, idle_minutes):
        return {"as_of": "2026-03-10T12:00:00Z", "open": [{"last": (app.datetime.datetime(2026, 3, 10, 12, 0) - app.datetime.timedelta(minutes=idle_minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")}]}

    def test_the_server_decides_from_how_busy_the_project_is(self):
        self.assertEqual(app.kept_for(self.report(5)), app.QUICK_SECONDS)
        self.assertEqual(app.kept_for(self.report(3 * 60)), app.KEPT_SECONDS)
        self.assertEqual(app.kept_for(self.report(2 * 24 * 60)), app.QUIET_SECONDS)
        self.assertEqual(app.kept_for({"as_of": "x"}), app.KEPT_SECONDS)

    def test_and_never_so_often_that_readings_would_spend_more_than_their_share_of_the_allowance(self):
        dear = {"last_reading": {"paid": 200}, "allowance": {"limit": 5000}}
        self.assertEqual(app.kept_for(self.report(5), dear), 200 * 3600 / (app.READING_SHARE * 5000))
        self.assertEqual(app.kept_for(self.report(5), {"last_reading": {"paid": 0}}), app.QUICK_SECONDS)       # an unchanged reading costs nothing
        self.assertEqual(app.kept_for(self.report(5), {"last_reading": {"paid": 10 ** 6}}), 3600)

    def test_a_busy_projects_reading_is_taken_again_after_a_minute_and_not_before(self):
        floor = Floor()
        floor.read()
        floor.read()
        floor.wire.counted()
        floor.at[0] += 30
        floor.projects.state(mb.SHOP)
        self.assertEqual(floor.wire.counted(), (0, 0))               # half a minute: the reading is handed out again, GitHub not asked
        floor.at[0] += 40
        floor.projects.start = lambda work: work()
        floor.projects.state(mb.SHOP)
        self.assertGreater(sum(floor.wire.counted()), 0)             # past the minute: GitHub is asked again (and it costs nothing)


class HasItChanged(unittest.TestCase):
    def test_the_answer_stays_while_nothing_is_newer_and_moves_when_a_reading_is(self):
        floor = Floor()
        self.assertEqual(floor.projects.version(mb.SHOP), {"version": None, "reading": False, "failed": False})      # nothing read yet: the page asks for the state
        floor.read()
        floor.wire.counted()
        floor.wire.asked.clear()
        floor.at[0] += 5
        one = floor.projects.version(mb.SHOP)
        floor.at[0] += 5
        self.assertEqual(floor.projects.version(mb.SHOP), one)
        self.assertEqual((floor.wire.asked, floor.wire.counted()), ([], (0, 0)))      # answered from what the server holds: GitHub is not asked
        floor.read()
        floor.at[0] += 5
        self.assertNotEqual(floor.projects.version(mb.SHOP)["version"], one["version"])

    def test_a_reading_too_old_for_how_busy_the_project_is_is_begun_behind_the_answer(self):
        floor = Floor()
        floor.read()
        floor.read()                                                 # (the first reading read everything: one that costs nothing is the one kept a minute)
        begun = []
        floor.projects.start = begun.append
        floor.at[0] += 90                                            # busy: a reading is kept a minute
        said = floor.projects.version(mb.SHOP)
        self.assertEqual((len(begun), said["reading"]), (1, True))

    def test_one_session_is_answered_from_memory_when_it_asks_again_at_once(self):
        floor = Floor()
        floor.read()
        floor.at[0] += 5
        floor.projects.version(mb.SHOP)
        with mock.patch.object(floor.projects, "_report", side_effect=AssertionError("asked again within the limit")), \
                mock.patch.object(floor.projects, "_still_let_in", side_effect=AssertionError("asked again within the limit")):
            floor.at[0] += app.VERSION_EVERY / 2
            floor.projects.version(mb.SHOP)

    def test_the_state_carries_the_word_the_check_gives_for_it(self):
        floor = Floor()
        floor.read()
        floor.at[0] += 5
        self.assertEqual(floor.projects.state(mb.SHOP)["version"], floor.projects.version(mb.SHOP)["version"])

    def test_somebody_not_let_in_is_answered_as_for_a_project_that_does_not_exist(self):
        floor = Floor()
        floor.read()
        for where in ("state", "version"):
            self.assertEqual(app.answer(floor.projects, f"/api/v1/projects/example/other/{where}", {}),
                             (404, {"error": "This server does not answer for that project."}))
        # Behind a door, a person GitHub no longer lets in: the version is refused in the very words the state is.
        floor.projects._still_let_in = mock.Mock(side_effect=app.CannotAnswer("GitHub no longer lets you in to this project, so this factory is no longer open to you. Sign out."))
        floor.at[0] += 10
        self.assertEqual(app.answer(floor.projects, "/api/v1/projects/example/shop/version", {}), app.answer(floor.projects, "/api/v1/projects/example/shop/state", {}))


class DecidedOnGitHubNotOnWhatIsKept(unittest.TestCase):
    """[F1] Each deciding route, with the floor's kept reading wrong on purpose: GitHub's answer at the press decides."""

    def floor(self):
        busy = mb.Busy()
        busy.runs.append({**busy.runs[-1], "id": 5100, "run_number": 60, "event": "push", "head_sha": mb.sha(9100, 0), "created_at": mb.at(50),
                          "run_started_at": mb.at(50), "updated_at": mb.at(45)})      # the newest release run: held for a person
        floor = Floor(busy, deciding=True)
        floor.read()
        floor.wire.wrote.clear()
        floor.at[0] += 5                                             # the kept reading is young: it is what the page shows
        return floor

    def press(self, floor, what, asked, now=0.0):
        """`now`: how long after the made-up project's own time it is pressed."""
        with mock.patch.object(decide, "_now", lambda: mb.NOW.timestamp() + now):
            return floor.projects.act(mb.SHOP, what, asked)

    def seen(self, floor, request=10):
        """What the page sends of what it showed: the request's own time as shown with it (a go-ahead), the held release
        as shown (a release)."""
        shown = floor.projects.state(mb.SHOP)
        held = next(ln for ln in shown["lines"] if ln["line"] == "api")["now"]
        item = next((i for h in shown["hoppers"]["hoppers"] for i in h["waiting"] if i["number"] == request), {})
        return {"updated": item.get("updated")}, {"held": {"when": held["when"], "carries": held["carries"]}}

    def shown(self, floor, number):
        return next(c for c in floor.projects.state(mb.SHOP)["open"] if c["number"] == number)

    def test_each_route_does_what_is_asked_when_github_agrees_with_what_was_shown(self):
        floor = self.floor()
        self.assertEqual(self.shown(floor, 105)["stands"], "ready")
        self.press(floor, "merge", {"change": 105})
        self.assertEqual(floor.wire.wrote[-1][:2], ("PUT", "pulls/105/merge"))
        request, release = self.seen(floor)
        self.press(floor, "go-ahead", {"request": 10, **request})
        self.assertEqual(floor.wire.wrote[-1][:2], ("POST", "issues/10/labels"))
        self.press(floor, "release", {"line": "api", **release})
        self.assertEqual(floor.wire.wrote[-1][:2], ("POST", "actions/workflows/deploy.yml/dispatches"))

    def refused(self, floor, what, asked, words):
        with self.assertRaises(decide.Refused) as said:
            self.press(floor, what, asked)
        self.assertIn(words, str(said.exception))
        self.assertEqual(floor.wire.wrote, [])                       # nothing was sent

    def test_merge_a_change_shown_as_passed_whose_record_was_withdrawn(self):
        # (0.160.9) Whether it still passes is asked of GitHub at the press, so nothing is sent: not every project has a rule
        # of GitHub's that would refuse it.
        floor = self.floor()
        head = floor.busy.prs[105]["head"]["sha"]
        floor.busy.comments[105] = floor.busy.comments[105][1:]      # the record deleted, and the gate said so
        floor.busy.statuses[head].append({**floor.busy.statuses[head][-1], "id": 99, "created_at": mb.at(1), "state": "failure",
                                          "description": f"No independent review recorded for {head[:7]}"})
        self.assertEqual(self.shown(floor, 105)["stands"], "ready")  # the kept reading still says passed
        with self.assertRaises(decide.Refused) as said:
            self.press(floor, "merge", {"change": 105})
        self.assertIn("has not passed everything it must", str(said.exception))
        self.assertEqual(floor.wire.wrote, [])

    def test_merge_what_githubs_own_rules_refuse(self):
        # GitHub is still the lock: what passes is sent at the head shown, and when GitHub refuses it that is what the person is told.
        floor = self.floor()
        floor.wire.refuse[("PUT", "pulls/105/merge")] = 405
        with self.assertRaises(decide.Refused) as said:
            self.press(floor, "merge", {"change": 105})
        self.assertIn("GitHub refused", str(said.exception))
        self.assertEqual([w[:2] for w in floor.wire.wrote], [("PUT", "pulls/105/merge")])
        self.assertEqual(floor.wire.wrote[0][2]["sha"], floor.busy.prs[105]["head"]["sha"])       # exactly the version shown, or nothing

    def test_merge_a_change_that_is_not_as_the_page_showed_it(self):
        """Another version, closed, onto another branch, or GitHub not answering: nothing is sent."""
        for wrong in ({"head": {"sha": "d" * 40, "ref": "change-105"}}, {"state": "closed"}, {"base": {"ref": "elsewhere"}}, None):
            floor = self.floor()
            if wrong:
                floor.busy.prs[105].update(wrong)
            with self.assertRaises(decide.Refused), mock.patch.object(events, "head_review_events", side_effect=OSError("made up")) if wrong is None else contextlib.nullcontext():
                self.press(floor, "merge", {"change": 105})
            self.assertEqual(floor.wire.wrote, [], wrong)

    def merged(self, change, now=0.0):
        """(what was sent, what the person is told) of a merge of #105, after `change(the project, its version, its last status, its record)`."""
        floor = self.floor()
        head = floor.busy.prs[105]["head"]["sha"]
        change(floor.busy, head, floor.busy.statuses[head], floor.busy.comments[105])
        try:
            self.press(floor, "merge", {"change": 105}, now)
            return [w[:2] for w in floor.wire.wrote], ""
        except decide.Refused as e:
            self.assertEqual(floor.wire.wrote, [])
            return [], str(e)

    def test_merge_another_version_that_has_itself_passed(self):
        def pushed(busy, head, statuses, comments):
            new = "d" * 40
            busy.prs[105]["head"] = {"sha": new, "ref": "change-105"}
            busy.checks[new] = busy.checks[head]
            busy.statuses[new] = [{**statuses[-1], "id": 90, "created_at": mb.at(1), "description": f"Review record for {new[:7]} says pass"}]
            comments.append({**comments[0], "id": 91, "created_at": mb.at(2), "updated_at": mb.at(2), "body": comments[0]["body"].replace(head, new)})
        self.assertIn(decide.CHANGED, self.merged(pushed)[1])        # what the person looked at is what is merged, or nothing

    def test_merge_what_clashes_since(self):
        self.assertIn("clashes with what has been merged since", self.merged(lambda busy, *_: busy.prs[105].update(mergeable=False))[1])

    def test_merge_while_something_is_happening_to_it(self):
        """Within this second, or before the review gate has said again what it makes of the records: to be pressed again."""
        soon = (app.datetime.datetime.now(app.datetime.timezone.utc) + app.datetime.timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        says = lambda verdict, **more: lambda busy, head, statuses, comments: comments.append({**comments[0], "id": 92, "created_at": mb.at(1), "updated_at": mb.at(1), "body": f"<!-- independent-review sha={head} verdict={verdict} -->", **more})      # noqa: E731

        def edited(words, to, at=mb.at(1)):
            return lambda busy, head, statuses, comments: comments[0].update(body=comments[0]["body"].replace(words, to), updated_at=at)
        status = lambda **more: lambda busy, head, statuses, comments: statuses.append({**statuses[-1], "id": 99, "created_at": mb.at(1), **more})      # noqa: E731
        for name, change in {
                "a status of this second": status(created_at=soon, state="failure", description="Review of it has open findings"), "the gate is at work": status(state="pending", description=review_gate.JUDGING),
                "its record deleted": lambda busy, head, statuses, comments: comments.pop(0), "its record edited into findings": edited("verdict=pass", "verdict=findings"),
                "its record edited into none": edited("independent-review", "x"), "its record made another version's": edited("sha=cafe", "sha=beef"), "findings recorded since": says("findings"),
                "an older record edited into findings": lambda *a: (says("pass", created_at=mb.at(97), updated_at=mb.at(97))(*a), edited("verdict=pass", "verdict=findings")(*a))}.items():
            with self.subTest(name):
                self.assertEqual(self.merged(change), ([], decide.JUST_NOW))
        judged = lambda *a: (says("findings")(*a), status(created_at=mb.at(2), state="failure", description="Review of it has open findings")(*a))      # noqa: E731
        self.assertIn("has not passed everything it must", self.merged(judged)[1])      # what the gate has said stands in its own words
        sent = [("PUT", "pulls/105/merge")]
        for name, change in {
                "its record's words mended": edited("Looked at it", "Looked at it twice"), "passed once more": says("pass"), "findings of another version": says("findings", body=f"<!-- independent-review sha={'b' * 40} verdict=findings -->"),
                "findings the gate has judged since": lambda *a: (says("findings", created_at=mb.at(99), updated_at=mb.at(99))(*a)),
                "no review was needed, so there is no record": lambda busy, head, statuses, comments: (comments.pop(0), statuses[-1].update(description="No code changed: no independent review needed")),
                "the record is of another change on the same commit": lambda busy, head, statuses, comments: (comments.pop(0), statuses[-1].update(description="#7 into main: " + statuses[-1]["description"]))}.items():
            with self.subTest(name):
                self.assertEqual(self.merged(change), (sent, ""))

    STRANGER = {"user": {"login": "mallory", "type": "User", "id": 66}, "author_association": "NONE"}

    def says(self, written, edited=None, judged=None, by=None, **more):
        """Findings recorded on #105, by a stranger where not said; then the gate's "pass" once more, where `judged` says when."""
        def change(busy, head, statuses, comments):
            busy.may.setdefault("mallory", {"permission": "read"})
            comments.append({**comments[0], "id": 92, "created_at": mb.at(written), "updated_at": mb.at(written if edited is None else edited),
                             "body": f"<!-- independent-review sha={head} verdict=findings -->", **(self.STRANGER if by is None else by), **more})
            if judged is not None:
                statuses.append({**statuses[-1], "id": 99, "created_at": mb.at(judged)})
        return change

    HELD, SENT = ([], decide.JUST_NOW), ([("PUT", "pulls/105/merge")], "")

    def test_a_strangers_findings_hold_a_merge_up_for_ten_minutes(self):
        """Anybody may write a comment of that shape, and a run of the gate may be missed: a stranger cannot stop a change for good so."""
        says, held, sent, second = self.says, self.HELD, self.SENT, 1 / 60
        for name, change, now, right in (
                ("just short of ten minutes", says(0), 599.9, held), ("ten minutes", says(0), 600, sent), ("long after", says(0), 86_400, sent),
                ("in the gate's own second", says(1, judged=1), 0, held), ("in it, ten minutes on", says(1, judged=1), 540, sent), ("in it, just short of them", says(1, judged=1), 539, held),
                ("a second before the gate's word", says(1 + second, judged=1), 0, sent), ("a second after it", says(1, judged=1 + second), 0, held),
                ("old, and edited since", says(60, edited=1), 0, held), ("old, and edited ten minutes ago", says(60, edited=10), 0, sent),
                ("by a clock behind GitHub's", says(0), -3600, held), ("with no time that can be read", says(1, updated_at="x"), 86_400, held),
                ("with no word of an edit", says(1, updated_at=None), 0, held), ("two, one of them young", lambda *a: (says(30)(*a), says(1)(*a)), 0, held)):
            with self.subTest(name):
                self.assertEqual(self.merged(change, now), right)
        for name, change in (("its record deleted", lambda busy, head, statuses, comments: comments.pop(0)), ("its record edited into findings", lambda busy, head, statuses, comments: comments[0].update(body=comments[0]["body"].replace("verdict=pass", "verdict=findings"), updated_at=mb.at(1))),
                             ("the gate is at work", lambda busy, head, statuses, comments: statuses.append({**statuses[-1], "id": 99, "created_at": mb.at(1), "state": "pending", "description": review_gate.JUDGING}))):
            with self.subTest(name):                     # none of these ends by itself
                self.assertEqual(self.merged(change, 86_400), held)
        judged = lambda *a: (says(60)(*a), a[2].append({**a[2][-1], "id": 99, "created_at": mb.at(59), "state": "failure", "description": "Review of it has open findings"}))      # noqa: E731
        self.assertIn("has not passed everything it must", self.merged(judged, 86_400)[1])      # the gate's word, however old
        self.assertLess(abs(decide._now() - app.datetime.datetime.now(app.datetime.timezone.utc).timestamp()), 60)      # the time of day, as GitHub's times are: not a clock from when the floor began

    def test_findings_the_gate_would_count_hold_a_merge_up_until_it_has_spoken(self):
        """By the gate's own rule for whose records count: its run may be waiting, or lost, for longer than ten minutes."""
        says, held, sent = self.says, self.HELD, self.SENT
        who = lambda login, kind="User", association="NONE": {"user": {"login": login, "type": kind, "id": 70}, "author_association": association}      # noqa: E731

        def may(change, **answers):
            return lambda busy, *a: (change(busy, *a), busy.may.update(answers))
        rules = mb.RULES.replace("    standard: docs", "    automatic: {account: 'github-actions[bot]', passes: [code]}\n    standard: docs")
        for name, change, right in (
                ("the reviewer", says(0, by={}), held), ("the owner, who is not looked up", may(says(0, by=who("olga", association="OWNER")), olga=None), held),
                ("a writer GitHub calls a contributor", says(0, by=who("wes", association="CONTRIBUTOR")), held),
                ("somebody with an admin's rights", may(says(0, by=who("ada")), ada={"permission": "admin"}), held),
                ("a member who can only read", may(says(0, by=who("rita", association="MEMBER")), rita={"permission": "read"}), sent),
                ("somebody who may do nothing here", may(says(0, by=who("ned")), ned={"permission": "none"}), sent),
                ("a stranger, and a writer before them", lambda *a: (says(1, by={})(*a), says(0)(*a)), held),
                ("a stranger, and a writer after them", lambda *a: (says(1)(*a), says(0, by={})(*a)), held),
                ("the automatic reviewer", may(says(0, by=who(mb.BOT, "Bot")), **{"github-actions%5Bbot%5D": None}), held),
                ("a person with a name like its", may(says(0, by=who("github-actions")), **{"github-actions": {"permission": "read"}}), sent),
                ("an account GitHub no longer knows", may(says(0, by=who("gone")), gone=None), sent), ("no account at all", says(0, by={"user": None, "author_association": "NONE"}), sent)):
            for now in (600, 86_400 * 30):
                with self.subTest(name, now=now), mock.patch.object(mb, "RULES", rules):
                    self.assertEqual(self.merged(change, now), right)
        for answer in ({}, {"permission": None}, [], "write"):
            with self.subTest("an answer that does not say", answer=answer):
                self.assertEqual(self.merged(may(says(0), mallory=answer), 600), ([], self.NOT_ASKED))

    NOT_ASKED = "GitHub could not be asked how that change stands just now, so nothing was sent. Try again in a moment."

    def test_and_nothing_is_sent_when_github_cannot_be_asked_who_may_write(self):
        real = mb.GitHub.__call__
        for wrong in (403, 429, OSError("made up")):
            def call(wire, req, timeout=None, wrong=wrong):
                if "/collaborators/mallory/" in req.full_url:
                    raise wrong if isinstance(wrong, OSError) else app.urllib.error.HTTPError(req.full_url, wrong, "No", {}, io.BytesIO(b""))
                return real(wire, req, timeout)
            with self.subTest(wrong), mock.patch.object(mb.GitHub, "__call__", call):
                self.assertEqual(self.merged(self.says(0), 600), ([], self.NOT_ASKED))

    def test_a_send_back_from_the_floor_holds_whatever_becomes_of_the_gates_run(self):
        floor = self.floor()
        self.press(floor, "send-back", {"change": 105, "reason": "Please round the total."})
        body = floor.wire.wrote.pop()[2]["body"]
        floor.busy.comments[105].append({"id": 93, "created_at": mb.at(0), "updated_at": mb.at(0), "user": {"login": "bob", "type": "User", "id": 8}, "author_association": "CONTRIBUTOR", "html_url": "", "body": body})
        with self.assertRaisesRegex(decide.Refused, "Something has just happened"):
            self.press(floor, "merge", {"change": 105}, 86_400)
        self.assertEqual(floor.wire.wrote, [])

    def test_who_may_write_is_asked_only_when_findings_might_lapse_and_once_for_each_account(self):
        says = self.says
        for name, change, now, asked in (("no findings", lambda *a: None, 600, 0), ("young", says(0), 0, 0), ("the gate has read them", says(5, judged=1), 86_400, 0),
                                         ("a stranger's", says(0), 600, 1), ("three of a stranger's", lambda *a: [says(k)(*a) for k in (0, 1, 2)], 600, 1),
                                         ("the pass is gone as well", lambda busy, head, statuses, comments: (comments.pop(0), comments.append({**comments[0], "body": "words"}), says(0)(busy, head, statuses, comments)), 600, 0)):
            with self.subTest(name):
                floor = self.floor()
                head = floor.busy.prs[105]["head"]["sha"]
                change(floor.busy, head, floor.busy.statuses[head], floor.busy.comments[105])
                floor.wire.asked.clear()
                try:
                    self.press(floor, "merge", {"change": 105}, now)
                except decide.Refused:
                    pass
                self.assertEqual(len([p for p in floor.wire.asked if p.startswith("collaborators/mallory/")]), asked)

    def test_a_merge_asks_the_same_of_a_change_of_thirty_commits(self):
        """Its newest version alone: four questions, and what every press asks besides."""
        asked = {}
        for commits in (1, 4, 30):
            floor = Floor(mb.Busy(commits_each=commits), deciding=True)
            floor.read()
            floor.at[0] += 5
            floor.wire.asked.clear()
            self.press(floor, "merge", {"change": 105})
            asked[commits] = kinds(floor.wire.asked)
        about = {kind: n for kind, n in asked[30].items() if kind.startswith(("pulls", "issues", "commits"))}
        self.assertEqual((asked[1], asked[4], sum(asked[30].values())), (asked[30], asked[30], 10))
        self.assertEqual(sum(about.values()), 6, about)              # its change, comments, statuses and tests; then the merge, and what the note of it reads

    def test_what_is_read_for_a_merge_says_of_the_newest_version_what_a_whole_reading_does(self):
        floor = self.floor()
        cfg, gh = floor.projects._config(mb.SHOP), kept.KeptHub(mb.SHOP, "t", kept.Store(), opener=floor.wire)
        seen = set()
        for n, pr in floor.busy.prs.items():
            whole = app.status.as_open(pr, events.export(gh, cfg, [n], settle=1), mb.SHOP)
            alone = app.status.as_open(pr, decide.newest_now(gh, cfg, pr), mb.SHOP)
            self.assertEqual(*({k: one[k] for k in ("stands", "since", "tests", "labels", "draft")} for one in (whole, alone)), n)
            seen.add(whole["stands"])
        self.assertGreater(len(seen), 1)

    def test_accept_on_the_request_page_reads_the_same(self):
        """Its newest version alone, and refused while something is happening to it (intake.Page.fresh_change)."""
        floor = Floor(mb.Busy(commits_each=30))
        gh, page, pr = kept.KeptHub(mb.SHOP, "t", kept.Store(), opener=floor.wire), intake.Page(mb.SHOP), floor.busy.prs[105]
        floor.wire.asked.clear()
        self.assertEqual(page._change(gh, floor.projects, pr, True)["stands"], "ready")
        self.assertEqual([p for p in floor.wire.asked if p.startswith(("pulls", "issues", "commits"))], [p for p in floor.wire.asked if "comments" in p or pr["head"]["sha"] in p])
        floor.busy.comments[105].pop(0)
        with self.assertRaisesRegex(intake.PageRefused, "Try again in a moment"):
            page._change(gh, floor.projects, pr, True)
        self.assertEqual(page._change(gh, floor.projects, pr)["stands"], "ready")      # (to send it back or to show it: as before)

    def test_send_back_a_change_that_has_a_newer_version_holds_only_the_version_shown(self):
        floor = self.floor()
        shown = floor.busy.prs[105]["head"]["sha"]
        floor.busy.prs[105]["head"] = {"sha": "d" * 40, "ref": "change-105"}
        self.press(floor, "send-back", {"change": 105, "reason": "Please round the total."})
        (method, path, body), = floor.wire.wrote
        self.assertTrue(body["body"].startswith(f"<!-- independent-review sha={shown} verdict=findings -->"))      # the gate reads it for that version alone

    def test_take_out_of_the_bin_what_github_no_longer_has_there(self):
        floor = self.floor()
        floor.busy.issues[11]["labels"] = [{"name": "feature"}, {"name": "factory-bin"}]
        floor.read()
        floor.at[0] += 5
        floor.wire.wrote.clear()
        self.assertIn(11, [i["number"] for i in floor.projects.state(mb.SHOP)["hoppers"]["bin"]["items"]])
        floor.wire.refuse[("DELETE", "issues/11/labels/factory-bin")] = 404      # taken out on GitHub meanwhile: GitHub says so
        with self.assertRaises(decide.Refused) as said:
            self.press(floor, "unbin", {"item": 11})
        self.assertIn("GitHub refused", str(said.exception))

    def test_bin_is_what_github_does_with_the_label(self):
        floor = self.floor()
        floor.wire.refuse[("POST", "issues/105/labels")] = 403      # no longer allowed to: GitHub's answer decides
        with self.assertRaises(decide.Refused):
            self.press(floor, "bin", {"change": 105, "reason": "Not wanted."})
        self.assertEqual([w[:2] for w in floor.wire.wrote], [("POST", "issues/105/labels")])      # and the reason is not posted

    def test_release_what_is_shown_as_held_and_has_gone_out_since(self):
        floor = self.floor()
        self.assertEqual(next(ln for ln in floor.projects.state(mb.SHOP)["lines"] if ln["line"] == "api")["now"]["what"], "held")
        floor.busy.runs.append({**floor.busy.runs[-1], "id": 5101, "run_number": 61, "event": "workflow_dispatch", "created_at": mb.at(2),
                                "run_started_at": mb.at(2), "updated_at": mb.at(1)})      # somebody released it on GitHub
        self.refused(floor, "release", {"line": "api", **self.seen(floor)[1]}, "Nothing is held on that line on GitHub now")

    def test_a_release_pressed_twice_is_started_once_and_a_later_hold_may_be_started(self):
        # GitHub goes on listing the hold as held until the new run appears: a second press is refused in plain words.
        floor = self.floor()
        _, release = self.seen(floor)
        self.press(floor, "release", {"line": "api", **release})
        floor.at[0] += 3
        with self.assertRaises(decide.Refused) as said:
            self.press(floor, "release", {"line": "api", **release})
        self.assertIn("so the release was not started again", str(said.exception))
        self.assertEqual([w[1] for w in floor.wire.wrote], ["actions/workflows/deploy.yml/dispatches"])
        # A later hold on the same line is its own: started at once.
        floor.busy.runs.append({**floor.busy.runs[-1], "id": 5102, "run_number": 62, "head_sha": mb.sha(9102, 0), "created_at": mb.at(5),
                                "run_started_at": mb.at(5), "updated_at": mb.at(4)})
        floor.read(later=60)
        floor.at[0] += 5
        _, later = self.seen(floor)
        self.assertNotEqual(later["held"]["when"], release["held"]["when"])
        self.press(floor, "release", {"line": "api", **later})
        self.assertEqual([w[1] for w in floor.wire.wrote], ["actions/workflows/deploy.yml/dispatches"] * 2)

    def test_release_with_nothing_said_of_what_was_shown_or_another_release_shown_is_refused(self):
        floor = self.floor()
        _, release = self.seen(floor)
        for asked, words in (({}, "Which release you were shown is not known"), ({"held": {"when": release["held"]["when"]}}, "Which release you were shown is not known"),
                             ({"held": {**release["held"], "when": "2026-01-01T00:00:00Z"}}, "changed since this page read it"),
                             ({"held": {**release["held"], "carries": [1]}}, "changed since this page read it")):
            with self.subTest(asked=asked):
                self.refused(floor, "release", {"line": "api", **asked}, words)

    def test_go_ahead_with_nothing_said_of_what_was_shown_is_refused(self):
        floor = self.floor()
        request, _ = self.seen(floor)
        for asked in ({}, {"updated": None}, {"updated": "9"}, {"updated": "not a time"}):
            with self.subTest(asked=asked):
                self.refused(floor, "go-ahead", {"request": 10, **asked}, "Which version of that request you were shown is not known")
        # A time earlier than GitHub's now (a window built from an older list) is refused too: only the very same time is the same request.
        self.refused(floor, "go-ahead", {"request": 10, "updated": mb.at(800)}, "changed since this page read it")
        floor.busy.issues[10].pop("updated_at")                     # GitHub gives no time for it: never taken as unchanged
        self.refused(floor, "go-ahead", {"request": 10, **request}, "changed since this page read it")

    def test_go_ahead_to_a_request_that_has_changed_since_it_was_shown(self):
        floor = self.floor()
        request, _ = self.seen(floor)
        floor.busy.issues[10].update(title="Something else entirely", updated_at=mb.at(1))      # edited on GitHub after the reading shown
        self.refused(floor, "go-ahead", {"request": 10, **request}, "changed since this page read it")

    def test_go_ahead_to_a_request_given_it_already_or_closed_since(self):
        floor = self.floor()
        floor.busy.issues[12]["labels"] = [{"name": "feature"}, {"name": "factory-go"}]
        self.refused(floor, "go-ahead", {"request": 12, **self.seen(floor, 12)[0]}, "has the go-ahead already")
        floor.busy.issues[13]["state"] = "closed"
        self.refused(floor, "go-ahead", {"request": 13, **self.seen(floor, 13)[0]}, "not open on GitHub now")


class ThePageSendsWhatItShowed(unittest.TestCase):
    def test_the_buttons_send_the_item_on_show_not_whatever_reading_the_page_has_by_then(self):
        page = app.PAGE.read_text(encoding="utf-8")
        go = page[page.index("function openRequest(i, where) {"):page.index("\n}\n", page.index("function openRequest(i, where) {"))]
        self.assertIn('send("projects/" + project + "/go-ahead", {request: i.number, updated: i.updated})', go)      # the request's own time, as shown with it
        self.assertNotIn("state.as_of", go)
        gate = page[page.index("function openGate(line, st) {"):page.index("\n}\n", page.index("function openGate(line, st) {"))]
        self.assertIn('send("projects/" + project + "/release", {line: line.id, held: {when: n.when, carries: n.carries}})', gate)      # the release the window shows (`n`, taken as it opened)


class TheRequestPagesPressesNeverReadWhatIsKept(unittest.TestCase):
    """[F1] Accept, Send it back, cancel and send read GitHub at the press (intake.Page): the floor's kept reading,
    wrong on purpose here, is never what they decide on."""

    def test_none_of_them_reads_the_floors_reading(self):
        import test_request_page as rp
        floor, shop, wire = rp.TheResultWithoutGitHub("deciding_floor").deciding_floor(head="d" * 40)
        floor.kept[(rp.PROJECT, "report")] = (float("inf"), {"as_of": "2026-01-15T12:00:00Z", "open": [{"number": 61, "stands": "ready", "head": "c" * 40}]})
        with mock.patch("urllib.request.urlopen", wire):
            for press in (lambda: floor.accept_request(rp.PROJECT, 20, "c" * 40), lambda: floor.send_back_request(rp.PROJECT, 20, "Words.", "c" * 40)):
                with self.assertRaises(decide.Refused) as said:      # GitHub has a newer version than the one the kept reading shows
                    press()
                self.assertEqual(str(said.exception), rp.intake.NEWER)
            shop.issue(30, "Theirs", author={"login": "bob", "id": 99})
            with self.assertRaises(decide.Refused):                  # not theirs on GitHub, whatever is kept
                floor.cancel_request(rp.PROJECT, 30)
        self.assertEqual([w for w in shop.wrote if w[0] in ("PUT", "POST", "PATCH", "DELETE")], [])


if __name__ == "__main__":
    unittest.main()
