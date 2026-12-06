"""One server, several projects: sign in once, see the floors GitHub lets you in to, and none of the others."""
import contextlib
import http.client
import http.server
import io
import json
import os
import pathlib
import stat
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
from unittest import mock

from factory import app, keep, signin
from factory import history as kept_history

NAME = "floor.example.com"
SHOP, SITE, TILL = "example/shop", "example/site", "example/till"
WRITE, READ = {"push": True, "pull": True}, {"pull": True}
REPORT = {"days": 7, "rules": "r", "open": [], "accepted": [], "closed": [], "lines": None}


class Resp:
    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, *most):
        return self.body


class SignInGitHub:
    """GitHub's sign-in addresses, made up: the next person to finish a code is `who`. With `lasts`, their token
    lapses and comes with a refresh token; asked to renew, it answers with `renewed` (a token's name, "down" for
    no answer, or None for GitHub's no)."""

    def __init__(self):
        self.who, self.lasts, self.renewed, self.renewals = "A", None, None, 0

    def __call__(self, req, timeout):
        if req.full_url == signin.DEVICE:
            return Resp({"device_code": "dev-1", "user_code": "ABCD-1234", "verification_uri": "https://github.com/login/device", "interval": 5, "expires_in": 900})
        more = lambda name: {"expires_in": self.lasts, "refresh_token": "refresh-" + name, "refresh_token_expires_in": 15897600} if self.lasts else {}      # noqa: E731
        if b"grant_type=refresh_token" in req.data:
            self.renewals += 1
            if self.renewed == "down":
                raise urllib.error.URLError("unreachable")
            return Resp({"access_token": self.renewed, **more(self.renewed)} if self.renewed else {"error": "bad_refresh_token"})
        return Resp({"access_token": self.who, **more(self.who)})


class World:
    """Made-up GitHub for the projects themselves: what each person may do on each (`rights[(person, project)]`:
    permissions, "gone" for no such project for them, "down" for no answer), and a count of what was asked."""

    def __init__(self, test, projects=(SHOP, SITE, TILL), let_in="write"):
        self.rights, self.asked, self.read, self.now, self.wall = {}, [], [], [0.0], [0.0]
        self.unset = set()           # projects with no factory file on their default branch
        world = self

        class Hub:
            def __init__(self, repo, token):
                self.repo, self.token = repo, token

            def _request(self, method, path, body=None, accept=None):
                if self.repo in world.unset:
                    raise urllib.error.HTTPError("u", 404, "Not Found", {}, None)
                return b"version: 1\n"

            def get(self, path):
                world.asked.append((self.token, self.repo))
                right = world.rights.get((self.token, self.repo), "gone")
                if right == "refused":                   # GitHub refuses the token itself: asked once more with a renewed one, if there is one (app.Renewing)
                    was, mine = self.token, world.people[self.token]
                    if not (mine.renewer and mine.renewer(was)) or self.token == was:
                        raise urllib.error.HTTPError("u", 401, "Bad credentials", {}, None)
                    world.people[self.token] = mine
                    return self.get(path)
                if right == "down":
                    raise OSError("unreachable")
                if right == "gone":
                    raise urllib.error.HTTPError("u", 404, "Not Found", {}, None)
                if right == "limited":
                    raise urllib.error.HTTPError("u", 403, "rate limited", {}, None)
                return {"permissions": right}

        def gather(gh, cfg, days, keep_events=True, remembered=None):
            world.read.append((gh.token, gh.repo))
            return {**REPORT, "repository": gh.repo, "as_of": f"2026-01-16T12:{len(world.read):02d}:00Z"}
        for patch in (mock.patch.object(app.status, "gather", gather), mock.patch.object(app.config, "parse", lambda text: {})):
            patch.start()
            test.addCleanup(patch.stop)
        self.people = {}

        def make(token):
            mine = app.Floors(token, clock=lambda: self.now[0], whoami=lambda: {"login": "person-" + token.lower(), "name": None})
            mine.floors = {name: app.Projects({name: token}, clock=lambda: self.now[0], hub=Hub, start=lambda work: work(), room=self.signins.rooms.get(name), whoami=mine.whoami)
                           for name in self.signins.projects}
            self.people[token] = mine
            return mine
        self.github = SignInGitHub()
        self.signins = app.SignIns("Iv1.client", list(projects), opener=self.github, clock=lambda: self.wall[0], make=make, let_in=let_in)

    def sign_in(self, who):
        """(how the door answered, the session's id)."""
        self.github.who = who
        sid, _ = self.signins.begin()
        self.wall[0] += 6
        return self.signins.check(sid), sid

    def later(self, seconds):
        self.now[0] += seconds
        self.wall[0] += seconds


def ids(listing):
    return [one["id"] for one in listing]


