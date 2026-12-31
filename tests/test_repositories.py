"""(0.144.0) GET /api/v1/repositories: what a signed-in person can reach where the floor's GitHub App is installed, set
up here or not (app.Floors.available, with factory.reach), for the organisation and project pickers. Asked with the
person's own token, kept ten minutes in memory for that person alone, for showing only. On a floor given a fixed list
it never touches the door; on a listed floor it takes the door's own ask. Two optional settings, held to fixed forms:
FACTORY_APP_SLUG (GitHub's install page) and FACTORY_ACCOUNT (the account service's setup page). AWS and GitHub are
made up."""
import contextlib
import io
import pathlib
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import test_listed as rl  # noqa: E402
import test_on_lambda as lam  # noqa: E402
from factory import app, kept, review_gate  # noqa: E402

SHOP, SITE, TILL, MINE = rl.SHOP, rl.SITE, rl.TILL, rl.MINE


class FixedFloor(rl.Floor):
    """rl.Floor's made-up GitHub, on a floor given a fixed list (the shop and the site), built by the real app.build."""

    def __init__(self, test, **settings):
        for patch in (mock.patch.object(review_gate, "RETRY_SECONDS", 0),):
            patch.start()
            test.addCleanup(patch.stop)
        self.world = lam.Function(test, GITHUB_REPOSITORY=None, GITHUB_REPOSITORIES=f"{SHOP},{SITE}", **settings)
        self.gh = rl.GitHub()
        for patch in (mock.patch.object(kept, "KeptHub", self.gh.hub()), mock.patch.object(kept, "Keepalive", lambda: self.gh.user_opener)):
            patch.start()
            test.addCleanup(patch.stop)
        self.wall = [time.time()]
        copy = self.world.copy()
        assert copy.ready(), self.world.log()
        copy.signins.own_clock.clock = lambda: self.wall[0]
        self.copy = copy


def rows(said):
    return [(one["id"], one["factory"], one.get("project")) for one in said[1]["repositories"]]


