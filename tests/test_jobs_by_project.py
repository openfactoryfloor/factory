"""The jobs event names its project (0.97.0): on AWS Lambda, a request that leaves a job asks for a run of the
function for THAT project, {"factory": "jobs", "project": "OWNER/REPO"}, and the run does that project's jobs
alone, making only its Room. The event as copies before sent it, naming no project, still walks the fixed list.
What the event says is read as a stranger's: anything but exactly our two shapes is refused, and a project the
server does not serve, or with nothing waiting, does nothing and says nothing. AWS and GitHub are made up."""
import json
import pathlib
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import lazy_scenarios as scenes  # noqa: E402
import test_on_lambda as lam  # noqa: E402
from factory import app, kept, on_lambda, shared  # noqa: E402

SHOP, SITE, TILL, NOTHING = scenes.SHOP, scenes.SITE, scenes.TILL, scenes.NOTHING
REFUSED = "An event that is neither a request nor this function's own jobs event was refused."


def named(project):
    return {"factory": "jobs", "project": project}


def nothing_up_front():
    """Each Room and floor made only when it is first wanted (as a copy on Lambda may be: nothing made yet)."""
    return mock.patch.object(app.SignIns, "up_front", lambda self, mine=None: mine)


class Floor:
    """A floor on Lambda serving the shop, the site and the till (the made-up GitHub lets the one person in to the
    shop and the site, and says the till is no project of theirs), with everything it asks written down."""

    def __init__(self, test):
        self.world = lam.Function(test, GITHUB_REPOSITORY=None, GITHUB_REPOSITORIES=f"{SHOP},{SITE},{TILL}")
        self.github = []
        patch = mock.patch.object(kept, "KeptHub", scenes.made_up_github(self.github))
        patch.start()
        test.addCleanup(patch.stop)
        self.copy = self.world.copy()
        self.mine = self.world.sign_in(self.copy)

    def leave(self, project, copy=None):
        """Ask for the project's state: on a copy that leaves its readings for later, its first reading is left as a job."""
        return lam.read((copy or self.copy)(lam.event("GET", f"/api/v1/projects/{project}/state", cookies=(self.mine,))))[0]

    def jobs(self, project):
        found = self.world.table.items.get(f"{lam.HOST}|room/{project}")
        return sorted(json.loads(found["value"]["S"]).get("jobs") or {}) if found else []

    def counts(self):
        """Everything asked of anybody so far: GitHub (the door, and readings), the table, the bucket, KMS, Lambda."""
        world = self.world
        return len(self.github), len(world.read), [op for op, *_ in world.table.asked], len(world.s3.asked), len(world.kms.asked), world.api.asked

    def since(self, was):
        now = self.counts()
        return now[0] - was[0], now[1] - was[1], now[2][len(was[2]):], now[3] - was[3], now[4] - was[4], now[5] - was[5]

    def written(self):
        """What the table holds, as it holds it: to see that nothing lasting was made."""
        return {key: dict(value) for key, value in self.world.table.items.items()}


class TheKickNamesItsProject(unittest.TestCase):
    def test_each_request_that_leaves_a_job_asks_for_a_run_for_its_own_project(self):
        floor = Floor(self)
        self.assertEqual(floor.leave(SHOP), 503)
        self.assertEqual(floor.leave(SITE), 503)
        self.assertEqual(floor.world.api.invoked, [("factory-floor-shop", named(SHOP), on_lambda.INVOKE_TIMEOUT), ("factory-floor-shop", named(SITE), on_lambda.INVOKE_TIMEOUT)])
        self.assertEqual((floor.jobs(SHOP), floor.jobs(SITE)), (["reading"], ["reading"]))

    def test_a_rooms_kick_hands_over_the_work_of_its_own_project_alone(self):
        floor = Floor(self)
        handed, copy = [], floor.world.copy()
        copy._left = handed.append                                  # (before the copy is built, which hands its `_left` over as `start`)
        floor.leave(SHOP, copy)
        self.assertEqual([(type(work), work.project) for work in handed], [(shared.Kick, SHOP)])
        with mock.patch.object(copy.signins, "run_jobs", lambda only=None: ("ran", only)):
            self.assertEqual(handed[0](), ("ran", SHOP))            # what a long-lived copy's own thread runs: that project's jobs

    def test_work_that_names_no_project_is_asked_for_as_the_event_that_names_none(self):
        floor = Floor(self)
        floor.copy.ready()
        for odd in (lambda: None, type("W", (), {"project": 7})(), type("W", (), {"project": "not a name"})()):
            floor.copy.wanted = set()
            floor.copy._left(odd)
            self.assertEqual(floor.copy.wanted, {None})