class TheDoor(unittest.TestCase):
    def setUp(self):
        self.world = World(self)

    def test_somebody_let_in_to_one_of_three_is_signed_in_and_shown_that_one(self):
        self.world.rights[("A", SITE)] = WRITE
        how, sid = self.world.sign_in("A")
        self.assertEqual(how, "signed_in")
        mine = self.world.signins.projects_for(sid)
        self.assertEqual(mine.listing(), [{"id": SITE, "standing": "write", "archived": False, "may": ["look"]}])
        self.assertEqual(sorted(set(self.world.asked)), [("A", SHOP), ("A", SITE), ("A", TILL)])      # each project was asked about, as that person

    def test_each_project_says_what_the_person_may_do_there(self):
        self.world = World(self, let_in="read")
        self.world.rights.update({("A", SHOP): {"admin": True, "push": True, "pull": True}, ("A", SITE): WRITE, ("A", TILL): READ})
        _, sid = self.world.sign_in("A")
        self.assertEqual([(one["id"], one["standing"]) for one in self.world.signins.projects_for(sid).listing()], [(SHOP, "admin"), (SITE, "write"), (TILL, "read")])

    def test_somebody_let_in_to_none_is_not_signed_in_and_nothing_of_theirs_is_kept(self):
        self.world.rights.update({("A", SHOP): READ, ("A", TILL): "gone"})      # may read one, which is not enough here; no such project for them, twice
        self.assertEqual(self.world.sign_in("A")[0], "not_allowed")
        self.assertEqual((self.world.signins.signed, self.world.signins.pending), ({}, {}))

    def test_when_github_cannot_say_about_any_they_could_be_let_in_to_nobody_comes_in_on_a_guess(self):
        for unknown in ("down", "limited"):
            self.world.rights.update({("A", SHOP): unknown, ("A", SITE): "gone", ("A", TILL): READ})
            self.assertEqual(self.world.sign_in("A")[0], "unchecked", unknown)
        self.assertEqual(self.world.signins.signed, {})

    def test_a_yes_on_one_project_is_enough_whatever_github_says_or_does_not_say_about_the_others(self):
        self.world.rights.update({("A", SHOP): "down", ("A", SITE): WRITE, ("A", TILL): "limited"})
        how, sid = self.world.sign_in("A")
        self.assertEqual((how, ids(self.world.signins.projects_for(sid).listing())), ("signed_in", [SITE]))      # shown the one, and not the two GitHub would not say about

    def test_let_in_read_is_asked_project_by_project_too(self):
        self.world = World(self, let_in="read")
        self.world.rights.update({("A", SHOP): READ, ("A", SITE): "gone"})
        how, sid = self.world.sign_in("A")
        self.assertEqual((how, ids(self.world.signins.projects_for(sid).listing())), ("signed_in", [SHOP]))

    def test_the_real_thing_gives_a_person_one_token_and_a_floor_for_each_project_behind_its_own_room(self):
        signins = app.SignIns("Iv1.client", [SHOP, SITE], let_in="write")
        mine = signins.make("made-up-token")
        self.assertIsInstance(mine, app.Floors)
        self.assertEqual(list(mine.floors), [SHOP, SITE])
        for name, floor in mine.floors.items():
            self.assertEqual((floor.names(), floor.hubs[name].token, floor.hubs[name].repo), ([name], "made-up-token", name))
            self.assertIs(floor.room, signins.rooms[name])
            self.assertIsInstance(floor.hubs[name].opener, app.Renewing)        # a token GitHub refuses is renewed, once
            self.assertIs(floor.hubs[name].opener.person, mine)


class OnYourOwnMachine(unittest.TestCase):
    def test_signing_in_without_a_door_shows_the_one_project_whatever_github_says_of_it(self):
        world = World(self, projects=(SHOP,), let_in="")
        self.assertEqual(world.signins.rooms, {})
        for right, listed in ((WRITE, {"id": SHOP, "standing": "write", "archived": False, "may": ["look"]}), ("gone", {"id": SHOP}), ("down", {"id": SHOP})):
            world.rights[("A", SHOP)] = right
            how, sid = world.sign_in("A")
            mine = world.signins.projects_for(sid)
            self.assertEqual((how, mine.listing()), ("signed_in", [listed]), right)      # nobody is turned away: it is their own machine and their own access
            self.assertIs(mine.floor(SHOP), mine.floors[SHOP])
            with self.assertRaises(app.NotFound):
                mine.floor(SITE)


