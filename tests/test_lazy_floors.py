"""Rooms, floors and the kept places made on demand, each by one maker of its kind (app.OnDemand for a project's Room
and its kept places; Floors.maker for a person's floor), with nothing a person sees changed: the same answers, the
same questions to GitHub and the same requests to the store and the kept place as v0.94.1, whether or not they are
still made up front (app.SignIns.up_front). Every walk over all the projects is still a walk, and refuses out loud a
list that cannot be walked."""
import contextlib
import http.server
import io
import os
import pathlib
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import lazy_scenarios as scenes  # noqa: E402
import test_on_lambda as lam  # noqa: E402
import test_several_projects as several  # noqa: E402
import test_shared_start as starting  # noqa: E402
from factory import app, kept, on_lambda, served, store  # noqa: E402

SHOP, SITE, TILL, NOTHING = scenes.SHOP, scenes.SITE, scenes.TILL, scenes.NOTHING
NOT_HERE = {"error": "This server does not answer for that project."}

# What every step of tests/lazy_scenarios.py cost on v0.94.1, where every Room was made as the server started and
# every floor as a person's floors were made. MEASURED, not written by hand: `git archive origin/main` (v0.94.1,
# 1be04ab) was unpacked into a scratch folder, this branch's tests/lazy_scenarios.py copied into its tests/, and
# `python -I lazy_scenarios.py` run there (it says which factory/app.py it measured: the archive's). Each step is
# [the answer (a 404's body word for word, otherwise its status), questions to GitHub, ...]: in process, then
# whose-am-I questions and readings; on Lambda, then readings, the table's operations in order, and requests to S3.
_GONE = [404, NOT_HERE]
BEFORE = {
    "in process": {"Example/Shop state": [_GONE, 0, 0, 0],
                   "deciding": True,
                   "example/nothing merge": [_GONE, 0, 0, 0],
                   "example/nothing state": [_GONE, 0, 0, 0],
                   "example/shop access": [[200], 0, 0, 0],
                   "example/shop merge": [[409], 1, 0, 0],
                   "example/shop state": [[200], 0, 0, 1],
                   "example/site state": [[200], 0, 0, 1],
                   "example/till access": [_GONE, 0, 0, 0],
                   "example/till merge": [_GONE, 0, 0, 0],
                   "example/till state": [_GONE, 0, 0, 0],
                   "listing": [[SHOP, SITE], 0],
                   "sign in": ["signed_in", 3, 1, 0]},
    "in process, looking only": {"deciding": False},
    "on lambda": {"Example/Shop state": [_GONE, 0, 0, ["GetItem"], 0],
                  "example/nothing merge": [_GONE, 0, 0, ["GetItem"], 0],
                  "example/nothing state": [_GONE, 0, 0, ["GetItem"], 0],
                  "example/shop access": [[200], 0, 0, ["GetItem"], 0],
                  "example/shop merge": [[409], 0, 0, ["GetItem", "GetItem", "GetItem", "GetItem"], 1],
                  "example/shop state": [[503], 0, 0, ["GetItem", "GetItem", "GetItem", "PutItem"], 1],
                  "example/site state": [[503], 0, 0, ["GetItem", "GetItem", "GetItem", "PutItem"], 1],
                  "example/till access": [_GONE, 0, 0, ["GetItem"], 0],
                  "example/till merge": [_GONE, 0, 0, ["GetItem"], 0],
                  "example/till state": [_GONE, 0, 0, ["GetItem"], 0],
                  "fresh copy example/nothing state": [_GONE, 3, 0, ["GetItem"], 0],      # (the copy meets them: the door asks of each project)
                  "fresh copy example/shop state": [[503], 0, 0, ["GetItem", "GetItem", "GetItem"], 1],
                  "fresh copy example/till state": [_GONE, 0, 0, ["GetItem"], 0],
                  "fresh copy jobs": [{"done": 2, "factory": "jobs"}, 3, 2,
                                      ["GetItem", "GetItem", "PutItem", "GetItem", "GetItem", "UpdateItem", "UpdateItem", "GetItem", "GetItem", "PutItem", "GetItem",
                                       "PutItem", "GetItem", "PutItem", "DeleteItem", "GetItem", "GetItem", "PutItem", "GetItem", "GetItem", "UpdateItem", "UpdateItem",
                                       "GetItem", "GetItem", "PutItem", "GetItem", "PutItem", "GetItem", "PutItem", "DeleteItem", "GetItem", "GetItem", "GetItem"],
                                      7],
                  "sign in": [3, 0, ["GetItem", "PutItem", "GetItem", "GetItem", "PutItem", "PutItem", "GetItem", "PutItem", "GetItem", "PutItem", "PutItem", "GetItem",
                                     "PutItem", "DeleteItem", "DeleteItem", "PutItem", "GetItem"], 0],
                  "start": [0, 0, ["GetItem"], 0]}}