class TheRunDoesItsProjectAlone(unittest.TestCase):
    def test_a_fresh_copy_runs_the_named_projects_job_and_makes_no_other_room(self):
        with nothing_up_front():
            floor = Floor(self)
            floor.leave(SHOP)
            floor.leave(SITE)
            jobs = floor.world.copy()
            self.assertTrue(jobs.ready())
            self.assertEqual(len(jobs.signins.rooms), 0)             # nothing made on it yet
            self.assertEqual(jobs(named(SHOP)), {"factory": "jobs", "done": 1})
            self.assertEqual((floor.jobs(SHOP), floor.jobs(SITE), len(floor.world.read)), ([], ["reading"], 1))      # the shop's job, and not the site's
            self.assertEqual(jobs(named(SITE)), {"factory": "jobs", "done": 1})
            self.assertEqual((floor.jobs(SITE), len(floor.world.read)), ([], 2))

    def test_the_run_itself_makes_the_named_projects_room_alone(self):
        # (Doing the job asks the door for the person who left it. On a copy that has not seen them, the door asks
        # afresh about every project served (A WALK of the door's own, app.Floors.door) and so makes each one's
        # floor and Room: that is the door's, as it was before. Here the job is looked at and not done, so only
        # what the run of the jobs makes for itself is seen.)
        with nothing_up_front():
            floor = Floor(self)
            floor.leave(SHOP)
            floor.leave(SITE)
            jobs = floor.world.copy()
            jobs.ready()
            looked = []
            with mock.patch.object(jobs.signins, "_run_job", lambda room, kind: looked.append((room.project, kind)) or 0):
                self.assertEqual(jobs(named(SHOP)), {"factory": "jobs", "done": 0})
            self.assertEqual((looked, sorted(jobs.signins.rooms)), ([(SHOP, "reading")], [SHOP]))
            fresh = floor.world.copy()
            fresh.ready()
            self.assertEqual(fresh(named(TILL)), {"factory": "jobs", "done": 0})      # nothing waiting there
            self.assertEqual(sorted(fresh.signins.rooms), [TILL])

    def test_the_event_that_names_no_project_still_walks_the_fixed_list(self):
        floor = Floor(self)
        floor.leave(SHOP)
        floor.leave(SITE)
        self.assertEqual(floor.world.copy()(on_lambda.JOBS), {"factory": "jobs", "done": 2})
        self.assertEqual((floor.jobs(SHOP), floor.jobs(SITE)), ([], []))

    def test_a_named_run_asks_no_more_than_the_walk_did_for_the_same_job(self):
        cost = {}
        for how, sent in (("walk", on_lambda.JOBS), ("named", named(SHOP))):
            with nothing_up_front():
                floor = Floor(self)
                floor.leave(SHOP)
                jobs = floor.world.copy()
                jobs.ready()
                was = floor.counts()
                self.assertEqual(jobs(sent), {"factory": "jobs", "done": 1})
                cost[how] = floor.since(was)
            self.doCleanups()
        walk, one = cost["walk"], cost["named"]
        self.assertEqual(one[:2], walk[:2])                           # the same questions of GitHub, and the one reading
        self.assertLessEqual(len(one[2]), len(walk[2]))
        self.assertEqual(len(walk[2]) - len(one[2]), 4)              # the walk looked in the site's and the till's rooms as well: two asks each
        self.assertLessEqual(one[3:], walk[3:])                       # the bucket, KMS, Lambda

    def test_a_named_run_with_nothing_to_do_asks_the_store_twice_and_nobody_else(self):
        floor = Floor(self)
        floor.leave(SHOP)
        floor.copy(named(SHOP))
        was = floor.counts()
        self.assertEqual(floor.copy(named(SHOP)), {"factory": "jobs", "done": 0})
        self.assertEqual(floor.since(was), (0, 0, ["GetItem", "GetItem"], 0, 0, 0))