class AsTheSessionGoesOn(unittest.TestCase):
    def setUp(self):
        self.world = World(self)
        self.world.rights.update({("A", SHOP): WRITE, ("A", SITE): WRITE})
        how, sid = self.world.sign_in("A")
        self.assertEqual(how, "signed_in")
        self.mine = self.world.signins.projects_for(sid)

    def answer(self, path):
        return app.answer(self.mine, "/api/v1/" + path, {})

    def test_a_project_they_are_not_let_in_to_is_answered_exactly_as_one_the_server_has_never_heard_of(self):
        unknown = self.answer("projects/example/nothing/state")
        self.assertEqual(unknown, (404, {"error": "This server does not answer for that project."}))
        for what in ("describe", "state", "history", "access", "cost", "state?fresh=1", "state?watch=1"):
            self.assertEqual(self.answer(f"projects/{TILL}/{what}"), unknown, what)
            self.assertEqual(self.answer(f"projects/{SHOP}/{what}")[0], 503 if what == "cost" else 200, what)      # (the made-up GitHub has no runs to cost: not a 404)
        for what in ("release", "go-ahead", "merge", "send-back", "bin", "unbin"):
            self.assertEqual(app.act(self.mine, f"/api/v1/projects/{TILL}/{what}", {}, b"{}"), unknown, what)
            self.assertEqual(app.act(self.mine, f"/api/v1/projects/example/nothing/{what}", {}, b"{}"), unknown, what)
        self.assertEqual(ids(self.answer("projects")[1]["projects"]), [SHOP, SITE])

    def test_a_project_with_no_factory_file_is_said_to_be_not_set_up_only_to_somebody_let_in_to_it(self):
        self.world.unset.update({SHOP, TILL})            # neither is set up: they are let in to the shop, and not to the till
        unknown = self.answer("projects/example/nothing/describe")
        for what in ("describe", "state"):
            code, said = self.answer(f"projects/{SHOP}/{what}")
            self.assertEqual((code, said.get("not_set_up"), said.get("guide")), (503, True, app.SETUP_GUIDE), what)
            self.assertEqual(self.answer(f"projects/{TILL}/{what}"), unknown, what)         # word for word what a project the server never heard of is answered
        self.assertEqual(ids(self.answer("projects")[1]["projects"]), [SHOP, SITE])      # being let in is unchanged by it

    def test_asking_about_a_project_they_were_never_let_in_to_asks_github_nothing(self):
        asked, read = len(self.world.asked), len(self.world.read)
        for _ in range(3):
            self.world.later(app.KEPT_SECONDS + 1)
            for what in ("state", "access", "cost"):
                self.assertEqual(self.answer(f"projects/{TILL}/{what}")[0], 404)
        self.assertEqual((len(self.world.asked), len(self.world.read)), (asked, read))      # so how long the answer takes says nothing either

    def test_access_taken_away_on_one_project_closes_that_one_and_leaves_the_other(self):
        self.assertEqual(self.answer(f"projects/{SHOP}/state")[0], 200)
        self.world.rights[("A", SHOP)] = READ                                   # GitHub no longer lets them write to the shop
        self.assertEqual(self.answer(f"projects/{SHOP}/state")[0], 200)         # (what GitHub said is kept for a few minutes, as for one project)
        self.world.later(app.KEPT_SECONDS + 1)
        self.assertEqual(self.answer(f"projects/{SHOP}/state"), (404, {"error": "This server does not answer for that project."}))
        self.assertEqual(self.answer(f"projects/{SHOP}/history")[0], 404)
        self.assertEqual(app.act(self.mine, f"/api/v1/projects/{SHOP}/merge", {}, b'{"change": 1}')[0], 404)
        self.assertEqual(ids(self.answer("projects")[1]["projects"]), [SITE])
        self.assertEqual(self.answer(f"projects/{SITE}/state")[0], 200)
        self.world.rights[("A", SHOP)] = "gone"                                 # and a private project they can no longer see at all: the same
        self.world.later(app.REFUSED_SECONDS + 1)
        self.assertEqual(self.answer(f"projects/{SHOP}/state")[0], 404)

    def test_access_given_back_or_newly_given_shows_when_the_floors_are_listed_again(self):
        self.world.rights[("A", TILL)] = WRITE
        self.assertEqual(ids(self.answer("projects")[1]["projects"]), [SHOP, SITE])        # GitHub's no is not asked about again for a minute
        self.world.later(app.REFUSED_SECONDS + 1)
        self.assertEqual(ids(self.answer("projects")[1]["projects"]), [SHOP, SITE, TILL])
        self.assertEqual(self.answer(f"projects/{TILL}/state")[0], 200)

    ENDED = (401, {"error": "GitHub no longer lets you in to any project here, so you have been signed out.", "sign_in": True, "ended": "no_access"})

    def test_every_project_taken_away_ends_the_sign_in_and_forgets_the_token(self):
        signins = self.world.signins
        (sid, held), = signins.signed.items()
        self.world.rights.update({("A", SHOP): "gone", ("A", SITE): READ})      # a real no from GitHub on each: one gone for them, one they may only read
        self.world.later(app.KEPT_SECONDS + 1)
        self.assertEqual(self.answer("projects"), self.ENDED)
        self.assertEqual((signins.signed, signins.projects_for(sid)), ({}, None))                 # signed out: the next request is told to sign in
        self.assertEqual((held["token"], held["refresh"], held["over"]), (None, None, True))      # and nothing of theirs is kept
        self.assertEqual((self.mine.token, [floor.tokens for floor in self.mine.floors.values()]), ("", [{SHOP: ""}, {SITE: ""}, {TILL: ""}]))
        self.assertIsNone(signins._renew(held))

    def test_the_last_floor_closing_under_somebody_ends_the_sign_in_too(self):
        self.world.rights.update({("A", SHOP): "gone", ("A", SITE): READ})
        self.world.later(app.KEPT_SECONDS + 1)
        self.assertEqual(self.answer(f"projects/{SHOP}/state")[0], 404)         # one floor closed: GitHub has not been asked about the other
        self.assertEqual(len(self.world.signins.signed), 1)
        self.assertEqual(self.answer(f"projects/{SITE}/state"), self.ENDED)     # the other, and with it the last
        self.assertEqual(self.world.signins.signed, {})

    def test_deciding_on_the_last_floor_that_closed_is_answered_the_same_way(self):
        self.world.rights.update({("A", SHOP): "gone", ("A", SITE): "gone"})
        self.world.later(app.KEPT_SECONDS + 1)
        self.assertEqual(app.act(self.mine, f"/api/v1/projects/{SHOP}/merge", {}, b'{"change": 1}')[0], 404)
        self.assertEqual(app.act(self.mine, f"/api/v1/projects/{SITE}/merge", {}, b'{"change": 1}'), self.ENDED)

    def test_nobody_is_signed_out_on_a_blip(self):
        signins = self.world.signins
        for blip in ("down", "limited"):
            self.world.rights.update({("A", SHOP): "gone", ("A", SITE): blip})  # a no on one, and no answer about the other
            self.world.later(4 * app.KEPT_SECONDS)
            code, said = self.answer("projects")
            self.assertEqual((code, len(signins.signed)), (503, 1), blip)       # not a no on every one: still signed in, and told what is true
            self.assertEqual(said, {"error": "GitHub could not be asked which projects here are open to you. Try again shortly."})
            for name in (SHOP, SITE):
                self.assertIn(self.answer(f"projects/{name}/state")[0], (404, 503), blip)
            self.assertEqual(len(signins.signed), 1, blip)
        self.world.rights.update({("A", SHOP): "down", ("A", SITE): "down"})    # GitHub wholly out of reach, for as long as you like
        for _ in range(6):
            self.world.later(4 * app.KEPT_SECONDS)
            self.assertEqual(self.answer("projects")[0], 503)
            self.assertIn(self.answer(f"projects/{SHOP}/state")[0], (404, 503))
        self.assertEqual(len(signins.signed), 1)
        self.world.rights.update({("A", SHOP): WRITE, ("A", SITE): WRITE})      # and when it is back, so are they
        self.world.later(app.REFUSED_SECONDS + 1)
        self.assertEqual(ids(self.answer("projects")[1]["projects"]), [SHOP, SITE])

    def test_a_no_that_has_aged_is_asked_again_before_it_counts_towards_signing_anybody_out(self):
        self.world.rights.update({("A", SHOP): "gone", ("A", SITE): READ})
        self.world.later(app.KEPT_SECONDS + 1)
        self.assertEqual(self.answer(f"projects/{SHOP}/state")[0], 404)         # a no on the shop, now
        self.world.rights[("A", SHOP)] = WRITE                                  # ...and access given back
        self.world.later(app.REFUSED_SECONDS + 1)
        self.assertEqual(self.answer(f"projects/{SITE}/state")[0], 404)         # a no on the site, a minute later: the shop's no is too old to count
        self.assertEqual(len(self.world.signins.signed), 1)
        self.assertEqual(ids(self.answer("projects")[1]["projects"]), [SHOP])

    def test_github_not_answering_keeps_a_floor_open_a_short_while_and_then_closes_it(self):
        self.assertEqual(self.answer(f"projects/{SHOP}/state")[0], 200)
        self.world.rights[("A", SHOP)] = "down"
        self.world.later(app.KEPT_SECONDS + 1)
        self.assertEqual(self.answer(f"projects/{SHOP}/state")[0], 200)         # GitHub said yes a short while ago
        listed = self.answer("projects")[1]["projects"]
        self.assertEqual((ids(listed), listed[0]["standing"], listed[0]["may"]), ([SHOP, SITE], "write", ["look"]))      # and it is still listed, by that yes, to look at
        self.world.later(3 * app.KEPT_SECONDS)
        code, said = self.answer(f"projects/{SHOP}/state")
        self.assertEqual(code, 503)                                             # not for ever: closed, and said in words to somebody who was let in
        self.assertIn("could not be asked whether this project is still open to you", said["error"])
        self.assertEqual(ids(self.answer("projects")[1]["projects"]), [SITE])
        self.assertEqual(self.answer(f"projects/{SITE}/access")[0], 200)        # the grace and its end are that project's alone
        self.world.rights[("A", SHOP)] = WRITE
        self.world.later(app.REFUSED_SECONDS + 1)
        self.assertEqual(self.answer(f"projects/{SHOP}/state")[0], 200)

    def test_a_no_from_github_is_not_softened_by_github_then_going_quiet(self):
        self.world.rights[("A", SHOP)] = "gone"
        self.world.later(app.KEPT_SECONDS + 1)
        self.assertEqual(self.answer(f"projects/{SHOP}/state")[0], 404)
        self.world.rights[("A", SHOP)] = "down"
        self.world.later(app.REFUSED_SECONDS + 1)
        self.assertEqual(self.answer(f"projects/{SHOP}/state")[0], 404)         # no grace after a no