class OnAListedFloor(unittest.TestCase):
    def setUp(self):
        self.floor = rl.Floor(self, FACTORY_APP_SLUG="factory-floor", FACTORY_ACCOUNT="https://account.example.com/setup")
        status, _, self.mine = self.floor.sign_in()
        self.assertEqual(status, 200)

    def test_every_repository_they_can_reach_set_up_or_not_with_the_door_s_own_ask(self):
        asked = self.floor.gh.installations()
        said = self.floor.ask(self.mine, "/api/v1/repositories")
        self.assertEqual(said[0], 200, said)
        self.assertEqual(rows(said), [(SHOP, "here", SHOP), (SITE, "here", rl.SITE_ID), (TILL, "here", TILL), (MINE, "none", None)])
        self.assertEqual({k: v for k, v in said[1].items() if k != "repositories"},
                         {"you": "person-00001", "accounts": ["example"], "more": False, "kind": "records",
                          "connect": "https://github.com/apps/factory-floor/installations/new", "set_up": "https://account.example.com/setup", "guide": app.SETUP_GUIDE,
                          "installations": [{"account": "example", "selected": False, "count": 4}], "as_of": said[1]["as_of"]})
        self.assertEqual(self.floor.gh.installations(), asked)                    # the door's ask, kept: GitHub not asked again

    def test_kept_ten_minutes_then_asked_again(self):
        self.floor.ask(self.mine, "/api/v1/repositories")
        asked = self.floor.gh.installations()
        for _ in range(5):
            self.assertEqual(self.floor.ask(self.mine, "/api/v1/repositories")[0], 200)
        self.floor.later(app.LISTING_SECONDS - 5)
        self.floor.ask(self.mine, "/api/v1/repositories")
        self.assertEqual(self.floor.gh.installations(), asked)                    # page views add nothing within the ten minutes
        self.floor.later(10)
        self.floor.gh.reachable.append(rl.UNSEEN)
        said = self.floor.ask(self.mine, "/api/v1/repositories")
        self.assertEqual(self.floor.gh.installations(), asked + 1)
        self.assertIn((rl.UNSEEN, "here", rl.UNSEEN), rows(said))

    def test_the_store_s_list_is_read_for_at_most_so_many(self):
        with mock.patch.object(app, "LISTING_CHECKED", 2):
            said = self.floor.ask(self.mine, "/api/v1/repositories")
        self.assertEqual([f for _, f, _ in rows(said)], ["here", "here", "unchecked", "unchecked"])

    def test_look_again_with_an_older_door_ask_does_not_read_the_store_again_within_a_minute(self):
        # (scan of #230) the door's own ask is 60-300 seconds old: the minute is counted from when the listing was worked out
        reads = []
        serving = self.floor.copy.signins.serving
        real = serving.has
        serving.has = lambda name: (reads.append(name), real(name))[1]
        self.addCleanup(setattr, serving, "has", real)
        self.floor.later(120)                                                    # the door's ask (at sign-in) is now two minutes old
        first = self.floor.ask(self.mine, "/api/v1/repositories?again=1")
        self.assertEqual(first[0], 200)
        self.assertGreaterEqual(first[1]["as_of"], 120)                         # its data's age is what is said
        read = len(reads)
        self.assertGreater(read, 0)
        for _ in range(5):
            self.floor.later(5)
            said = self.floor.ask(self.mine, "/api/v1/repositories?again=1")
            self.assertEqual(said[0], 200)
        self.assertEqual(len(reads), read)                                       # not read again within the minute
        self.floor.later(app.LISTING_AGAIN_SECONDS)
        self.floor.ask(self.mine, "/api/v1/repositories?again=1")
        self.assertGreater(len(reads), read)                                     # and again once it has passed

    def test_back_from_github_shows_what_was_just_given_at_once_and_leaves_the_door_as_it_was(self):
        # (0.153.0) the door's ask is seconds old and kept five minutes: a return asks with the listing's own hub
        self.floor.ask(self.mine, "/api/v1/repositories")
        mine = self.floor.floors(self.mine)
        door, asked = mine.reached, self.floor.gh.installations()
        self.floor.gh.reachable.append(rl.UNSEEN)                                  # just given to the app on GitHub
        self.floor.later(20)
        self.assertNotIn(rl.UNSEEN, [one[0] for one in rows(self.floor.ask(self.mine, "/api/v1/repositories?again=1"))])
        back = self.floor.ask(self.mine, "/api/v1/repositories?back=1")
        self.assertIn((rl.UNSEEN, "here", rl.UNSEEN), rows(back))
        self.assertEqual((back[1]["as_of"], self.floor.gh.installations()), (0, asked + 1))
        self.assertIs(mine.reached, door)                                        # the door's own answer: untouched
        self.assertIsNot(mine.listing_hub, mine.user_hub)
        for _ in range(4):                                                       # at most once a minute, however often it is asked
            self.floor.later(10)
            self.assertIn(rl.UNSEEN, [one[0] for one in rows(self.floor.ask(self.mine, "/api/v1/repositories?back=1"))])
        self.assertEqual(self.floor.gh.installations(), asked + 1)
        self.floor.later(app.LISTING_AGAIN_SECONDS)                              # "Look again" while the door's older ask is still kept: what was shown does not vanish
        self.assertIn(rl.UNSEEN, [one[0] for one in rows(self.floor.ask(self.mine, "/api/v1/repositories?again=1"))])
        self.assertEqual(self.floor.gh.installations(), asked + 1)
        self.floor.gh.reachable.remove(rl.UNSEEN)                                # taken away again: the door's next ask is the newer, and is what is shown
        self.floor.later(app.LISTING_SECONDS + 1)
        self.assertNotIn(rl.UNSEEN, [one[0] for one in rows(self.floor.ask(self.mine, "/api/v1/repositories"))])

    def test_back_from_github_while_it_cannot_be_asked_is_said_and_counted(self):
        self.floor.ask(self.mine, "/api/v1/repositories")
        self.floor.gh.fail = 500
        self.assertEqual(self.floor.ask(self.mine, "/api/v1/repositories?back=1")[0], 503)
        asked = self.floor.gh.installations()
        said = self.floor.ask(self.mine, "/api/v1/repositories?back=1")          # within the minute: the kept answer, GitHub not asked
        self.assertEqual((said[0], self.floor.gh.installations()), (200, asked))

    def test_github_not_answering_is_said_and_not_kept(self):
        self.floor.later(app.KEPT_SECONDS + 1)                                   # the door's ask is old: asked afresh
        self.floor.gh.fail = 500
        said = self.floor.ask(self.mine, "/api/v1/repositories")
        self.assertEqual(said[0], 503)
        self.assertIn("answered 500", said[1]["error"])
        self.floor.gh.fail = None
        self.assertEqual(self.floor.ask(self.mine, "/api/v1/repositories")[0], 200)

    def test_two_people_never_share_one_list(self):
        self.floor.ask(self.mine, "/api/v1/repositories")
        status, _, other = self.floor.sign_in()
        self.assertEqual(status, 200)
        self.assertIsNot(self.floor.floors(other), self.floor.floors(self.mine))
        self.assertIsNone(self.floor.floors(other).listing_held)