def nothing_up_front():
    """This version with nothing made up front: each Room and floor made only when it is first wanted."""
    return mock.patch.object(app.SignIns, "up_front", lambda self, mine=None: mine)


def made_up_github(test, asked=None):
    """Patches kept.KeptHub (and its opener) with a made-up GitHub that writes down who asked about what."""
    asked = [] if asked is None else asked
    for patch in (mock.patch.object(kept, "KeptHub", scenes.made_up_github(asked)), mock.patch.object(kept, "Keepalive", lambda: None),
                  mock.patch.object(app, "github_login", lambda token, opener=None: {"login": "person-" + token, "name": None})):
        patch.start()
        test.addCleanup(patch.stop)
    return asked


def together(*works):
    """Run each at the same moment, in threads of their own. -> what each gave back, in order."""
    gate, out = threading.Barrier(len(works)), [None] * len(works)

    def run(i, work):
        gate.wait(5)
        out[i] = work()
    threads = [threading.Thread(target=run, args=(i, work)) for i, work in enumerate(works)]
    for one in threads:
        one.start()
    for one in threads:
        one.join(10)
    return out


class TheSameAsBefore(unittest.TestCase):
    def test_every_answer_and_every_request_is_what_it_was_in_0_94_1(self):
        self.assertEqual(scenes.measure(), BEFORE)

    def test_and_with_nothing_made_up_front_it_is_still_the_same(self):
        # The walks that still make rooms and floors up front (app.SignIns.up_front) change nothing a person sees:
        # taken away, every answer and every request is the same, on a copy started afresh and in the jobs too.
        with nothing_up_front():
            self.assertEqual(scenes.measure(), BEFORE)