class ATokenGitHubRefuses(unittest.TestCase):
    """GitHub refuses the person's token before its time, and the renewal that would mend it cannot be asked."""

    def setUp(self):
        self.world = World(self)
        self.world.github.lasts = 28800
        self.world.rights.update({("A", SHOP): WRITE, ("A", SITE): WRITE, ("A2", SHOP): WRITE, ("A2", SITE): WRITE})
        how, self.sid = self.world.sign_in("A")
        self.assertEqual(how, "signed_in")
        self.mine = self.world.signins.projects_for(self.sid)
        self.assertEqual(self.answer(f"projects/{SHOP}/state")[0], 200)
        self.world.rights.update({("A", SHOP): "refused", ("A", SITE): "refused"})
        self.world.later(app.KEPT_SECONDS + 1)

    def answer(self, path):
        return app.answer(self.mine, "/api/v1/" + path, {})

    def test_it_is_said_that_github_could_not_be_asked_and_not_that_no_floor_is_open(self):
        self.world.github.renewed = "down"
        self.assertEqual(self.answer("projects"), (503, {"error": "GitHub could not be asked which projects here are open to you. Try again shortly."}))
        for what in ("state", "history", "access"):
            code, said = self.answer(f"projects/{SHOP}/{what}")
            self.assertEqual(code, 503, what)                                   # not "this server does not answer for that project"
            self.assertIn("GitHub could not be asked whether this project is still open to you", said["error"])
        self.assertEqual(app.act(self.mine, f"/api/v1/projects/{SHOP}/merge", {}, b'{"change": 1}')[0], 409)      # nothing is decided meanwhile: said in words
        self.assertEqual(len(self.world.signins.signed), 1)                     # and nobody is signed out for it

    def test_a_project_they_were_never_let_in_to_is_still_answered_as_one_nobody_has_heard_of(self):
        self.world.github.renewed = "down"
        self.answer("projects")
        asked = len(self.world.asked)
        unknown = self.answer("projects/example/nothing/state")
        self.assertEqual(unknown[0], 404)
        self.assertEqual(self.answer(f"projects/{TILL}/state"), unknown)        # nothing is told of a project that was never theirs,
        self.assertEqual(len(self.world.asked), asked)                          # and nothing asked

    def test_it_mends_as_soon_as_the_renewal_may_be_tried_again_and_not_a_minute_later(self):
        self.world.github.renewed = "down"
        self.assertEqual(self.answer("projects")[0], 503)
        self.assertEqual(self.answer(f"projects/{SHOP}/state")[0], 503)
        self.assertEqual(self.world.github.renewals, 1)                         # GitHub's token address is not asked again for each of these
        self.world.github.renewed = "A2"                                        # GitHub is back
        self.world.later(app.RENEW_AGAIN + 1)
        self.assertLess(app.RENEW_AGAIN, app.REFUSED_SECONDS)
        self.assertEqual(self.answer(f"projects/{SHOP}/state")[0], 200)
        self.assertEqual(ids(self.answer("projects")[1]["projects"]), [SHOP, SITE])
        self.assertEqual((self.mine.token, self.world.github.renewals), ("A2", 2))

    def test_a_renewal_github_answers_with_a_no_ends_the_sign_in_as_it_always_did(self):
        self.world.github.renewed = None
        self.assertNotEqual(self.answer("projects")[0], 200)
        self.assertIsNone(self.world.signins.projects_for(self.sid))


