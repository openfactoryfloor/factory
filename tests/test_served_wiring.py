"""The app asks whether it serves a project through one list (served.Fixed), in one place for each kind of server
(app.Floors.floor), and goes over every project only through app.every_one. Nothing a person sees changes: an
unknown project and one they are not let in to are answered word for word as before, with the same number of
questions to GitHub and to the store."""
import os
import pathlib
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import test_several_projects as several  # noqa: E402
import test_shared_rooms as rooms  # noqa: E402
from factory import app, served, shared  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
SHOP, SITE, TILL, NOTHING = several.SHOP, several.SITE, several.TILL, "example/nothing"
NOT_HERE = (404, {"error": "This server does not answer for that project."})
# Every name the door tests ask about, and the same names in other capitals, which today's floor does not match.
NAMES = (SHOP, SITE, TILL, NOTHING, "Example/Shop", "EXAMPLE/SITE", "example/Till", "example/shop.", "example/shop-", "other/shop")


def in_process(test, handed: bool):
    """test_several_projects' world (shop and site let in, till not), with each person's floors handed the
    server's own list (`handed`) or left to serve the floors they were given."""
    world = several.World(test)
    made = world.signins.make

    def make(token):
        mine = made(token)
        if handed:
            mine._serving = world.signins.serving
        return mine
    world.signins.make = make
    world.rights.update({("A", SHOP): several.WRITE, ("A", SITE): several.WRITE})
    how, sid = world.sign_in("A")
    test.assertEqual(how, "signed_in")
    return world, world.signins.projects_for(sid)


# What each question cost on the floor before this change (v0.94.0, measured with the same worlds): the answer, the
# asks of GitHub about the person's standing, and the readings. The same now, whichever way the list is had.
BEFORE = {
    NOTHING: {"state": (NOT_HERE, 0, 0), "access": (NOT_HERE, 0, 0), "cost": (NOT_HERE, 0, 0), "merge": (NOT_HERE, 0, 0)},
    TILL: {"state": (NOT_HERE, 0, 0), "access": (NOT_HERE, 0, 0), "cost": (NOT_HERE, 0, 0), "merge": (NOT_HERE, 0, 0)},
    SHOP: {"state": (200, 0, 1), "access": (200, 0, 0), "cost": (503, 0, 0)},      # (the made-up GitHub has no runs to cost)
}


def costs(test, world, mine, project, what):
    asked, read = len(world.asked), len(world.read)
    if what == "merge":
        said = app.act(mine, f"/api/v1/projects/{project}/merge", {}, b'{"change": 1}')
    else:
        said = app.answer(mine, f"/api/v1/projects/{project}/{what}", {})
    return (said if said[0] == 404 else said[0]), len(world.asked) - asked, len(world.read) - read


class TheOneQuestion(unittest.TestCase):
    def test_the_floors_answer_is_the_lists_for_every_name_the_door_tests_ask_about(self):
        for let_in in ("write", ""):
            signins = app.SignIns("Iv1.client", [SHOP, SITE], let_in=let_in)
            mine = signins.make("made-up-token")
            self.assertIs(mine.serving, signins.serving)
            for name in NAMES:
                if signins.serving.has(name) is None:
                    with self.assertRaises(app.NotFound, msg=name):
                        mine.floor(name)
                elif let_in:
                    with self.assertRaises(app.NotFound, msg=name):  # served, and this person never let in: the same answer
                        mine.floor(name)
                else:
                    self.assertIs(mine.floor(name), mine.floors[name], name)

    def test_whoever_asks_the_same_names_gets_the_same_answers_handed_or_not(self):
        for handed in (False, True):
            world, mine = in_process(self, handed)
            self.assertEqual(mine.serving.names, (SHOP, SITE, TILL))
            for name in NAMES:
                said = app.answer(mine, f"/api/v1/projects/{name}/state", {})
                self.assertEqual(said[0] == 200, served.Fixed([SHOP, SITE]).has(name) is not None, (handed, name))
                if said[0] != 200:
                    self.assertEqual(said, NOT_HERE, (handed, name))

    def test_one_list_made_at_start_is_the_one_every_floor_asks(self):
        signins = app.SignIns("Iv1.client", [SHOP, SITE], let_in="write")
        self.assertEqual(signins.serving.names, (SHOP, SITE))
        self.assertIs(signins.make("a").serving, signins.make("b").serving)
        given = served.Fixed([SHOP, SITE])
        self.assertIs(app.SignIns("Iv1.client", [SHOP, SITE], let_in="write", serving=given).serving, given)
        with self.assertRaises(ValueError):                   # a list that is not the projects given is refused at once
            app.SignIns("Iv1.client", [SHOP, SITE], let_in="write", serving=served.Fixed([SHOP]))