class MadeWhenWanted(unittest.TestCase):
    def test_with_nothing_up_front_starting_makes_no_room_and_a_persons_floors_start_empty(self):
        with nothing_up_front():
            signins = app.SignIns("Iv1.client", [SHOP, SITE, TILL], let_in="write")
            self.assertEqual((len(signins.rooms), signins.rooms.made()), (0, {}))
            mine = signins.make("made-up-token")
            self.assertEqual((mine.floors, len(signins.rooms)), ({}, 0))
            self.assertIs(signins.room, signins.rooms[SHOP])          # (the first project's, made when asked for)
            self.assertEqual(list(signins.rooms), [SHOP])

    def test_up_front_the_same_makers_make_each_room_and_each_floor(self):
        signins = app.SignIns("Iv1.client", [SHOP, SITE, TILL], let_in="write")
        self.assertEqual(list(signins.rooms), [SHOP, SITE, TILL])
        mine = signins.make("made-up-token")
        self.assertEqual(list(mine.floors), [SHOP, SITE, TILL])
        self.assertTrue(all(mine.floors[name].room is signins.rooms[name] for name in mine.floors))

    def test_a_shared_copy_with_nothing_up_front_makes_no_room_as_it_starts_and_reads_nothing(self):
        with nothing_up_front():
            world = lam.Function(self, GITHUB_REPOSITORY=None, GITHUB_REPOSITORIES=f"{SHOP},{SITE},{TILL}")
            copy = world.copy()
            self.assertTrue(copy.ready())
            self.assertEqual((len(copy.signins.rooms), world.s3.asked), (0, []))

    def test_a_persons_floor_is_made_once_when_many_ask_for_it_at_the_same_moment(self):
        made, hub = [], scenes.made_up_github([])

        def maker(name):
            made.append(name)
            time.sleep(0.05)                             # long enough for every other ask to arrive while it is made
            return app.Projects({name: mine.token}, hub=hub)
        mine = app.Floors("A", serving=served.Fixed([SHOP, SITE]), maker=maker)
        got = together(*[lambda: mine.floor(SHOP)] * 8)
        self.assertEqual(made, [SHOP])
        self.assertTrue(all(one is got[0] for one in got))
        self.assertIs(mine.floors[SHOP], got[0])

    def test_the_door_asking_from_several_threads_makes_each_floor_once(self):
        asked = made_up_github(self)
        with nothing_up_front():
            signins = app.SignIns("Iv1.client", [SHOP, SITE, TILL], let_in="write")
            made, mine = [], signins.make("A")
            maker = mine.maker
            mine.maker = lambda name: (made.append(name), time.sleep(0.02), maker(name))[-1]
            self.assertEqual(together(mine.door, mine.door), ["", ""])
        self.assertEqual(sorted(made), [SHOP, SITE, TILL])
        self.assertEqual(len(asked), 3)                  # each project asked about once: the second door found the first one's answers

    def test_a_room_is_made_once_when_two_people_first_want_it_at_the_same_moment(self):
        made_up_github(self)
        made = []

        class Slow(app.Room):
            def __init__(self, *a, **k):
                made.append(1)
                time.sleep(0.05)
                super().__init__(*a, **k)
        with nothing_up_front(), mock.patch.object(app, "Room", Slow):
            signins = app.SignIns("Iv1.client", [SHOP, SITE, TILL], let_in="write")
            ann, bob = signins.make("A"), signins.make("B")
            self.assertEqual(together(ann.door, bob.door), ["", ""])
        self.assertEqual((len(made), sorted(signins.rooms)), (3, [SHOP, SITE, TILL]))
        for name in (SHOP, SITE, TILL):
            self.assertIs(ann.floors[name].room, bob.floors[name].room)
            self.assertIs(ann.floors[name].room, signins.rooms[name])

    def test_one_slow_room_holds_up_only_those_waiting_for_that_project(self):
        going, done = threading.Event(), threading.Event()

        def make(name):
            if name == SHOP:
                going.set()
                done.wait(5)
            return object()
        rooms = app.OnDemand(make, served.Fixed([SHOP, SITE]))
        slow = threading.Thread(target=lambda: rooms.get(SHOP))
        slow.start()
        self.assertTrue(going.wait(5))
        started = time.monotonic()
        self.assertIsNotNone(rooms.get(SITE))            # not held up by the shop's
        self.assertLess(time.monotonic() - started, 1)
        done.set()
        slow.join(5)
        self.assertEqual(sorted(rooms), [SHOP, SITE])

    def test_nothing_is_made_for_a_project_not_served_and_none_is_made_by_looking(self):
        made = []
        rooms = app.OnDemand(lambda name: made.append(name) or object(), served.Fixed([SHOP]))
        self.assertIsNone(rooms.get(NOTHING))
        self.assertIsNone(rooms.get(None))
        with self.assertRaises(KeyError):
            rooms[NOTHING]
        self.assertFalse(SHOP in rooms)
        self.assertEqual((list(rooms.items()), made), ([], []))
        self.assertTrue(rooms)                           # (never "there are none")