class NothingCrosses(unittest.TestCase):
    """What the people let in share, they share project by project."""

    def setUp(self):
        self.world = World(self)
        self.world.rights.update({("A", SHOP): WRITE, ("A", SITE): WRITE, ("B", SHOP): WRITE, ("C", SITE): WRITE})
        self.a, self.b, self.c = (self.world.signins.projects_for(self.world.sign_in(who)[1]) for who in "ABC")

    def test_each_project_has_a_room_of_its_own(self):
        rooms = self.world.signins.rooms
        self.assertEqual(sorted(rooms), [SHOP, SITE, TILL])
        for one, other in ((SHOP, SITE), (SITE, TILL), (SHOP, TILL)):
            for what in ("history", "asked", "acting", "turns", "costs"):
                self.assertIsNot(getattr(rooms[one], what), getattr(rooms[other], what), what)
        for mine in (self.a, self.b, self.c):
            for name, floor in mine.floors.items():
                self.assertIs(floor.room, rooms[name])
                self.assertIs(floor.histories[name], rooms[name].history)       # the kept history,
                self.assertIs(floor.costs[name], rooms[name].costs)             # the cost report,
                self.assertIs(floor.asked, rooms[name].asked)                   # the "already asked" marks,
                self.assertIs(floor.acting, rooms[name].acting)                 # and the one-at-a-time lock for decisions

    def test_a_reading_is_handed_to_the_others_let_in_to_that_project_and_to_nobody_else(self):
        self.assertEqual(app.answer(self.a, f"/api/v1/projects/{SHOP}/state", {})[0], 200)
        self.assertEqual(self.world.read, [("A", SHOP)])
        code, state = app.answer(self.b, f"/api/v1/projects/{SHOP}/state", {})
        self.assertEqual((code, state["repository"], self.world.read), (200, SHOP, [("A", SHOP)]))      # B is given A's reading of the shop
        code, state = app.answer(self.c, f"/api/v1/projects/{SITE}/state", {})
        self.assertEqual((code, state["repository"], self.world.read), (200, SITE, [("A", SHOP), ("C", SITE)]))      # the site is read for itself
        self.assertEqual(app.answer(self.c, f"/api/v1/projects/{SHOP}/state", {})[0], 404)      # and C, who is not let in to the shop, is shown none of it
        self.assertEqual(app.answer(self.b, f"/api/v1/projects/{SITE}/state", {})[0], 404)
        self.assertIsNone(self.world.signins.rooms[TILL].newest)

    def test_the_token_is_the_persons_own_and_the_same_on_every_floor(self):
        for who, mine in (("A", self.a), ("B", self.b), ("C", self.c)):
            self.assertEqual({gh.token for floor in mine.floors.values() for gh in floor.hubs.values()}, {who})


class OverTheWire(unittest.TestCase):
    def setUp(self):
        self.world = World(self)
        self.world.rights.update({("A", SHOP): WRITE, ("A", SITE): WRITE, ("B", TILL): WRITE})
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.handler(None, b"<p>the page</p>", self.world.signins, app.Site("https://" + NAME), app.Callers(most=50)))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, cookie=None, host=NAME):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        headers = {"Host": host, "X-Forwarded-For": "203.0.113.9", **({"Cookie": cookie} if cookie else {})}
        if method == "POST":
            headers.update({"Content-Type": "application/json", "X-Factory": "decide", "Origin": "https://" + NAME})
        conn.request(method, path, body="{}" if method == "POST" else None, headers=headers)
        resp = conn.getresponse()
        raw, cookie = resp.read(), resp.getheader("Set-Cookie")
        conn.close()
        return resp.status, (json.loads(raw) if raw.startswith(b"{") else raw), cookie

    def sign_in(self, who):
        self.world.github.who = who
        cookie = self.ask("POST", "/api/v1/sign-in")[2].split(";")[0]
        self.world.wall[0] += 6
        return cookie, self.ask("POST", "/api/v1/sign-in/check", cookie)[1]["state"]

    def test_one_sign_in_shows_each_person_their_own_floors_and_hides_the_rest(self):
        a, how = self.sign_in("A")
        self.assertEqual(how, "signed_in")
        b, _ = self.sign_in("B")
        self.assertEqual(ids(self.ask("GET", "/api/v1/projects", a)[1]["projects"]), [SHOP, SITE])
        self.assertEqual(ids(self.ask("GET", "/api/v1/projects", b)[1]["projects"]), [TILL])
        unknown = self.ask("GET", "/api/v1/projects/example/nothing/state", a)[:2]
        self.assertEqual(unknown[0], 404)
        self.assertEqual(self.ask("GET", f"/api/v1/projects/{TILL}/state", a)[:2], unknown)
        self.assertEqual(self.ask("GET", f"/api/v1/projects/{SHOP}/state", b)[:2], unknown)
        self.assertEqual(self.ask("POST", f"/api/v1/projects/{SHOP}/merge", b)[:2], unknown)
        self.assertEqual(self.ask("GET", f"/api/v1/projects/{SHOP}/state", a)[1]["repository"], SHOP)
        self.assertEqual(self.ask("GET", f"/api/v1/projects/{TILL}/state", b)[1]["repository"], TILL)

    def test_somebody_let_in_to_none_is_told_so_at_the_door(self):
        cookie, how = self.sign_in("Z")
        self.assertEqual(how, "not_allowed")
        self.assertEqual(self.ask("GET", "/api/v1/projects", cookie)[0], 401)

    def test_somebody_github_no_longer_lets_in_to_anything_is_signed_out_and_told_why(self):
        a, _ = self.sign_in("A")
        b, _ = self.sign_in("B")
        self.assertEqual(self.ask("GET", f"/api/v1/projects/{SHOP}/state", a)[0], 200)
        self.world.rights.update({("A", SHOP): READ, ("A", SITE): "gone"})
        self.world.later(app.KEPT_SECONDS + 1)
        code, said, cookie = self.ask("GET", "/api/v1/projects", a)
        self.assertEqual((code, said), (401, {"error": "GitHub no longer lets you in to any project here, so you have been signed out.", "sign_in": True, "ended": "no_access"}))
        self.assertIn("__Host-factory_session=;", cookie)                       # the session's cookie is taken away
        self.assertIn("Max-Age=0", cookie)
        code, said, _ = self.ask("GET", f"/api/v1/projects/{SHOP}/state", a)    # after that they are anybody who has not signed in
        self.assertEqual((code, said), (401, {"error": "Sign in with GitHub to see this.", "sign_in": True}))
        self.assertEqual(self.ask("POST", f"/api/v1/projects/{SHOP}/merge", a)[0], 401)
        self.assertFalse(self.ask("GET", "/api/v1/me", a)[1]["signed_in"])
        self.assertEqual(ids(self.ask("GET", "/api/v1/projects", b)[1]["projects"]), [TILL])      # and nobody else is touched

    def test_nobody_who_has_not_signed_in_is_told_which_projects_are_here_or_how_many(self):
        seen = [self.ask("GET", path)[:2] for path in ("/", "/api/v1/me", "/api/v1/projects", f"/api/v1/projects/{SHOP}/state", "/api/v1/projects/example/nothing/state", "/healthz")]
        self.assertEqual(seen[3], seen[4])                                      # a project here and one that is not: the same 401
        self.assertEqual(self.ask("GET", "/healthz", host="10.0.0.7")[:2], (200, b"ok\n"))
        for _, body in seen:
            text = body.decode() if isinstance(body, bytes) else json.dumps(body)
            for name in (SHOP, SITE, TILL, "example"):
                self.assertNotIn(name, text)