class OnAFixedList(unittest.TestCase):
    def setUp(self):
        self.floor = FixedFloor(self)
        self.mine = self.floor.world.sign_in(self.floor.copy)

    def test_on_the_list_or_not_and_no_links_without_the_settings(self):
        said = self.floor.ask(self.mine, "/api/v1/repositories")
        self.assertEqual(said[0], 200, said)
        self.assertEqual(rows(said), [(SHOP, "here", SHOP), (SITE, "here", SITE), (TILL, "not_listed", None), (MINE, "not_listed", None)])
        self.assertEqual((said[1]["kind"], said[1]["accounts"]), ("list", ["example"]))
        self.assertNotIn("connect", said[1])
        self.assertNotIn("set_up", said[1])

    def test_it_never_touches_the_door(self):
        mine = self.floor.floors(self.mine)
        door = self.floor.ask(self.mine, "/api/v1/projects")
        held = (dict(mine.floors), set(mine.known), dict(mine.refused), mine.user_hub, mine.reached, mine.reaching)
        user = len(self.floor.gh.user)
        self.assertEqual(self.floor.ask(self.mine, "/api/v1/repositories")[0], 200)
        self.assertEqual(len(self.floor.gh.user), user + 2)                       # its own two questions under /user, with its own hub
        self.assertEqual((dict(mine.floors), set(mine.known), dict(mine.refused), mine.user_hub, mine.reached, mine.reaching), held)
        self.assertIsNone(mine.reaching)
        self.assertIsNot(mine.listing_hub, None)
        self.assertEqual(self.floor.ask(self.mine, "/api/v1/projects"), door)
        self.floor.gh.reachable = []                                             # GitHub listing nothing changes nobody's door
        self.floor.wall[0] += app.LISTING_SECONDS + 1
        self.assertEqual(self.floor.ask(self.mine, "/api/v1/repositories")[1]["repositories"], [])
        self.assertEqual(self.floor.ask(self.mine, "/api/v1/projects"), door)

    def test_look_again_lets_go_of_the_kept_answer_at_most_once_a_minute(self):
        # (0.145.1) a change just made on GitHub shows without waiting ten minutes; GitHub is asked by it once a minute at most
        first = self.floor.ask(self.mine, "/api/v1/repositories")
        asked = len(self.floor.gh.user)
        self.floor.gh.reachable.append(rl.UNSEEN)                                  # just given to the app on GitHub
        self.floor.wall[0] += app.LISTING_AGAIN_SECONDS - 5
        soon = self.floor.ask(self.mine, "/api/v1/repositories?again=1")
        self.assertEqual((len(self.floor.gh.user), soon[1]["repositories"]), (asked, first[1]["repositories"]))     # under a minute: the kept answer
        self.assertEqual(soon[1]["as_of"], app.LISTING_AGAIN_SECONDS - 5)
        self.floor.wall[0] += 10
        self.assertEqual(len(self.floor.ask(self.mine, "/api/v1/repositories")[1]["repositories"]), 4)       # without it: still kept
        later = self.floor.ask(self.mine, "/api/v1/repositories?again=1")
        self.assertEqual(len(self.floor.gh.user), asked + 2)                       # the listing's own two questions, once
        self.assertIn(rl.UNSEEN, [one["id"] for one in later[1]["repositories"]])
        self.assertEqual(later[1]["as_of"], 0)
        self.floor.ask(self.mine, "/api/v1/repositories?again=1")
        self.assertEqual(len(self.floor.gh.user), asked + 2)                       # and not again within the minute
        self.assertEqual(self.floor.ask(self.mine, "/api/v1/repositories?again=yes")[0], 200)

    def test_back_from_github_is_asked_at_once_and_at_most_once_a_minute(self):
        self.floor.ask(self.mine, "/api/v1/repositories")
        asked = len(self.floor.gh.user)
        self.floor.gh.reachable.append(rl.UNSEEN)
        for nearly in ("back=yes", "back=1&back=1", "back="):
            self.assertEqual(len(self.floor.ask(self.mine, "/api/v1/repositories?" + nearly)[1]["repositories"]), 4)
        self.assertEqual(len(self.floor.gh.user), asked)
        self.assertEqual(len(self.floor.ask(self.mine, "/api/v1/repositories?back=1")[1]["repositories"]), 5)
        self.assertEqual(len(self.floor.ask(self.mine, "/api/v1/repositories?back=1")[1]["repositories"]), 5)
        self.assertEqual(len(self.floor.gh.user), asked + 2)                       # the listing's own two questions, once

    def test_each_installation_is_described_from_the_same_answer(self):
        said = self.floor.ask(self.mine, "/api/v1/repositories")
        self.assertEqual(said[1]["installations"], [{"account": "example", "selected": False, "count": 4}])

    def test_signed_out_it_says_nothing(self):
        status, said, *_ = lam.read(self.floor.copy(lam.event("GET", "/api/v1/repositories")))
        self.assertEqual((status, said), (401, {"error": "Sign in with GitHub to see this.", "sign_in": True}))