class TheSameQuestionsAsBefore(unittest.TestCase):
    def test_unknown_not_let_in_and_let_in_cost_what_they_did(self):
        for handed in (False, True):
            for project, whats in BEFORE.items():
                for what, was in whats.items():
                    world, mine = in_process(self, handed)
                    self.assertEqual(costs(self, world, mine, project, what), was, (handed, project, what))

    def test_with_a_shared_store_the_same_store_and_github_questions(self):
        # (v0.94.0, the same world: the session is looked up in the store for each question; an unknown project
        # asks nothing more of either. Then GitHub stops letting the person write to the shop: one ask of GitHub,
        # the door's no, the session ended and its place given up, and the next question finds nobody signed in.)
        GET, GONE = ["GetItem"], ["GetItem", "DeleteItem", "GetItem", "PutItem"]
        for handed in (False, True):
            world = rooms.World(self, 1)
            copy = world.copies[0]
            made = copy.signins.make

            def make(token, made=made, copy=copy):
                mine = made(token)
                if handed:
                    mine._serving = copy.signins.serving
                return mine
            copy.signins.make = make
            sid = world.sign_in(copy, copy)
            copy.ask(sid, "state")                            # the first reading, as everybody's first look
            steps = ((NOTHING, (NOT_HERE, GET, 0, 0)), (SHOP, (200, GET * 2, 0, 0)), ("taken away", None),
                     (SHOP, (401, GONE, 1, 0)), (SHOP, (None, GET, 0, 0)), (NOTHING, (None, GET, 0, 0)))
            for project, was in steps:
                if was is None:
                    world.rights[copy.signins.projects_for(sid).token] = rooms.READ
                    world.later(app.KEPT_SECONDS + 1)
                    continue
                asks, got = [], []
                ask = copy.store._ask
                with mock.patch.object(copy.store, "_ask", lambda target, body, ask=ask: (asks.append(target), ask(target, body))[1]), \
                        mock.patch.object(world.Hub, "get", lambda hub, path, get=world.Hub.get: (got.append(hub.repo), get(hub, path))[1]):
                    read = len(world.read)
                    mine = copy.signins.projects_for(sid)
                    said = app.answer(mine, f"/api/v1/projects/{project}/state", {}) if mine is not None else (None,)
                self.assertEqual(((said if said[0] == 404 else said[0]), asks, len(got), len(world.read) - read), was, (handed, project))


class Walks(unittest.TestCase):
    def test_only_the_fixed_list_can_be_walked_and_anything_else_is_refused_out_loud(self):
        self.assertEqual(app.every_one(served.Fixed([SHOP, SITE])), (SHOP, SITE))
        for other in (served.Listed(object()), None, [SHOP], {SHOP: 1}):
            with self.assertRaises(TypeError):
                app.every_one(other)

    def test_a_floor_whose_list_cannot_be_walked_refuses_the_door_and_the_listing(self):
        signins = app.SignIns("Iv1.client", [SHOP, SITE], let_in="write")
        mine = signins.make("made-up-token")
        mine._serving = served.Listed(object())
        for walk in (mine.door, mine.listing, mine._all_no):
            with self.assertRaises(TypeError):
                walk()

    def test_every_walk_in_the_app_goes_through_every_one(self):
        for name in ("app.py", "shared.py", "on_lambda.py"):
            source = (ROOT / "factory" / name).read_text()
            self.assertNotIn("in self.projects", source, name)      # a walk of the names, not through the list
            self.assertNotIn("list(self.floors)", source, name)
            self.assertNotIn(".names:", source, name)

    def test_the_shared_sign_ins_are_handed_the_list(self):
        self.assertIn("serving", shared.SignIns.__init__.__code__.co_varnames)


class Loading(unittest.TestCase):
    SCRIPT = """
import sys
sys.path.insert(0, {root!r})
before = set(sys.modules)
from factory import app
new = sorted(name for name in set(sys.modules) - before if name.startswith("factory."))
print(",".join(new))
"""

    def test_the_app_loads_the_list_and_nothing_else_new(self):
        done = subprocess.run([sys.executable, "-c", self.SCRIPT.format(root=str(ROOT))], capture_output=True, text=True, timeout=60, env={"PATH": os.environ.get("PATH", "")})
        self.assertEqual(done.returncode, 0, done.stderr)
        loaded = set(done.stdout.strip().split(","))
        self.assertIn("factory.served", loaded)
        self.assertEqual(loaded - {"factory.served"}, LOADED_BEFORE)
        self.assertNotIn("factory.store", loaded)             # the list does not bring the store with it


# What importing the app loaded before this change (v0.94.0), measured the same way.
LOADED_BEFORE = {"factory.app", "factory.batch", "factory.config", "factory.cost", "factory.decide", "factory.describe", "factory.events", "factory.from_run",
                 "factory.history", "factory.hoppers", "factory.judge", "factory.keep", "factory.kept", "factory.kms", "factory.release", "factory.release_gate",
                 "factory.review_gate", "factory.reviewer", "factory.risk", "factory.signin", "factory.status", "factory.stay", "factory.themes", "factory.watch"}


if __name__ == "__main__":
    unittest.main()