class Kept(unittest.TestCase):
    def test_several_projects_are_each_kept_in_a_folder_of_their_own(self):
        with tempfile.TemporaryDirectory() as tmp:
            top = keep.Files(pathlib.Path(tmp) / "kept")
            shop, site = keep.under(top, "Example/Shop"), keep.under(top, "example/site")
            self.assertEqual((shop.directory, site.directory), (pathlib.Path(tmp) / "kept/example/shop", pathlib.Path(tmp) / "kept/example/site"))      # small letters: GitHub's names are the same either way
            shop.save(keep.SHARED_NAME, "the shop's")
            site.save(keep.SHARED_NAME, "the site's")
            self.assertEqual((shop.load(keep.SHARED_NAME), site.load(keep.SHARED_NAME), keep.under(top, TILL).load(keep.SHARED_NAME)), ("the shop's", "the site's", None))
            for folder in ("kept", "kept/example", "kept/example/shop"):
                self.assertEqual(stat.S_IMODE(os.stat(pathlib.Path(tmp) / folder).st_mode), 0o700, folder)      # for the app's own eyes, all the way down
            self.assertEqual(stat.S_IMODE(os.stat(pathlib.Path(tmp) / "kept/example/shop/history.json").st_mode), 0o600)

    def test_no_two_projects_can_come_to_one_folder_and_no_name_can_climb_out(self):
        top = keep.Files(pathlib.Path("/kept"))
        names = ["a/b__c", "a__b/c", "a-b/c", "a/b-c", "a.b/c", "a/b.c", "a/b", "a_b/c", "a/_b", "_a/b", "-a/b", "a/-b"]
        self.assertEqual(len({keep.under(top, name).directory for name in names}), len(names))
        for name in names:
            self.assertEqual(keep.under(top, name).directory.parent.parent, pathlib.Path("/kept"), name)
        for bad in ("../x", "x/..", "./x", "x/.", ".x/y", "x/.y", "a/b/c", "a", "", "a//b", "/a/b", "a/b/", "a\\b/c", "a/b c", "a/b\n", "a/b%2f..", "é/b", "a/" + "b" * 101):
            with self.assertRaises(keep.KeepError, msg=bad):
                keep.under(top, bad)

    def test_in_a_bucket_each_project_is_under_its_own_prefix(self):
        sent = []

        def opener(req, timeout):
            sent.append((req.get_method(), req.full_url))
            return Resp({})
        top = keep.Bucket("factory-kept", "floors/team", "eu-west-2", access=lambda: {"id": "made-up", "secret": "made-up", "token": "", "until": None}, opener=opener)
        keep.under(top, SHOP).save(keep.SHARED_NAME, "{}")
        keep.under(keep.Bucket("factory-kept", "", "eu-west-2", access=top.access, opener=opener), "Example/_site").load(keep.SHARED_NAME)
        self.assertEqual(sent, [("PUT", "https://factory-kept.s3.eu-west-2.amazonaws.com/floors/team/example/shop/history.json"),
                                ("GET", "https://factory-kept.s3.eu-west-2.amazonaws.com/example/_site/history.json")])

    def test_a_history_kept_for_one_project_is_not_another_projects(self):
        with tempfile.TemporaryDirectory() as tmp:
            top = keep.Files(pathlib.Path(tmp))
            shop = kept_history.History(keeper=keep.under(top, SHOP), name=keep.SHARED_NAME)
            shop.note({"change": 7, "step": "asked_merge", "when": "2026-01-16T12:00:00Z", "by": "example-person"})
            shop.save()
            for _ in range(100):
                if not shop.saving:
                    break
                threading.Event().wait(0.02)
            self.assertIn("asked_merge", (pathlib.Path(tmp) / "example/shop/history.json").read_text())
            self.assertEqual(kept_history.History(keeper=keep.under(top, SITE), name=keep.SHARED_NAME).steps, {})
            self.assertEqual(len(kept_history.History(keeper=keep.under(top, SHOP), name=keep.SHARED_NAME).steps), 1)