class TheTokenAFloorIsMadeWith(unittest.TestCase):
    def test_a_floor_made_after_a_renewal_is_made_with_the_new_token(self):
        asked = made_up_github(self)
        with nothing_up_front():
            signins = app.SignIns("Iv1.client", [SHOP, SITE, TILL], let_in="write")
            mine = signins.make("old")
            mine.renew("new")
            self.assertEqual(mine.door(), "")
        self.assertEqual({gh.token for floor in mine.floors.values() for gh in floor.hubs.values()}, {"new"})
        self.assertEqual({who for who, _ in asked}, {"new"})

    def test_a_renewal_while_a_floor_is_being_made_reaches_that_floor_too(self):
        hub, entered, go = scenes.made_up_github([]), threading.Event(), threading.Event()

        def maker(name):
            entered.set()
            go.wait(5)
            return app.Projects({name: mine.token}, hub=hub)      # made with the token held as it is made: still the old one
        mine = app.Floors("old", serving=served.Fixed([SHOP]), maker=maker)
        making = threading.Thread(target=lambda: mine.floor(SHOP))
        making.start()
        self.assertTrue(entered.wait(5))
        renewing = threading.Thread(target=lambda: mine.renew("new"))
        renewing.start()
        time.sleep(0.05)
        self.assertTrue(renewing.is_alive())             # the renewal waits for the floor being made
        go.set()
        making.join(5)
        renewing.join(5)
        self.assertEqual((mine.token, mine.floors[SHOP].tokens, mine.floors[SHOP].hubs[SHOP].token), ("new", {SHOP: "new"}, "new"))


class WhatIsAskedFirst(unittest.TestCase):
    def test_the_list_is_asked_first_and_then_a_project_never_let_in_is_answered_with_nothing_made_or_asked(self):
        order, made = [], []

        class Serving:
            def has(self, project):
                order.append(("has", project))
                return served.Fixed([SHOP, SITE]).has(project)
        mine = app.Floors("A", serving=Serving(), maker=lambda name: made.append(name), door=True)
        for name in (NOTHING, SHOP, SITE, "Example/Shop"):
            with self.assertRaises(app.NotFound):
                mine.floor(name)
        self.assertEqual((order, made, mine.floors, mine.refused), ([("has", n) for n in (NOTHING, SHOP, SITE, "Example/Shop")], [], {}, {}))

    def test_a_list_that_cannot_answer_is_heard_before_anything_is_made(self):
        class Unavailable:
            def has(self, project):
                raise served.Unavailable("not just now")
        made = []
        mine = app.Floors("A", serving=Unavailable(), maker=lambda name: made.append(name))
        with self.assertRaises(served.Unavailable):
            mine.floor(SHOP)
        self.assertEqual((made, mine.floors), ([], {}))

    def test_without_a_door_the_floor_is_made_when_first_asked_for(self):
        made = []
        mine = app.Floors("A", serving=served.Fixed([SHOP]), maker=lambda name: made.append(name) or app.Projects({name: "A"}, hub=scenes.made_up_github([])))
        self.assertIs(mine.floor(SHOP), mine.floors[SHOP])
        self.assertIs(mine.floor(SHOP), mine.floors[SHOP])
        self.assertEqual(made, [SHOP])

    def test_asking_about_unknown_and_never_let_in_projects_makes_nothing_and_asks_nothing(self):
        world = several.World(self)
        asked = made_up_github(self)
        for up_front in (True, False):
            with contextlib.ExitStack() as stack:
                if not up_front:
                    stack.enter_context(nothing_up_front())
                signins = app.SignIns("Iv1.client", [SHOP, SITE, TILL], opener=world.github, clock=lambda: world.wall[0], let_in="write")
                world.github.who = "A"
                sid, _ = signins.begin()
                world.wall[0] += 6
                self.assertEqual(signins.check(sid), "signed_in")
                mine = signins.projects_for(sid)
                was = (dict(mine.floors), signins.rooms.made(), dict(mine.refused), set(mine.known), len(asked))
                for n in range(200):
                    for name in (f"example/nothing-{n}", TILL, f"Other{n}/shop"):
                        self.assertEqual(app.answer(mine, f"/api/v1/projects/{name}/state", {}), (404, NOT_HERE))
                self.assertEqual((dict(mine.floors), signins.rooms.made(), dict(mine.refused), set(mine.known), len(asked)), was, up_front)