class Settings(unittest.TestCase):
    def build(self, *argv, **env):
        err = io.StringIO()
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "made-up", **env}, clear=True), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            built = app.build(list(argv))
        return built, err.getvalue()

    SIGNS_IN = ("--repo", "example/shop", "--sign-in", "Iv1.0123456789abcdef")

    def test_each_is_held_to_its_form_and_refused_in_words(self):
        for env, words in (({"FACTORY_APP_SLUG": "Factory Floor"}, "--app-slug"), ({"FACTORY_APP_SLUG": "-floor"}, "--app-slug"), ({"FACTORY_APP_SLUG": "a" * 101}, "--app-slug"),
                           ({"FACTORY_APP_SLUG": "floor/../x"}, "--app-slug"), ({"FACTORY_ACCOUNT": "http://account.example.com/setup"}, "--account"),
                           ({"FACTORY_ACCOUNT": "https://account.example.com/setup?x=1"}, "--account"), ({"FACTORY_ACCOUNT": "https://account.example.com/#x"}, "--account"),
                           ({"FACTORY_ACCOUNT": "https://a@account.example.com/"}, "--account"), ({"FACTORY_ACCOUNT": "javascript:alert(1)"}, "--account")):
            with self.subTest(env=env):
                built, said = self.build(*self.SIGNS_IN, **env)
                self.assertEqual(built, 2)
                self.assertIn(words, said)
                self.assertIn("Nothing was started.", said)

    def test_they_go_with_a_sign_in(self):
        for env in ({"FACTORY_APP_SLUG": "factory-floor"}, {"FACTORY_ACCOUNT": "https://account.example.com/setup"}):
            built, said = self.build("--repo", "example/shop", **env)
            self.assertEqual(built, 2)
            self.assertIn("go with --sign-in", said)

    def test_the_slug_makes_one_link_and_nothing_else(self):
        self.assertEqual(app.install_page("factory-floor"), "https://github.com/apps/factory-floor/installations/new")
        for bad in ("", "x/y", "a" * 101, "UPPER", "a--b"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                app.install_page(bad)
        built, said = self.build(*self.SIGNS_IN, FACTORY_APP_SLUG="factory-floor", FACTORY_ACCOUNT="https://account.example.com/setup")
        self.assertNotEqual(built, 2, said)

    def test_a_floor_that_signs_nobody_in_has_no_listing(self):
        status, said = app.answer(app.Projects({SHOP: "t"}), "/api/v1/repositories", {})
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