class Starting(unittest.TestCase):
    HOSTED = ("--sign-in", "Iv1.abcdef0123456789", "--hosted", "https://" + NAME, "--no-open")

    def run_main(self, *argv, env=None):
        out, err, made = io.StringIO(), io.StringIO(), []

        def signins(*a, **how):
            made.append((a, how))
            raise OSError("stop here: nothing is listened on in a test")
        with mock.patch.dict(os.environ, env or {}, clear=True), contextlib.redirect_stderr(err), contextlib.redirect_stdout(out), mock.patch.object(app, "SignIns", signins), \
                mock.patch.object(app, "find_project", lambda environ, run=None: environ.get("GITHUB_REPOSITORY", "")):
            code = app.main(list(argv))
        return code, out.getvalue() + err.getvalue(), made

    def projects(self, *argv, env=None):
        code, said, made = self.run_main(*argv, env=env)
        return made[0][0][1] if made else said

    def test_repo_may_be_given_more_than_once_and_the_environment_may_hold_a_list(self):
        self.assertEqual(self.projects(*self.HOSTED, "--repo", SHOP, "--repo", SITE), [SHOP, SITE])
        self.assertEqual(self.projects(*self.HOSTED, env={"GITHUB_REPOSITORIES": f"{SHOP}, {SITE} ,{TILL},"}), [SHOP, SITE, TILL])
        self.assertEqual(self.projects(*self.HOSTED, "--repo", TILL, env={"GITHUB_REPOSITORIES": f"{SHOP},{SITE}"}), TILL)      # what is typed wins over the environment
        self.assertEqual(self.projects(*self.HOSTED, env={"GITHUB_REPOSITORIES": f"{SHOP},{SITE}", "GITHUB_REPOSITORY": TILL}), [SHOP, SITE])

    def test_one_project_is_started_exactly_as_before(self):
        self.assertEqual(self.projects(*self.HOSTED, "--repo", SHOP), SHOP)
        self.assertEqual(self.projects(*self.HOSTED, env={"GITHUB_REPOSITORY": SHOP}), SHOP)
        self.assertEqual(self.projects(*self.HOSTED, env={"GITHUB_REPOSITORIES": SHOP}), SHOP)
        self.assertEqual(self.projects(*self.HOSTED, "--repo", "not a project", env={"GITHUB_REPOSITORY": SHOP}), SHOP)
        self.assertIn("Which project?", self.projects(*self.HOSTED))

    def test_a_list_that_is_not_all_projects_or_names_one_twice_or_is_too_long_is_refused(self):
        for bad, why in (((SHOP, "not a project"), "This is not one"), ((SHOP, "example/shop/extra"), "This is not one"), ((SHOP, "../etc"), "This is not one"),
                         ((SHOP, SITE, SHOP), "example/shop is given twice"), ((SHOP, "Example/SHOP"), "is given twice"),
                         (tuple(f"example/p{n}" for n in range(app.MAX_PROJECTS + 1)), f"{app.MAX_PROJECTS} projects at most")):
            for how in ({"argv": [arg for name in bad for arg in ("--repo", name)]}, {"env": {"GITHUB_REPOSITORIES": ",".join(bad)}}):
                code, said, made = self.run_main(*self.HOSTED, *how.get("argv", []), env=how.get("env"))
                self.assertEqual((code, made), (2, []), bad)
                self.assertIn(why, said)
        self.assertEqual(len(self.projects(*self.HOSTED, env={"GITHUB_REPOSITORIES": ",".join(f"example/p{n}" for n in range(app.MAX_PROJECTS))})), app.MAX_PROJECTS)

    def test_several_projects_go_with_hosted_only(self):
        for env in ({"GITHUB_TOKEN": "x" * 20}, {"GITHUB_TOKEN": "x" * 20, "GITHUB_REPOSITORIES": f"{SHOP},{SITE}"}):
            argv = () if "GITHUB_REPOSITORIES" in env else ("--repo", SHOP, "--repo", SITE)
            for more in ((), ("--sign-in", "Iv1.abcdef0123456789")):
                code, said, made = self.run_main(*argv, *more, "--no-open", env=env)
                self.assertEqual((code, made), (2, []))
                self.assertIn("Several projects go with --hosted", said)

    def test_one_project_is_kept_where_it_always_was_and_several_each_in_their_own_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, said, made = self.run_main(*self.HOSTED, "--repo", SHOP, "--keep", tmp)
            one = made[0][1]["history"]
            self.assertEqual((one.keeper.directory, one.name), (pathlib.Path(tmp), "example__shop.history.json"))
            code, said, made = self.run_main(*self.HOSTED, "--repo", SHOP, "--repo", SITE, "--keep", tmp)
            several = made[0][1]["history"]
            self.assertEqual({name: (one.keeper.directory, one.name) for name, one in several.items()},
                             {SHOP: (pathlib.Path(tmp) / "example/shop", "history.json"), SITE: (pathlib.Path(tmp) / "example/site", "history.json")})
            self.assertIn("each project's in a folder of its own", said)
        signins = app.SignIns("Iv1.client", [SHOP, SITE], let_in="write", history=several)
        self.assertEqual([signins.rooms[name].history is several[name] for name in (SHOP, SITE)], [True, True])


class WhatWasLeft(unittest.TestCase):
    """The figure for GitHub's hourly allowance is each floor's own, from the end of its own last reading."""

    def test_each_floor_says_what_github_said_when_its_own_reading_ended_and_goes_on_saying_it(self):
        account = {"left": 5000}                         # one login, one allowance at GitHub

        class Hub:
            def __init__(self, repo, token):
                self.repo, self.counts, self.allowance = repo, {"asked": 0, "free": 0, "paid": 0}, None

            def start_counting(self):
                self.counts = {"asked": 0, "free": 0, "paid": 0}

            def _request(self, method, path, body=None, accept=None):
                return b"version: 1\n"

            def get(self, path):
                return {"permissions": {"push": True, "pull": True}}

        def gather(gh, cfg, days, keep_events=True, remembered=None):
            paid = {"example/shop": 581, "example/site": 1042}[gh.repo]
            account["left"] -= paid
            gh.counts, gh.allowance = {"asked": paid, "free": 0, "paid": paid}, {"limit": 5000, "remaining": account["left"], "resets": 0}
            return {"repository": gh.repo, "days": 7, "rules": "r", "open": [], "accepted": [], "closed": [], "lines": None, "as_of": "2026-01-16T12:00:00Z"}
        now = [0.0]
        with mock.patch.object(app.status, "gather", gather), mock.patch.object(app.config, "parse", lambda text: {}):
            floors = app.Projects({"example/shop": "t", "example/site": "t"}, clock=lambda: now[0], hub=Hub, start=lambda work: work())
            shop = floors.state("example/shop")
            site = floors.state("example/site")
            now[0] = 60                                  # the same minute or the next: nothing is read again
            again = floors.state("example/shop")
        self.assertIsNot(floors.hubs["example/shop"], floors.hubs["example/site"])       # a hub for each floor, each with the last word GitHub gave IT
        self.assertEqual((shop["github"]["allowance"]["remaining"], site["github"]["allowance"]["remaining"]), (4419, 3377))
        self.assertEqual(site["github"]["last_reading"]["paid"], 1042)           # the difference is what was spent between the two
        self.assertEqual((again["as_of"], account["left"]), (shop["as_of"], 3377))      # kept with the reading, and handed out again with it:
        self.assertEqual(again["github"]["allowance"]["remaining"], 4419)        # 4,419, though the login now has 3,377
        # So the page does not call it what is left now: it is what was left after the reading whose time it gives.
        page = app.PAGE.read_text(encoding="utf-8")
        self.assertIn('" GitHub requests left after it"', page)
        self.assertNotIn("left this hour", page)