class Deciding(unittest.TestCase):
    def test_deciding_is_what_every_floor_the_maker_makes_would_say_whether_or_not_one_is_made(self):
        for decides in (True, False):
            with nothing_up_front():
                mine = app.SignIns("Iv1.client", [SHOP, SITE], decides, let_in="write").make("A")
            self.assertEqual((mine.floors, mine.deciding), ({}, decides))
            self.assertEqual(app.SignIns("Iv1.client", [SHOP, SITE], decides, let_in="write").make("A").deciding, decides)

    def test_floors_given_whole_decide_as_their_floors_say_as_before(self):
        mine = app.Floors("A")
        self.assertFalse(mine.deciding)
        mine.floors = {SHOP: app.Projects({SHOP: "A"}, hub=scenes.made_up_github([]), deciding=True)}
        self.assertTrue(mine.deciding)


class FloorsGivenWhole(unittest.TestCase):
    def test_a_floor_named_any_way_is_looked_up_as_it_was_given_and_the_list_is_made_once(self):
        mine = app.Floors("A")
        odd = app.Projects({"not a project name": "A"}, hub=scenes.made_up_github([]))
        mine.floors = {"not a project name": odd}
        self.assertIs(mine.floor("not a project name"), odd)          # looked up, as before 0.94.1: not refused as a name
        with self.assertRaises(app.NotFound):
            mine.floor(SHOP)
        mine.floors = {SHOP: odd, SITE: odd}
        self.assertIs(mine.serving, mine.serving)                     # made once for the floors given,
        self.assertEqual(mine.serving.names, (SHOP, SITE))
        mine.floors = {TILL: odd}
        self.assertEqual(mine.serving.names, (TILL,))                 # and again only when others are given in their place


class TheJobs(unittest.TestCase):
    def test_a_copy_that_has_made_nothing_yet_runs_a_job_left_waiting(self):
        with nothing_up_front():
            world = lam.Function(self)
            copy = world.copy()
            mine = world.sign_in(copy)
            self.assertEqual(lam.read(copy(lam.event("GET", f"/api/v1/projects/{SHOP}/state", cookies=(mine,))))[0], 503)      # the first reading is left as a job
            self.assertEqual(list(world.room()["jobs"]), ["reading"])
            jobs = world.copy()
            self.assertTrue(jobs.ready())
            self.assertEqual(len(jobs.signins.rooms), 0)                  # nothing made on it yet
            self.assertEqual(jobs(on_lambda.JOBS), {"factory": "jobs", "done": 1})
            self.assertEqual((world.room().get("jobs"), len(world.read)), ({}, 1))

    def test_a_rooms_own_kick_runs_its_project_alone_and_walks_nothing(self):
        world = lam.Function(self)
        copy = world.copy()
        copy.ready()
        copy.signins.serving = served.Listed(store.Memory())       # a list that cannot be walked, and serves nothing
        self.assertEqual(copy.signins.run_jobs(SHOP), 0)