class WhatTheEventSaysIsAStrangers(unittest.TestCase):
    def test_anything_but_our_two_shapes_is_refused_as_any_other_event_is_and_nothing_is_done(self):
        floor = Floor(self)
        floor.leave(SHOP)
        before, was, log = floor.written(), floor.counts(), len(floor.world.log())
        bad = [{"factory": "jobs", "project": one} for one in (7, None, True, [SHOP], {"name": SHOP}, "", "example", "example/shop/x", "/example/shop", "example/",
                                                                "../shop", "example/shop\n", " example/shop", "example/sh op", "a" * 101 + "/b", "a/" + "b" * 101,
                                                                "example/shöp", "example\\shop")]
        bad += [{"factory": "jobs", "project": SHOP, "by": "someone"}, {"factory": "jobs", "Project": SHOP}, {"factory": "jobs", "projects": [SHOP]},
                {"factory": "job", "project": SHOP}, {"factory": "JOBS", "project": SHOP}, {"project": SHOP}, {"factory": ["jobs"], "project": SHOP},
                {"factory": "jobs", "more": 1}, [("factory", "jobs"), ("project", SHOP)], "jobs", SHOP, None, 7]
        for one in bad:
            self.assertEqual(floor.copy(one), {"factory": "refused"}, one)
        self.assertEqual(floor.since(was), (0, 0, [], 0, 0, 0))
        self.assertEqual((floor.written(), floor.jobs(SHOP)), (before, ["reading"]))
        self.assertEqual(set(floor.world.log()[log:].strip().splitlines()), {REFUSED})

    def test_the_longest_name_a_project_may_have_is_taken(self):
        longest = "a" * 100 + "/" + "b" * 100
        self.assertEqual(on_lambda.jobs_asked(named(longest)), (True, longest))
        self.assertEqual(on_lambda.jobs_asked(on_lambda.JOBS), (True, None))
        self.assertEqual(on_lambda.jobs_asked(named(longest + "b")), (False, None))

    def test_a_project_not_served_or_with_nothing_waiting_does_nothing_makes_nothing_and_says_nothing(self):
        with nothing_up_front():
            floor = Floor(self)
            floor.leave(SHOP)
            fresh = floor.world.copy()
            fresh.ready()
            chores = list(fresh.chores)
            before, was = floor.written(), floor.counts()
            for project in (NOTHING, "Example/Shop", "someone/else"):         # (the fixed list is matched exactly, as a request's name is)
                self.assertEqual(fresh(named(project)), {"factory": "jobs", "done": 0})
            self.assertEqual(floor.since(was), (0, 0, [], 0, 0, 0))            # nothing asked of anybody: not GitHub, not the table, not the bucket
            self.assertEqual((floor.written(), sorted(fresh.signins.rooms), fresh.chores), (before, [], chores))      # nothing made, not even this copy's own tidying done
            self.assertEqual(fresh(named(TILL)), {"factory": "jobs", "done": 0})      # served, and nothing waiting there
            gh, readings, table, *_ = floor.since(was)
            self.assertEqual((gh, readings, set(table), floor.written(), sorted(fresh.signins.rooms)), (0, 0, {"GetItem"}, before, [TILL]))
            self.assertEqual(floor.jobs(SHOP), ["reading"])               # and the shop's job was not touched


class AJobOnlyAsThePersonWhoLeftIt(unittest.TestCase):
    def test_a_named_run_drops_a_job_whose_person_is_no_longer_let_in_and_reads_nothing(self):
        floor = Floor(self)
        floor.leave(SHOP)
        asked = len(floor.github)
        with mock.patch.dict(scenes.RIGHTS, {SHOP: "gone"}):
            self.assertEqual(floor.world.copy()(named(SHOP)), {"factory": "jobs", "done": 0})      # a copy that has not seen them asks the door afresh: GitHub says no
        self.assertGreater(len(floor.github), asked)
        self.assertEqual((floor.world.read, floor.jobs(SHOP)), ([], []))

    def test_a_named_run_drops_a_job_whose_person_has_signed_out_and_reads_nothing(self):
        floor = Floor(self)
        floor.leave(SHOP)
        lam.read(floor.copy(lam.event("POST", "/api/v1/sign-out", lam.OWN, cookies=(floor.mine,))))
        self.assertEqual(floor.world.copy()(named(SHOP)), {"factory": "jobs", "done": 0})
        self.assertEqual((floor.world.read, floor.jobs(SHOP)), ([], []))


class ALostKick(unittest.TestCase):
    def test_a_kick_that_never_reached_lambda_is_asked_for_again_for_its_project_by_the_next_ask_that_finds_it_waiting(self):
        floor = Floor(self)
        floor.world.api.how = "down"
        self.assertEqual(floor.leave(SHOP), 503)
        self.assertEqual((floor.world.api.invoked, floor.jobs(SHOP)), ([], ["reading"]))
        floor.world.api.how = None
        wall = [floor.world.wall[0] or time.time()]
        for room in floor.copy.signins.rooms.values():
            room.clock = lambda: wall[0]
        floor.leave(SHOP)
        self.assertEqual(floor.world.api.invoked, [])                    # too soon: the first run may yet begin
        wall[0] += shared.JOB_START
        floor.leave(SHOP)
        self.assertEqual(floor.world.api.invoked, [("factory-floor-shop", named(SHOP), on_lambda.INVOKE_TIMEOUT)])
        self.assertEqual(floor.world.copy()(named(SHOP)), {"factory": "jobs", "done": 1})


if __name__ == "__main__":
    unittest.main()