class ThePage(unittest.TestCase):
    """The page is one file with no build step; what it does about floors is read from its source."""

    def setUp(self):
        self.page = app.PAGE.read_text(encoding="utf-8")

    def part(self, begin, end):
        start = self.page.index(begin)
        return self.page[start:self.page.index(end, start)]

    def test_the_app_is_called_by_the_projects_name_and_a_floor_is_still_a_factory_floor(self):
        self.assertIn("<title>Open Factory Floor</title>", self.page)
        self.assertIn("<h1>Open Factory Floor</h1>", self.page)
        self.assertNotIn("The factory floor</", self.page)
        self.assertIn("No factory floor here is open to you", self.page)       # one project's floor keeps its plain name

    def test_it_asks_which_floors_are_theirs_and_names_the_one_shown_in_the_address(self):
        choose = self.part("function chooseFloor()", "document.getElementById(\"floors\").addEventListener")
        self.assertIn("[asked, recall()].find(name => ids.includes(name)) || ids[0]", choose)      # the address's, else the last chosen, else the first: only ever one of theirs
        self.assertIn('history.replaceState(null, "", "#" + project)', choose)
        self.assertIn("if (floors.length < 2)", choose)                         # with one floor there is no chooser, and no name in the address
        self.assertIn("el(\"option\", null, f.id)", choose)                     # a project's name is put on the page as text
        self.assertIn('<select class="project" id="floors" hidden', self.page)

    def test_the_chooser_is_as_wide_as_the_name_chosen_and_is_still_the_browsers_own(self):
        choose = self.part("function chooseFloor()", "document.getElementById(\"floors\").addEventListener")
        self.assertLess(choose.index("pick.replaceChildren("), choose.index("chooserWidth(pick);"))      # measured once its names are in it
        width = self.part("function chooserWidth(pick)", "function chooseFloor()")
        self.assertIn('only = el("option", null, pick.value)', width)            # a chooser that holds the chosen name alone, as text,
        self.assertIn('probe.style.cssText = "position: absolute; visibility: hidden; width: auto;"', width)      # measured out of sight,
        self.assertIn('probe.removeAttribute("id"); probe.setAttribute("aria-hidden", "true"); probe.tabIndex = -1;', width)      # never reached by keyboard or read out,
        self.assertIn("probe.remove();", width)                                  # and thrown away
        self.assertIn('pick.style.width = wide ? Math.ceil(wide) + "px" : "";', width)
        self.assertIn('<select class="project" id="floors" hidden aria-label="Which factory floor"', self.page)      # a real chooser: the keyboard works it as it does any other
        self.assertIn("select.project { background: transparent;", self.page)
        self.assertIn("max-width: 100%; box-sizing: border-box; }", self.page)   # a long name still never runs off a narrow window

    def test_what_is_remembered_in_the_browser_is_only_asked_for_inside_a_try(self):
        import re
        for store in ("localStorage", "sessionStorage"):
            uses = [m.start() for m in re.finditer(store + r"\.", self.page)]
            self.assertTrue(uses)
            for at in uses:
                line = self.page[self.page.rindex("\n", 0, at):self.page.index("\n", at)]
                self.assertIn("try {", line[:line.index(store)], line)

    def test_going_to_another_floor_starts_the_page_afresh_so_nothing_is_carried_over(self):
        self.assertIn("function goToFloor(name) { remember(name); history.replaceState(null, \"\", \"#\" + name); location.reload(); }", self.page)
        self.assertIn('window.addEventListener("hashchange", () => { const name = named(); if (name && name !== project) location.reload(); });', self.page)
        self.assertIn('document.getElementById("floors").addEventListener("change", e => goToFloor(e.target.value));', self.page)
        self.assertEqual(self.page.count("project = "), 2)                      # set once, when the page chooses its floor (and declared): never changed under what is drawn

    def test_somebody_let_in_to_none_is_told_so_with_their_name_and_a_way_out(self):
        self.assertIn("if (!floors.length) {", self.page)
        none = self.part("function noFloor()", "\n}\n")
        self.assertIn('"You are signed in" + (me && me.login ? " as @" + me.login : "")', none)
        self.assertIn('.textContent = ', none)
        self.assertIn('<button id="nofloor-out" type="button">Sign out</button>', self.page)
        self.assertIn('document.getElementById("nofloor-out").addEventListener("click", signOut);', self.page)

    def test_a_floor_that_closes_while_they_look_sends_them_to_another_of_theirs(self):
        self.assertIn("no.gone = r.status === 404;", self.page)
        self.assertIn("else if (e.gone && me && me.sign_in && await closedToMe()) leaveFloor();", self.page)      # only when the server says it is no longer one of theirs: no going round in circles

    def test_with_one_click_the_button_goes_to_the_servers_own_address_and_shows_no_code(self):
        go = self.part('document.getElementById("signin-go").addEventListener', "const got = await send(\"sign-in\", {});")
        self.assertIn('if (oneClick) { location.assign("/signin/start"); return; }', go)
        self.assertIn("oneClick = !!me.one_click;", self.page)
        self.assertIn('<p id="signin-ended" hidden>Your sign-in here has ended. Sign in again to carry on.</p>', self.page)
        self.assertIn("if (me && me.sign_in) oneClick = !!me.one_click;", self.page)      # known for somebody signed in too: their sign-in may end while they look

    def test_a_sign_in_the_server_ended_shows_the_sign_in_card_with_the_reason(self):
        self.assertIn('if (no.signIn && body.ended === "no_access") endedWhy = "no_access";', self.page)
        ask = self.part("function askToSignIn()", "\n}\n")
        self.assertIn('briefly("factory.ended", endedWhy || "1"); return location.reload();', ask)      # nothing of the session stays in the page
        self.assertIn('const ended = briefly("factory.ended") || endedWhy', ask)
        self.assertIn('if (ended === "no_access") said.textContent = "GitHub no longer lets you in to any project here, so you have been signed out.', ask)
        self.assertIn("said.hidden = !ended;", ask)


if __name__ == "__main__":
    unittest.main()