class EveryWalkRefusesAListThatCannotBeWalked(unittest.TestCase):
    """Each place that goes over every project, called with a list that cannot be walked: TypeError, out loud."""

    def unwalkable(self):
        return served.Listed(store.Memory())

    def test_the_door_the_listing_and_all_no(self):
        made_up_github(self)
        signins = app.SignIns("Iv1.client", [SHOP, SITE], let_in="write")
        mine = signins.make("A")
        mine._serving = self.unwalkable()
        for walk in (mine.door, mine.listing, mine._all_no, mine.names):
            with self.assertRaises(TypeError):
                walk()

    def test_what_is_made_up_front_rooms_and_a_persons_floors(self):
        signins = app.SignIns("Iv1.client", [SHOP, SITE], let_in="write")
        signins.serving = self.unwalkable()
        with self.assertRaises(TypeError):
            signins.up_front()
        with self.assertRaises(TypeError):
            signins.make("A")
        with self.assertRaises(TypeError):                # (asked of the constructor too: the projects given must be the list's)
            app.SignIns("Iv1.client", [SHOP, SITE], let_in="write", serving=self.unwalkable())

    def test_the_jobs_without_a_project(self):
        world = lam.Function(self)
        copy = world.copy()
        copy.ready()
        copy.signins.serving = self.unwalkable()
        with self.assertRaises(TypeError):
            copy.signins.run_jobs()
        self.assertEqual(copy(on_lambda.JOBS), {"factory": "jobs", "done": 0})
        self.assertIn("The jobs could not be run (TypeError).", world.log())

    def test_the_start_on_a_machine_of_its_own(self):
        built = app.Built(types.SimpleNamespace(bind="", port=0), app.Site("https://floor.example.com"), [SHOP], False, False, lambda: (None, None), serving=self.unwalkable())
        with mock.patch.object(app, "build", lambda argv=None: built), self.assertRaises(TypeError):
            app.main([])

    def test_the_start_on_aws_lambda(self):
        said = []
        built = app.Built(types.SimpleNamespace(), app.Site("https://floor.example.com"), [SHOP], True, True, lambda: (http.server.BaseHTTPRequestHandler, None), serving=self.unwalkable())
        copy = on_lambda.Copy(environ={"FACTORY_HOSTED": "https://floor.example.com", "FACTORY_STORE": "dynamodb://t"}, build=lambda argv, sharing=None, proxied=True: built, say=said.append)
        self.assertFalse(copy.ready())
        self.assertEqual(said, ["This copy could not be built (TypeError). Every request is answered 503 until it can be; it tries again in a quarter of a minute."])

    def test_the_page_that_says_the_factory_is_not_open_to_you(self):
        signins = app.SignIns("Iv1.client", [SHOP, SITE], let_in="write", secret="made-up-secret", address="https://floor.example.com")
        signins.came_back = lambda *a, **k: ("not_allowed", None, "someone")
        signins.serving = self.unwalkable()
        handler = on_lambda.in_process(app.handler(None, b"<p>the page</p>", signins, app.Site("https://floor.example.com")))
        request = b"GET /signin/callback?state=s&code=c HTTP/1.1\r\nHost: floor.example.com\r\nX-Forwarded-For: 203.0.113.9\r\n\r\n"
        refused, walk = [], app.every_one

        def every_one(serving):
            try:
                return walk(serving)
            except TypeError as e:
                refused.append(e)
                raise
        with mock.patch.object(app, "every_one", every_one):
            answer = on_lambda.through(handler, request, "127.0.0.1")
        self.assertEqual(len(refused), 1)                # the walk refused, out loud; the way back says nothing was signed in, never a page made on a guess
        self.assertTrue(answer.startswith(b"HTTP/1.0 503 "))
        self.assertIn(b"Something went wrong here, so nothing was signed in.", answer)
        self.assertNotIn(b"not open to you", answer)

    def test_the_kept_history_and_places_made_as_the_server_starts(self):
        # (the list build makes is swapped for one that cannot be walked, as the server starts)
        unwalkable = lambda names: self.unwalkable()      # noqa: E731
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(app.served, "Fixed", unwalkable), mock.patch.dict(os.environ, {}, clear=True), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(TypeError):
            app.build(["--hosted", "https://floor.example.com", "--sign-in", "Iv1.0123456789abcdef", "--repo", SHOP, "--repo", SITE, "--keep", tmp])
        harness = starting.Starting("run_main")
        harness.setUp()
        with mock.patch.object(app.served, "Fixed", unwalkable), self.assertRaises(TypeError):
            harness.run_main("--hosted", "https://floor.example.com", "--sign-in", "Iv1.0123456789abcdef", "--repo", SHOP, "--repo", SITE, *starting.WHOLE)


if __name__ == "__main__":
    unittest.main()
