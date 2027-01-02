"""A floor whose projects are records in its store (FACTORY_PROJECTS=store: app.listed, served.Listed). The door
asks GitHub, with the person's own access, which repositories they can reach (factory/reach.py), keeps those the
list serves, and asks about each exactly as the fixed list's door does. The list can only withhold a project; every
"no" is the same 404 with nothing asked of GitHub; "cannot tell" is never a yes or a no; and a floor started without
the setting is unchanged (the rest of the suite, unchanged, says that).

Each floor here is started by the real app.build from its settings, which loads factory.reach for such a floor
alone (tests/test_reach.py). AWS and GitHub are made up."""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import sys
import threading
import time
import types
import unittest
import urllib.error
import urllib.parse
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import test_on_lambda as lam  # noqa: E402
import test_reach as rch  # noqa: E402
from factory import app, kept, on_lambda, reach, review_gate, served, shared, store  # noqa: E402
import made_up_http as httperror

ROOT = pathlib.Path(__file__).resolve().parent.parent
SHOP, SITE, TILL, MINE, UNSEEN, NOTHING = "example/shop", "example/site", "example/till", "example/mine", "example/unseen", "example/nothing"
SITE_ID = "Example/Site"         # the site's record names it in capitals of its own: that is its name on this floor
WRITE, READ = {"push": True, "pull": True}, {"pull": True}
# GitHub's number for each repository, and whether it is private.
REPOS = {SHOP: (101, False), SITE: (102, True), TILL: (103, False), MINE: (104, False), UNSEEN: (105, False)}
NOT_HERE = [404, {"error": "This server does not answer for that project."}]
LINK = "https://example.com/served/"
def kept_as(name, number=None):
    """What a listed floor keeps a project's things under: its name in small letters, and its repository's number."""
    return f"{name.lower()}#{number or REPOS[name.lower()][0]}"


LOOK_ONLY = {"error": "Write access is switched off for this project on this floor."}


def named(project):
    return {"factory": "jobs", "project": project}


def shown(said):
    """What is compared of an answer: a 404's whole body (word for word), anything else by its status alone."""
    return [said[0], said[1]] if said[0] == 404 else [said[0]]


class GitHub:
    """GitHub, made up, for a floor's projects and people. Each repository's own description, with the person's
    permissions, to a project's hub (`Hub`: kept.KeptHub's place); and the two /user questions, to a person's hub
    (reach.UserHub, through kept.Keepalive's place: `user_opener`). Everything asked is written down."""

    def __init__(self):
        self.repos = {name: {"id": number, "private": private} for name, (number, private) in REPOS.items()}
        self.rights = {SHOP: WRITE, SITE: WRITE, TILL: READ, MINE: WRITE, UNSEEN: WRITE}      # by project, or by (token, project): permissions, or "gone"
        self.reachable = [SHOP, SITE, TILL, MINE]        # the repositories GitHub says the person can reach (all of them, through one installation)
        self.asked, self.user = [], []                   # (token, project) asked of a project's hub; (token, path) asked under /user
        self.fail, self.refuse, self.gate = None, set(), None      # /user: answer with this (a status, bytes, an exception); tokens refused (401); called before each answer
        self.timeouts, self.slow = [], 0.0               # /user: the timeout each question was sent with; how long GitHub takes to answer each (a socket's timeout is kept)

    def add(self, name, number, private=False, right=WRITE):
        self.repos[name.lower()] = {"id": number, "private": private}
        self.rights[name.lower()] = right

    def right(self, token, project):
        return self.rights.get((token, project.lower()), self.rights.get(project.lower(), "gone"))

    def hub(self):
        github = self

        class Hub:
            def __init__(self, repo, token, store=None, opener=None):
                self.repo, self.token, self.counts, self.allowance = repo, token, {"asked": 3, "free": 1, "paid": 2}, None

            def _request(self, method, path, body=None, accept=None):
                return b"version: 1\n"

            def raw_file(self, path, ref):
                return "version: 1\n"

            def get(self, path):
                github.asked.append((self.token, self.repo))
                right, repo = github.right(self.token, self.repo), github.repos.get(self.repo.lower())
                if right == "gone" or repo is None:
                    raise httperror.HTTPError("u", 404, "Not Found", {}, None)
                if right == "down":
                    raise OSError("GitHub could not be reached")
                return {**repo, "visibility": "private" if repo["private"] else "public", "permissions": right}
        return Hub

    def user_opener(self, req, timeout=None):
        token = (req.get_header("Authorization") or "")[len("Bearer "):]
        url = urllib.parse.urlsplit(req.full_url)
        assert (url.scheme, url.netloc) == ("https", "api.github.com"), req.full_url
        self.user.append((token, url.path))
        self.timeouts.append(timeout)
        if self.slow:
            time.sleep(min(self.slow, timeout))
            if self.slow > timeout:
                raise TimeoutError("timed out")          # (as a socket that waited its timeout)
        if self.gate is not None:
            self.gate(token, url.path)
        limits = {**rch.LIMITS, "x-ratelimit-remaining": "4000"}
        if token in self.refuse or self.fail == 401:
            raise httperror.HTTPError(req.full_url, 401, "no", limits, io.BytesIO(b"{}"))
        if isinstance(self.fail, int):
            raise httperror.HTTPError(req.full_url, self.fail, "no", limits, io.BytesIO(b"{}"))
        if isinstance(self.fail, bytes):
            return rch.Answer(self.fail, limits)
        if self.fail is not None:
            raise self.fail
        query = urllib.parse.parse_qs(url.query)
        size, number = int(query["per_page"][0]), int(query["page"][0])
        cut = slice((number - 1) * size, number * size)
        if url.path == "/user/installations":
            body = {"total_count": 1, "installations": [{"id": 1, "account": {"login": "example"}}][cut]}
        elif url.path == "/user/installations/1/repositories":
            every = [{"id": self.repos[name.lower()]["id"], "full_name": name, "private": self.repos[name.lower()]["private"],
                      "visibility": "private" if self.repos[name.lower()]["private"] else "public", "permissions": {"pull": True}} for name in self.reachable]
            body = {"total_count": len(every), "repositories": every[cut]}
        else:
            raise AssertionError(url.path)
        raw = json.dumps(body).encode()
        tag = '"%x"' % (hash(raw) & 0xFFFFFFFF)
        if req.get_header("If-none-match") == tag:
            raise httperror.HTTPError(req.full_url, 304, "Not Modified", {**limits, "ETag": tag}, io.BytesIO(b""))
        return rch.Answer(raw, {**limits, "ETag": tag})

    def installations(self, since=0):
        """How many times the list of installations was asked for (the first of the door's questions) since `since`."""
        return sum(1 for _, path in self.user[since:] if path == "/user/installations")


class Refusing:
    """A store that cannot be asked: what served.Listed reads the list through, when it cannot be read."""

    def get(self, key):
        raise store.Unreachable("The store could not be reached.")


class Floor:
    """A listed floor on AWS Lambda, built by the real app.build from the function's settings (FACTORY_PROJECTS=store,
    no GITHUB_REPOSITORY), and the made-up GitHub above. `records`: the shop, the site
    (its record in capitals of its own, and no deciding), the till and the unseen project are served; `mine` is not."""

    def __init__(self, test, records=True, **settings):
        for patch in (mock.patch.object(review_gate, "RETRY_SECONDS", 0),):
            patch.start()
            test.addCleanup(patch.stop)
        self.world = lam.Function(test, GITHUB_REPOSITORY=None, FACTORY_PROJECTS="store", **settings)
        self.gh = GitHub()
        for patch in (mock.patch.object(kept, "KeptHub", self.gh.hub()), mock.patch.object(kept, "Keepalive", lambda: self.gh.user_opener)):
            patch.start()
            test.addCleanup(patch.stop)
        self.wall = [time.time()]
        self.copy = self.new_copy()
        if records:
            self.put(SHOP)
            self.put(SITE_ID, decide=False)
            self.put(TILL)
            self.put(UNSEEN)

    def new_copy(self):
        copy = self.world.copy()
        assert copy.ready(), self.world.log()
        copy.signins.own_clock.clock = lambda: self.wall[0]           # what a copy remembers by itself (the door's answers, KEPT_SECONDS)
        copy.signins.serving.clock = lambda: self.wall[0]             # the list's own short memory, and a record's lapsing
        return copy

    def later(self, seconds):
        self.wall[0] += seconds

    def put(self, name, number=None, show="always", decide=True, until=None):
        number = number if number is not None else self.gh.repos[name.lower()]["id"]
        self.copy.signins.store.put(served.key(name), served.record(name, number, show, decide, until), until=until)

    def remove(self, name):
        self.copy.signins.store.delete(served.key(name))

    def sign_in(self, copy=None):
        """Sign in with one click, through the function, each time from an address of its own (five sign-ins are
        begun from one address in ten minutes at most). -> (status, body, the session's cookie or None)."""
        copy, self.callers = copy or self.copy, getattr(self, "callers", 0) + 1
        source = f"203.0.113.{self.callers}"
        _, _, cookies, headers = lam.read(copy(lam.event("GET", "/signin/start", source=source)))
        attempt = cookies[-1].split(";")[0]
        state = dict(urllib.parse.parse_qsl(headers["Location"].partition("?")[2]))["state"]
        status, body, cookies, _ = lam.read(copy(lam.event("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "the-code", "state": state}), cookies=(attempt,), source=source)))
        mine = next((one.split(";")[0] for one in cookies if one.startswith("__Host-factory_session=") and one.split(";")[0] != "__Host-factory_session="), None)
        return status, body, mine

    def ask(self, mine, path, copy=None, method="GET", body=None):
        status, said, *_ = lam.read((copy or self.copy)(lam.event(method, path, lam.OWN if method == "POST" else (), body, cookies=(mine,) if mine else ())))
        return status, said

    def about(self, mine, project, what="access", copy=None):
        return self.ask(mine, f"/api/v1/projects/{project}/{what}", copy)

    def press(self, mine, project, copy=None):
        return self.ask(mine, f"/api/v1/projects/{project}/go-ahead", copy, "POST", b'{"request": 7}')

    def listing(self, mine, copy=None):
        return self.ask(mine, "/api/v1/projects", copy)

    def floors(self, mine, copy=None):
        return (copy or self.copy).signins.projects_for(mine.split("=", 1)[1])

    def jobs(self, project, number=None):
        found = self.world.table.items.get(f"{lam.HOST}|room/{kept_as(project, number or self.gh.repos[project.lower()]['id'])}")
        return sorted(json.loads(found["value"]["S"]).get("jobs") or {}) if found else []

    def unreadable(self, copy=None):
        """The list cannot be read on this copy (the store answers nothing about it), and nothing it held is used."""
        serving = (copy or self.copy).signins.serving
        was, serving.store, serving.held = serving.store, Refusing(), {}
        return lambda: (setattr(serving, "store", was), setattr(serving, "held", {}))


def ids(said):
    return [one["id"] for one in said[1]["projects"]]


def together(*works):
    gate, out = threading.Barrier(len(works)), [None] * len(works)

    def run(i, work):
        gate.wait(5)
        out[i] = work()
    threads = [threading.Thread(target=run, args=(i, work)) for i, work in enumerate(works)]
    for one in threads:
        one.start()
    for one in threads:
        one.join(20)
    return out


class Settings(unittest.TestCase):
    def refused(self, words, **settings):
        """Built from these settings on Lambda: not built, why said in its log, and every request answered 503."""
        world = lam.Function(self, **settings)
        copy = world.copy()
        self.assertFalse(copy.ready(), settings)
        self.assertIn(words, world.log(), settings)
        status, _, _, headers = lam.read(copy(lam.event("GET", "/api/v1/me")))
        self.assertEqual((status, headers.get("Retry-After")), (503, str(on_lambda.AGAIN_SECONDS)), settings)
        self.doCleanups()

    def test_each_setting_that_cannot_be_is_refused_at_start_as_a_bad_theme_is(self):
        self.refused("There is no theme called 'nope'", FACTORY_THEME="nope")           # (the way it is matched: a bad theme)
        cases = [
            ("is `store`, or not given at all", {"FACTORY_PROJECTS": "files", "GITHUB_REPOSITORY": None}),
            ("is `store`, or not given at all", {"FACTORY_PROJECTS": "Store", "GITHUB_REPOSITORY": None}),
            ("give no --repo, GITHUB_REPOSITORY or GITHUB_REPOSITORIES with it", {"FACTORY_PROJECTS": "store"}),
            ("give no --repo, GITHUB_REPOSITORY or GITHUB_REPOSITORIES with it", {"FACTORY_PROJECTS": "store", "GITHUB_REPOSITORY": None, "GITHUB_REPOSITORIES": f"{SHOP},{SITE}"}),
            ("--not-served-link (or FACTORY_NOT_SERVED_LINK) takes the https address", {"FACTORY_PROJECTS": "store", "GITHUB_REPOSITORY": None, "FACTORY_NOT_SERVED_LINK": "http://example.com/"}),
            ("--not-served-link (or FACTORY_NOT_SERVED_LINK) takes the https address", {"FACTORY_PROJECTS": "store", "GITHUB_REPOSITORY": None, "FACTORY_NOT_SERVED_LINK": "https://a@example.com/"}),
            ("goes with --projects store", {"FACTORY_NOT_SERVED_LINK": LINK}),
        ]
        for words, settings in cases:
            self.refused(words, **settings)

    def test_this_version_starts_it_with_or_without_the_link_and_hands_its_door_factory_reach(self):
        self.assertFalse(hasattr(app, "REACH"))                                   # (no seam left: build loads it itself)
        for more in ({}, {"FACTORY_NOT_SERVED_LINK": LINK}):
            world = lam.Function(self, FACTORY_PROJECTS="store", GITHUB_REPOSITORY=None, **more)
            copy = world.copy()
            self.assertTrue(copy.ready(), world.log())
            self.assertNotIn("cannot serve the projects kept as records in its store", world.log())
            self.assertIs(copy.signins.reaching, reach)
            self.assertIs(copy.signins.make("t").reaching, reach)
            self.doCleanups()

    def test_it_goes_only_with_a_hosted_floor_behind_a_sign_in_with_a_store(self):
        def build(*argv):
            err = io.StringIO()
            with mock.patch.dict(os.environ, {}, clear=True), contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                return app.build(list(argv)), err.getvalue()
        hosted = ("--hosted", "https://floor.example.com", "--sign-in", "Iv1.0123456789abcdef")
        for argv in (("--projects", "store"), (*hosted, "--projects", "store")):
            made, said = build(*argv)
            self.assertEqual(made, 2, argv)
            self.assertIn("--projects store (FACTORY_PROJECTS=store) goes with --hosted, --sign-in and --store", said)
        made, said = build(*hosted, "--projects", "store", "--repo", SHOP, "--store", "dynamodb://t")
        self.assertEqual(made, 2)
        self.assertIn("give no --repo", said)
        made, said = build(*hosted, "--projects", "store", "--store", "dynamodb://t")      # (and the store's own: it needs its kept place and key)
        self.assertEqual(made, 2)
        self.assertIn("--store goes with --hosted, --keep s3://BUCKET/PREFIX and --keep-sign-ins KEY", said)

    def test_the_hosting_tool_holds_both_settings(self):
        spec = importlib.util.spec_from_file_location("aws_serverless", ROOT / "hosting" / "aws_serverless.py")
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        self.assertIn("FACTORY_PROJECTS", tool.SETTINGS)
        self.assertIn("FACTORY_NOT_SERVED_LINK", tool.SETTINGS)
        # (Since 0.100.0 the tool sets them itself, with `create --projects store` and `--not-served-link`: tests/test_hosting_serverless.py.)
        self.assertEqual((tool.PROJECTS, tool.STORED, tool.LINK), ("FACTORY_PROJECTS", "store", "FACTORY_NOT_SERVED_LINK"))

    def test_the_link_is_checked_as_the_setup_guide_is_and_has_no_default(self):
        self.assertEqual(app.not_served_link(""), "")
        self.assertEqual(app.not_served_link(LINK), LINK)
        for bad in ("http://example.com/", "https://", "https://a b/", "https://u:p@example.com/", "ftp://example.com/", "https://example.com/\\x", "https://" + "a" * 500):
            with self.assertRaises(ValueError, msg=bad):
                app.not_served_link(bad)


class Start(unittest.TestCase):
    def test_a_listed_floor_starts_asking_the_table_once_and_walking_nothing(self):
        world = lam.Function(self, GITHUB_REPOSITORY=None, FACTORY_PROJECTS="store")
        copy = world.copy()
        self.assertTrue(copy.ready(), world.log())
        self.assertEqual([op for op, *_ in world.table.asked], ["GetItem"])      # is the table there: and not one record read
        self.assertEqual((copy.signins.rooms.made(), copy.signins.project, copy.signins.projects, copy.signins.room), ({}, None, [], None))
        self.assertIn("The factory floor for the projects kept as records in its store answers at https://", world.log())
        self.assertTrue(app.listed(copy.signins) and type(copy.signins.serving) is served.Listed)
        self.assertIs(copy.signins.serving.store, copy.signins.store)            # the very store the floor keeps everything else in

    def test_on_a_machine_of_its_own_the_start_says_so_and_walks_nothing(self):
        class Server:
            def __init__(self, *a):
                pass

            def serve_forever(self):
                raise KeyboardInterrupt

            def server_close(self):
                pass
        args = types.SimpleNamespace(bind="", port=0, decide=False, let_in="write", no_open=True, sign_in="Iv1.0123456789abcdef")
        built = app.Built(args, app.Site("https://floor.example.com"), [], True, True, lambda: (None, None), serving=served.Listed(store.Memory()), listed=True)
        out = io.StringIO()
        with mock.patch.object(app, "build", lambda argv=None: built), mock.patch.object(app.http.server, "ThreadingHTTPServer", Server), \
                mock.patch.object(app.signal, "signal", lambda *a: None), contextlib.redirect_stdout(out):
            self.assertEqual(app.main([]), 0)
        self.assertIn("The Open Factory Floor app for the projects kept as records in its store is hosted at https://floor.example.com/", out.getvalue())

    def test_what_makes_a_listed_floor_is_said_and_nothing_else_is_one(self):
        listed = served.Listed(store.Memory())
        with self.assertRaises(ValueError):
            app.Floors("t", serving=served.Fixed([SHOP]), listed=True)
        self.assertFalse(app.listed(app.Floors("t", serving=listed)))             # handed the list, and not made a listed floor: every walk still refuses
        self.assertTrue(app.listed(app.Floors("t", serving=listed, listed=True)))
        for wrong in ({"serving": served.Fixed([SHOP]), "reaching": reach}, {"serving": listed}, {"serving": listed, "reaching": reach, "standing": lambda mine: "write"}):
            with self.assertRaises(ValueError, msg=wrong):
                app.SignIns("Iv1.client", (), let_in="write", listed=True, **wrong)
        with self.assertRaises(ValueError):
            app.SignIns("Iv1.client", [SHOP], let_in="write", listed=True, serving=listed, reaching=reach)
        signins = app.SignIns("Iv1.client", (), let_in="write", listed=True, serving=listed, reaching=reach)
        self.assertEqual((signins.project, signins.room, signins.rooms.made(), signins.up_front(), signins.make("t").floors), (None, None, {}, None, {}))
        with self.assertRaises(TypeError):                                        # nothing asks the door about a first project: there is none
            signins.standing(signins.make("t"))


class TheDoor(unittest.TestCase):
    def setUp(self):
        self.floor = Floor(self)
        status, _, self.mine = self.floor.sign_in()
        self.assertEqual(status, 200)

    def test_the_listing_is_what_github_lets_the_person_in_to_and_the_list_serves(self):
        said = self.floor.listing(self.mine)
        self.assertEqual((said[0], ids(said), said[1]["more"]), (200, [SHOP, SITE_ID], False))
        self.assertEqual({one["standing"] for one in said[1]["projects"]}, {"write"})

    def test_opening_a_project_says_who_is_looking_too_and_nobody_else_is_told_anything(self):
        status, said = self.floor.about(self.mine, SHOP, "open")
        self.assertEqual((status, said["me"], said["access"]), (200, self.floor.ask(self.mine, "/api/v1/me")[1], self.floor.about(self.mine, SHOP)[1]))
        self.assertEqual(self.floor.about(None, SHOP, "open")[0], 401)
        self.assertEqual(self.floor.about(self.mine, TILL, "open"), self.floor.about(self.mine, TILL))

    def test_every_no_is_the_same_404_word_for_word_and_asks_github_nothing(self):
        # Unknown; let in on GitHub and not served; served and never let in; served and not among those the person
        # can reach; each in other capitals too; every route, and a decision.
        floor, answers = self.floor, []
        for name in (NOTHING, MINE, TILL, UNSEEN, "Example/Nothing", "EXAMPLE/MINE", "Example/Till", "example/UNSEEN"):
            for what in ("describe", "state", "history", "access", "cost"):
                was = len(floor.gh.asked), len(floor.gh.user)
                said = floor.about(self.mine, name, what)
                answers.append(said)
                self.assertEqual((len(floor.gh.asked), len(floor.gh.user)), was, (name, what))
            was = len(floor.gh.asked), len(floor.gh.user)
            answers.append(floor.press(self.mine, name))
            self.assertEqual((len(floor.gh.asked), len(floor.gh.user)), was, name)
        self.assertEqual({json.dumps(shown(one)) for one in answers}, {json.dumps(NOT_HERE)})
        self.assertFalse([made for made in floor.copy.signins.rooms.made() if made.startswith((MINE, UNSEEN, NOTHING))])      # and nothing was made for any of them

    def test_each_spelling_of_a_project_reaches_its_one_floor_and_room(self):
        floor = self.floor
        for spelling in (SHOP, "Example/Shop", "EXAMPLE/SHOP"):
            status, said = floor.about(self.mine, spelling)
            self.assertEqual((status, said["project"]), (200, SHOP), spelling)
        for spelling in (SITE, SITE_ID, "EXAMPLE/SITE"):
            status, said = floor.about(self.mine, spelling, "describe")
            self.assertEqual(status, 200, spelling)
        self.assertEqual(sorted(floor.copy.signins.rooms.made()), sorted([kept_as(SHOP), kept_as(SITE_ID), kept_as(TILL)]))      # one each, for its record's repository
        self.assertEqual(sorted(floor.floors(self.mine).floors), sorted([SHOP, SITE_ID, TILL]))

    def test_a_job_left_under_one_spelling_is_found_under_another_with_one_room(self):
        floor = self.floor
        self.assertEqual(floor.about(self.mine, "EXAMPLE/SHOP", "state")[0], 503)      # the first reading, left to be done
        self.assertEqual(floor.jobs(SHOP), ["reading"])
        self.assertEqual(floor.world.api.invoked[-1][1], named(SHOP))           # the run asked for names it by its record's name
        jobs = floor.new_copy()
        self.assertEqual(jobs(named("Example/Shop")), {"factory": "jobs", "done": 1})
        self.assertEqual((floor.jobs(SHOP), sorted(jobs.signins.rooms.made()), len(floor.world.read)), ([], [kept_as(SHOP)], 1))
        self.assertEqual(floor.about(self.mine, "Example/Shop", "state")[0], 200)

    def test_github_is_asked_with_the_persons_own_token_and_from_one_hub(self):
        token = self.floor.floors(self.mine).token
        self.assertEqual({one for one, _ in self.floor.gh.user}, {token})
        self.assertEqual({one for one, _ in self.floor.gh.asked}, {token})
        self.assertIsInstance(self.floor.floors(self.mine).user_hub, reach.UserHub)

    def test_the_door_is_asked_again_after_kept_seconds_and_finds_what_changed(self):
        floor, mine = self.floor, self.mine
        was = floor.gh.installations()
        floor.put(MINE)                                                           # served now, and the person can reach it: each page reads the list
        floor.later(6)
        self.assertEqual(ids(floor.listing(mine)), [SHOP, SITE_ID, MINE])         # (since 0.101.0: within the list's own memory, five seconds)
        self.assertEqual(floor.about(mine, MINE)[0], 200)
        floor.gh.add("example/new", 106)                                          # served, and GitHub newly lets the person reach it: not before the door asks again
        floor.put("example/new")
        floor.gh.reachable = [*floor.gh.reachable, "example/new"]
        floor.later(6)
        self.assertEqual(ids(floor.listing(mine)), [SHOP, SITE_ID, MINE])
        self.assertEqual(floor.about(mine, "example/new"), (404, NOT_HERE[1]))    # not among the candidates GitHub named: nothing asked
        self.assertEqual(floor.gh.installations(), was)
        floor.later(app.KEPT_SECONDS + 1)
        self.assertEqual(ids(floor.listing(mine)), [SHOP, SITE_ID, MINE, "example/new"])
        self.assertEqual(floor.gh.installations(), was + 1)
        self.assertEqual(floor.about(mine, "example/new")[0], 200)
        floor.listing(mine)
        self.assertEqual(floor.gh.installations(), was + 1)                       # kept: not asked again at the next listing


class TheRecordGoverns(unittest.TestCase):
    def setUp(self):
        self.floor = Floor(self)
        status, _, self.mine = self.floor.sign_in()
        self.assertEqual(status, 200)

    def test_a_record_removed_mid_session_shuts_the_project_within_seconds(self):
        floor, mine = self.floor, self.mine
        self.assertEqual(floor.about(mine, SHOP)[0], 200)
        floor.remove(SHOP)
        floor.later(served.CACHE_SECONDS + 1)
        self.assertEqual(list(floor.about(mine, SHOP)), NOT_HERE)
        self.assertEqual(ids(floor.listing(mine)), [SITE_ID])                    # so the page, finding it gone from the listing, moves on (closedToMe)
        self.assertEqual(floor.about(mine, SITE_ID)[0], 200)                    # nobody signed out for it

    def test_a_record_put_back_counts_as_soon_as_the_list_is_read_again(self):
        floor, mine = self.floor, self.mine
        floor.remove(SHOP)
        floor.later(served.CACHE_SECONDS + 1)
        self.assertEqual(list(floor.about(mine, SHOP)), NOT_HERE)
        floor.put(SHOP)
        floor.later(served.CACHE_SECONDS + 1)                                     # (the record's no is not kept as GitHub's is, REFUSED_SECONDS)
        self.assertEqual(floor.about(mine, SHOP)[0], 200)

    def test_a_record_that_lapses_shuts_the_project_when_it_does(self):
        floor, mine = self.floor, self.mine
        floor.put(SHOP, until=int(floor.wall[0]) + 30)
        floor.later(served.CACHE_SECONDS + 1)
        self.assertEqual(floor.about(mine, SHOP)[0], 200)
        floor.later(30)
        self.assertEqual(list(floor.about(mine, SHOP)), NOT_HERE)

    def test_a_repository_turned_private_under_show_public_stops_being_served_when_github_is_asked_again(self):
        floor, mine = self.floor, self.mine
        floor.put(SHOP, show="public")
        floor.later(served.CACHE_SECONDS + 1)
        self.assertEqual(floor.about(mine, SHOP)[0], 200)
        floor.gh.repos[SHOP]["private"] = True
        self.assertEqual(floor.about(mine, SHOP)[0], 200)                        # what GitHub said is kept KEPT_SECONDS, as the standing is
        floor.later(app.KEPT_SECONDS + 1)
        self.assertEqual(list(floor.about(mine, SHOP)), NOT_HERE)
        self.assertEqual(ids(floor.listing(mine)), [SITE_ID])

    def test_a_number_that_is_not_the_records_is_not_served(self):
        floor, mine = self.floor, self.mine
        floor.put(SHOP, number=999)                                               # renamed away, and another made at the name
        floor.later(served.CACHE_SECONDS + 1)
        self.assertEqual(list(floor.about(mine, SHOP)), NOT_HERE)
        fresh = Floor(self)
        fresh.put(SHOP, number=999)
        status, _, other = fresh.sign_in()
        self.assertEqual((status, ids(fresh.listing(other))), (200, [SITE_ID]))   # not even among those the door asks about
        self.assertEqual(list(fresh.about(other, SHOP)), NOT_HERE)


class WhileGitHubIsDown(unittest.TestCase):
    """Somebody GitHub said yes to a short while ago goes on being shown a project while GitHub cannot be reached (the
    fixed list's grace). The record is still read on every question, and held to what GitHub said last."""

    def setUp(self):
        self.floor = Floor(self)
        _, _, self.mine = self.floor.sign_in()
        for project in (SHOP, SITE_ID):
            self.assertEqual(self.floor.about(self.mine, project)[0], 200)     # (the door's yes: GitHub asked a moment ago)
        self.floor.later(app.KEPT_SECONDS + 1)                                    # what GitHub said is old: it is asked again, and cannot be
        self.floor.gh.rights.update({SHOP: "down", SITE: "down"})

    def test_the_grace_holds_while_the_record_still_serves_it(self):
        self.assertEqual((self.floor.about(self.mine, SHOP, "describe")[0], self.floor.about(self.mine, SITE_ID, "describe")[0]), (200, 200))

    def test_a_record_removed_while_github_is_unreachable_shuts_the_project_within_the_lists_memory(self):
        self.floor.remove(SHOP)
        self.floor.later(served.CACHE_SECONDS + 1)
        self.assertEqual(list(self.floor.about(self.mine, SHOP, "describe")), NOT_HERE)
        self.assertEqual(self.floor.about(self.mine, SITE_ID, "describe")[0], 200)

    def test_the_record_is_held_to_what_github_said_last_of_the_repository(self):
        self.floor.put(SITE_ID, show="public", decide=False)                     # the site was private when GitHub last said
        self.floor.later(served.CACHE_SECONDS + 1)
        self.assertEqual(list(self.floor.about(self.mine, SITE_ID, "describe")), NOT_HERE)
        self.assertEqual(self.floor.about(self.mine, SHOP, "describe")[0], 200)


class SameNameAnotherRepository(unittest.TestCase):
    """A record put again at a name for ANOTHER repository (another number: the old one renamed away and a new one
    made at the name, with other people let in) starts with nothing: what is kept for a project is kept for its
    repository (app.kept_name), and never handed to, or written by, the one that has the name after it."""

    def test_the_newcomer_sees_nothing_of_what_was_kept_and_the_old_team_is_shut_out(self):
        floor = Floor(self)
        _, _, old = floor.sign_in()
        old_token = floor.floors(old).token
        floor.world.read_how = lambda gh: floor.world.telling("changes", 3, 9)    # (how far a reading has got: written to the store)
        self.assertEqual(floor.about(old, SHOP, "state")[0], 503)
        self.assertEqual(floor.copy(named(SHOP)), {"factory": "jobs", "done": 1})
        status, reading = floor.about(old, SHOP, "state")
        self.assertEqual(floor.about(old, SHOP, "cost")[0], 200)
        self.assertEqual(floor.copy(named(SHOP)), {"factory": "jobs", "done": 1})
        self.assertIsNotNone(floor.about(old, SHOP, "cost")[1]["report"])
        self.assertEqual(floor.about(old, SHOP, "state?fresh=1")[0], 200)       # a newer reading left to be made, and not made yet
        self.assertEqual((status, floor.jobs(SHOP)), (200, ["reading"]))
        before = {key: dict(value) for key, value in floor.world.table.items.items() if "#101" in key}
        self.assertTrue(any("|progress/example/shop#101" in key for key in before) and any("|made/example/shop#101" in key for key in before))
        read = len(floor.world.read)
        # The shop's name is now another repository's, and the old team may not see it.
        floor.remove(SHOP)
        floor.gh.repos[SHOP]["id"] = 999
        floor.put(SHOP, number=999)
        floor.gh.rights[(old_token, SHOP)] = "gone"
        floor.later(served.CACHE_SECONDS + 1)
        _, _, new = floor.sign_in()
        self.assertIn(SHOP, ids(floor.listing(new)))
        status, said = floor.about(new, SHOP, "state")
        self.assertEqual((status, said.get("reading"), "as_of" in said), (503, True, False))      # nothing kept to show: a first reading, being made
        self.assertEqual(floor.about(new, SHOP, "history")[0], 503)
        cost = floor.about(new, SHOP, "cost")[1]
        self.assertEqual((cost["report"], cost["history"]), (None, []))
        self.assertNotIn("progress", said)
        self.assertEqual(list(floor.about(old, SHOP)), NOT_HERE)                  # the old team: shut out
        self.assertEqual(floor.copy(named(SHOP)), {"factory": "jobs", "done": 2})       # the newcomer's own reading and cost, and not the old team's job
        self.assertEqual(floor.world.read[read:], [floor.floors(new).token])
        self.assertEqual((floor.jobs(SHOP, 101), floor.jobs(SHOP, 999)), (["reading"], []))
        status, said = floor.about(new, SHOP, "state")
        self.assertEqual((status, said["as_of"] != reading["as_of"]), (200, True))
        self.assertEqual({key: dict(value) for key, value in floor.world.table.items.items() if "#101" in key}, before)      # nothing kept for the old one was touched
        kept_places = sorted(name for name in floor.world.s3.held if name.endswith("history.json"))
        self.assertEqual([name.rsplit("/", 4)[1:] for name in kept_places], [["example", "shop", "101", "history.json"], ["example", "shop", "999", "history.json"]])
        # The same repository put back at its name (its own number) is the same repository: it finds its own again.
        floor.gh.repos[SHOP]["id"] = 101
        floor.put(SHOP, number=101)
        del floor.gh.rights[(old_token, SHOP)]
        floor.later(served.CACHE_SECONDS + 1)
        status, said = floor.about(old, SHOP, "state")
        self.assertEqual((status, said["as_of"]), (200, reading["as_of"]))

    def test_two_spellings_still_share_one_room_for_one_repository(self):
        listed = served.Listed(store.Memory())
        listed.store.put(served.key(SHOP), served.record("Example/Shop", 101, "always", False))
        made = []
        rooms = app.OnDemand(lambda entry: made.append(entry) or object(), listed, kept=True)
        self.assertIs(rooms.get(SHOP), rooms.get("EXAMPLE/SHOP"))
        self.assertEqual((list(rooms.made()), [one.id for one in made]), (["example/shop#101"], ["Example/Shop"]))
        listed.store.put(served.key(SHOP), served.record("Example/Shop", 999, "always", False))
        listed.held = {}
        other = rooms.get(SHOP)
        self.assertIsNot(other, rooms.get("example/shop#101") or made)          # (a kept name is never a project's name: nothing is had by it)
        self.assertEqual(sorted(rooms.made()), ["example/shop#101", "example/shop#999"])
        self.assertIsNone(rooms.get("example/shop#101"))


class Deciding(unittest.TestCase):
    def test_a_project_decides_only_when_the_floor_its_record_and_github_all_say_so(self):
        floor = Floor(self)                                                       # FACTORY_DECIDE=1; the shop's record decides, the site's does not
        _, _, mine = floor.sign_in()
        shop, site = floor.about(mine, SHOP)[1], floor.about(mine, SITE_ID)[1]
        self.assertEqual((shop["may"], shop["deciding"], site["may"], site["deciding"]), (["look", "decide"], True, ["look", "decide"], True))
        self.assertEqual({one["id"]: one["may"] for one in floor.listing(mine)[1]["projects"]}, {SHOP: ["look", "decide"], SITE_ID: ["look", "decide"]})
        self.assertEqual((shop.get("by_hand"), site.get("by_hand")), (True, True))      # records with no ending: put there by hand
        self.assertFalse(floor.ask(mine, "/api/v1/me")[1]["read_only"])        # /me: the floor's own hint; each project's own answer is the one that counts
        self.assertNotEqual(floor.press(mine, SITE_ID), (409, LOOK_ONLY))           # refused as on a floor that only looks, nothing sent
        self.assertNotEqual(floor.press(mine, SHOP), (409, LOOK_ONLY))
        self.assertEqual(floor.world.sent, [])
        floor.put(SHOP, decide=False)                                             # its record changed: the next question has it
        floor.later(served.CACHE_SECONDS + 1)
        self.assertEqual(floor.about(mine, SHOP)[1]["may"], ["look", "decide"])
        self.assertNotEqual(floor.press(mine, SHOP), (409, LOOK_ONLY))

    def test_a_floor_that_only_looks_decides_on_no_project_whatever_its_record_says(self):
        floor = Floor(self, FACTORY_DECIDE=None)
        _, _, mine = floor.sign_in()
        self.assertEqual((floor.about(mine, SHOP)[1]["may"], floor.ask(mine, "/api/v1/me")[1]["read_only"]), (["look"], True))
        self.assertEqual(floor.press(mine, SHOP), (409, LOOK_ONLY))


class CannotTell(unittest.TestCase):
    """The list that cannot be read, or GitHub that will not say which repositories: "cannot answer just now", for
    that request. Nobody is signed out, no session ends, no job is dropped, and nothing of it is kept."""

    def test_the_list_unreadable_at_the_door_lets_nobody_in_and_then_the_door_opens(self):
        floor = Floor(self)
        mend = floor.unreadable()
        status, body, mine = floor.sign_in()
        self.assertEqual((status, mine), (503, None))
        self.assertIn(b"GitHub would not say", body)
        mend()
        self.assertEqual(floor.sign_in()[0], 200)

    def test_the_list_unreadable_mid_session_is_503_at_the_floor_and_the_listing_and_nobody_is_signed_out(self):
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        mend = floor.unreadable()
        for said in (floor.about(mine, SHOP), floor.about(mine, MINE), floor.listing(mine)):      # (MINE: a candidate the floor would read the list for)
            self.assertEqual(said[0], 503, said)
        self.assertEqual(list(floor.about(mine, NOTHING)), NOT_HERE)             # (since 0.101.0: not a candidate, so the list is not read for it)
        floor.later(app.KEPT_SECONDS + 1)                                         # the door asked afresh, and the list still cannot be read
        self.assertEqual(floor.listing(mine)[0], 503)
        mend()
        self.assertEqual((floor.about(mine, SHOP)[0], ids(floor.listing(mine))), (200, [SHOP, SITE_ID]))

    def test_the_list_unreadable_at_a_job_leaves_the_job_where_it_is(self):
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        floor.about(mine, SHOP, "state")
        jobs = floor.new_copy()
        mend = floor.unreadable(jobs)
        self.assertEqual(jobs(named(SHOP)), {"factory": "jobs", "done": 0})
        self.assertIn("the list of projects this floor serves could not be read just now", floor.world.log())
        self.assertEqual((floor.jobs(SHOP), floor.world.read), (["reading"], []))
        mend()
        # ...and when it can be read in the run, and not further on (the door for the job's one project):
        real, calls = jobs.signins.serving.has, [0]

        def has(project):
            calls[0] += 1
            if calls[0] > 2:
                raise served.Unavailable("not just now")
            return real(project)
        jobs.signins.serving.has = has
        self.assertEqual(jobs(named(SHOP)), {"factory": "jobs", "done": 0})
        self.assertEqual((floor.jobs(SHOP), floor.world.read), (["reading"], []))
        jobs.signins.serving.has = real
        self.assertEqual(jobs(named(SHOP)), {"factory": "jobs", "done": 1})
        self.assertEqual(floor.jobs(SHOP), [])

    def test_github_that_will_not_say_at_sign_in_lets_nobody_in_whatever_the_reason(self):
        floor = Floor(self)
        for fail in (500, 403, 404, 422, 401, urllib.error.URLError("down"), TimeoutError(), b"not json", b'{"installations": 7}'):
            floor.gh.fail = fail
            status, body, mine = floor.sign_in()
            self.assertEqual((status, mine), (503, None), fail)
            self.assertIn(b"GitHub would not say", body)
        floor.gh.fail = None
        self.assertEqual(floor.sign_in()[0], 200)

    def test_github_that_will_not_say_when_the_door_asks_again_signs_nobody_out(self):
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        for fail in (500, 401, urllib.error.URLError("down"), b"{}"):
            floor.gh.fail = fail
            floor.later(app.KEPT_SECONDS + 1)
            self.assertEqual(floor.listing(mine)[0], 503, fail)
            self.assertEqual(floor.about(mine, SHOP)[0], 200, fail)             # a project the door has let them in to goes on being asked about as ever
        floor.gh.fail = None
        self.assertEqual(ids(floor.listing(mine)), [SHOP, SITE_ID])

    def test_a_token_github_refuses_is_renewed_and_asked_again_as_for_a_project(self):
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        old = floor.floors(mine).token
        floor.gh.refuse = {old}
        floor.later(app.KEPT_SECONDS + 1)
        renewals = floor.world.gh.renewals
        self.assertEqual(ids(floor.listing(mine)), [SHOP, SITE_ID])
        self.assertEqual(floor.world.gh.renewals, renewals + 1)
        new = floor.floors(mine).token
        self.assertNotEqual(new, old)
        self.assertEqual(floor.gh.user[-1][0], new)
        self.assertEqual(floor.floors(mine).user_hub.token, new)


class SigningOut(unittest.TestCase):
    def test_none_served_is_the_not_open_page_in_its_own_words_and_nothing_is_signed_in(self):
        for link in (None, LINK):
            floor = Floor(self, records=False, FACTORY_NOT_SERVED_LINK=link)
            status, body, mine = floor.sign_in()
            self.assertEqual((status, mine), (403, None))
            self.assertIn(app.NOT_SERVED_HERE.encode(), body)
            self.assertNotIn(b"You need access", body)
            self.assertEqual(f'href="{LINK}">Add a project</a>'.encode() in body, link is not None)
            me = floor.ask(None, "/api/v1/me")[1]
            self.assertEqual((me["listed"], me.get("not_served_link")), (True, link))
            self.doCleanups()

    def test_none_let_in_among_those_served_is_the_same_page(self):
        floor = Floor(self)
        floor.gh.rights.update({SHOP: "gone", SITE: READ})
        status, body, mine = floor.sign_in()
        self.assertEqual((status, mine), (403, None))
        self.assertIn(app.NOT_SERVED_HERE.encode(), body)

    def test_a_session_ends_on_a_definite_none_asked_of_github_afresh(self):
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        floor.remove(SHOP)
        floor.remove(SITE_ID)
        floor.later(served.CACHE_SECONDS + 1)
        was = floor.gh.installations()
        status, said, cookies, _ = lam.read(floor.copy(lam.event("GET", "/api/v1/projects", cookies=(mine,))))
        self.assertEqual((status, said), (401, {"error": app.NOT_SERVED, "sign_in": True, "ended": "not_served"}))
        self.assertEqual(floor.gh.installations(), was + 1)                       # GitHub was asked afresh before anybody was signed out
        self.assertIn("__Host-factory_session=; Path=/; HttpOnly; SameSite=Strict; Secure; Max-Age=0", cookies)
        self.assertEqual(floor.listing(mine)[0], 401)

    def test_nobody_is_signed_out_while_anything_cannot_be_told(self):
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        floor.remove(SHOP)
        floor.remove(SITE_ID)
        floor.later(served.CACHE_SECONDS + 1)
        floor.gh.fail = 500                                                       # GitHub will not say which repositories, as the sign-out is checked
        self.assertEqual(floor.listing(mine)[0], 503)
        floor.gh.fail = None
        mend = floor.unreadable()                                                 # the list cannot be read
        self.assertEqual(floor.listing(mine)[0], 503)
        mend()
        floor.put(SHOP)
        floor.later(served.CACHE_SECONDS + 1)
        self.assertEqual(ids(floor.listing(mine)), [SHOP])

    def test_the_page_says_a_listed_floors_own_words(self):
        page = pathlib.Path(app.PAGE).read_text()
        self.assertIn('body.ended === "not_served"', page)
        self.assertIn('"None of your projects is on this floor."', page)
        self.assertIn(f'<button id="floors-more" type="button" hidden>{app.MORE}</button>', page)
        self.assertEqual(app.MORE, "Show more projects")
        self.assertNotIn("at most 50", page)
        self.assertIn('if (now === "not_allowed" && me && me.listed)', page)


class More(unittest.TestCase):
    def many(self, floor, count=60, right=WRITE):
        names = [f"many/r{n:02d}" for n in range(count)]
        for n, name in enumerate(names):
            floor.gh.add(name, 1000 + n, right=right)
            floor.put(name)
        floor.gh.reachable = names
        return names

    def test_fifty_to_a_page_the_next_page_has_the_rest_and_a_deep_link_beyond_is_asked_about_on_its_own(self):
        floor = Floor(self, records=False)
        names = self.many(floor)
        status, _, mine = floor.sign_in()
        said = floor.listing(mine)
        self.assertEqual((status, said[0], ids(said), said[1]["more"]), (200, 200, names[:50], True))
        was = len(floor.gh.asked), len(floor.gh.user)
        self.assertEqual(floor.about(mine, names[55])[0], 200)                   # (since 0.101.0: a candidate, asked about on its own)
        self.assertEqual((len(floor.gh.asked), len(floor.gh.user)), (was[0] + 1, was[1]))
        self.assertEqual(floor.about(mine, names[49])[0], 200)
        rest = floor.ask(mine, "/api/v1/projects?after=" + said[1]["next"])
        self.assertEqual((rest[0], ids(rest), rest[1]["more"], "next" in rest[1]), (200, names[50:], False, False))

    def test_none_let_in_among_sixty_is_a_definite_none_and_the_door_says_so(self):
        floor = Floor(self, records=False)
        names = self.many(floor, right="gone")
        status, body, mine = floor.sign_in()
        self.assertEqual((status, mine), (403, None))                             # (since 0.101.0: every one asked about, each a no)
        self.assertIn(app.NOT_SERVED_HERE.encode(), body)
        for name in names[:50]:
            floor.gh.rights[name] = WRITE
        status, _, mine = floor.sign_in()
        self.assertEqual(status, 200)
        for name in names[:50]:
            floor.gh.rights[name] = "gone"
        floor.later(app.KEPT_SECONDS + 1)
        self.assertEqual(floor.listing(mine)[0], 401)                             # every one a no, GitHub asked afresh: signed out
        self.assertEqual(floor.listing(mine)[0], 401)


class Jobs(unittest.TestCase):
    def setUp(self):
        self.floor = Floor(self)
        _, _, self.mine = self.floor.sign_in()
        self.assertEqual(self.floor.about(self.mine, SHOP, "state")[0], 503)

    def test_a_fresh_copy_doing_a_named_job_asks_github_about_that_project_alone(self):
        floor = self.floor
        jobs = floor.new_copy()
        user, asked = len(floor.gh.user), len(floor.gh.asked)
        self.assertEqual(jobs(named(SHOP)), {"factory": "jobs", "done": 1})
        self.assertEqual(floor.gh.user[user:], [])                                # not which repositories the person can reach
        self.assertEqual({project for _, project in floor.gh.asked[asked:]}, {SHOP})
        self.assertEqual(sorted(jobs.signins.rooms.made()), [kept_as(SHOP)])
        self.assertEqual(jobs.signins.local, {})                                  # the session is not taken as met on that copy: its next request asks the whole door

    def test_a_job_left_on_a_copy_that_met_the_person_afterwards_is_theirs_and_is_done(self):
        floor = self.floor
        fresh = floor.new_copy()                                                  # it meets them at this request: the door is asked there, floors made after
        self.assertEqual(floor.about(self.mine, SITE_ID, "state", copy=fresh)[0], 503)
        room = json.loads(floor.world.table.items[f"{lam.HOST}|room/{kept_as(SITE_ID)}"]["value"]["S"])
        self.assertEqual(room["jobs"]["reading"]["by"], shared.name_of(self.mine.split("=", 1)[1]))
        self.assertEqual(floor.new_copy()(named(SITE_ID)), {"factory": "jobs", "done": 1})
        self.assertEqual(floor.jobs(SITE_ID), [])

    def test_the_event_that_names_no_project_is_refused_out_loud_and_the_job_stays(self):
        floor = self.floor
        self.assertEqual(floor.new_copy()(on_lambda.JOBS), {"factory": "jobs", "refused": "no project named"})
        self.assertIn("A jobs event that names no project was refused: this floor's projects are records in its store", floor.world.log())
        self.assertEqual((floor.jobs(SHOP), floor.world.read), (["reading"], []))

    def test_a_job_whose_person_is_not_let_in_to_that_project_is_dropped_and_nothing_else_ends(self):
        floor = self.floor
        floor.gh.rights[SHOP] = "gone"
        self.assertEqual(floor.new_copy()(named(SHOP)), {"factory": "jobs", "done": 0})
        self.assertEqual((floor.jobs(SHOP), floor.world.read), ([], []))
        floor.gh.rights[SHOP] = WRITE
        self.assertEqual(floor.about(self.mine, SITE_ID)[0], 200)

    def test_a_job_for_a_project_no_longer_served_is_dropped_unread(self):
        floor = self.floor
        floor.remove(SHOP)
        self.assertEqual(floor.new_copy()(named(SHOP)), {"factory": "jobs", "done": 0})
        self.assertEqual(floor.world.read, [])


class Memory(unittest.TestCase):
    def test_a_copy_keeps_so_many_rooms_and_one_let_go_loses_no_job(self):
        with mock.patch.object(app, "ROOMS_KEPT", 2):
            floor = Floor(self)
        _, _, mine = floor.sign_in()
        rooms = floor.copy.signins.rooms
        self.assertLessEqual(len(rooms), 2)
        self.assertEqual(floor.about(mine, SHOP, "state")[0], 503)               # a job left for the shop
        self.assertEqual(floor.jobs(SHOP), ["reading"])
        floor.about(mine, SITE_ID, "describe")
        floor.copy(named(TILL))                                                   # (its Room made by a run of the jobs on the same copy)
        self.assertNotIn(kept_as(SHOP), rooms.made())                                      # the shop's Room let go
        self.assertLessEqual(len(rooms), 2)
        self.assertEqual(floor.copy(named(SHOP)), {"factory": "jobs", "done": 1})      # made again, and its job found and done
        self.assertEqual((floor.jobs(SHOP), len(floor.world.read)), ([], 1))
        self.assertEqual(floor.about(mine, SHOP, "state")[0], 200)

    def test_the_bound_lets_go_the_least_recently_used_and_hands_out_one_per_project(self):
        listed = served.Listed(store.Memory())
        for name in (SHOP, SITE_ID, TILL):
            listed.store.put(served.key(name), served.record(name, 1, "always", False))
        made = []
        rooms = app.OnDemand(lambda name: made.append(name) or object(), listed, most=2)
        shop = rooms.get("EXAMPLE/SHOP")
        self.assertIs(rooms.get(SHOP), shop)
        rooms.get(SITE)
        rooms.get(SHOP)                                                           # used last: the site is the least recently used
        rooms.get(TILL)
        self.assertEqual((made, sorted(rooms.made())), ([SHOP, SITE_ID, TILL], [SHOP, TILL]))
        self.assertIsNone(rooms.get(MINE))                                        # not served: nothing made
        self.assertEqual(len(made), 3)


class Concurrency(unittest.TestCase):
    def test_two_first_requests_from_one_person_ask_github_which_repositories_once(self):
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        fresh = floor.new_copy()
        was = floor.gh.installations()
        said = together(lambda: floor.listing(mine, fresh), lambda: floor.listing(mine, fresh))
        self.assertEqual([one[0] for one in said], [200, 200])
        self.assertEqual(floor.gh.installations(), was + 1)

    def test_two_listings_at_once_when_the_door_is_asked_again_ask_once_and_the_second_waits(self):
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        floors = floor.floors(mine)
        floor.later(app.KEPT_SECONDS + 1)
        slow = threading.Event()
        floor.gh.gate = lambda token, path: slow.wait(0.3) if path == "/user/installations" else None
        was = floor.gh.installations()
        said = together(floors.shown, floors.shown)
        self.assertEqual([([one["id"] for one in listing], more) for listing, more in said], [([SHOP, SITE_ID], False)] * 2)
        self.assertEqual(floor.gh.installations(), was + 1)

    def test_a_renewal_during_the_door_asking_takes_no_lock_it_waits_on_and_the_next_ask_has_the_new_token(self):
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        floors = floor.floors(mine)
        floor.later(app.KEPT_SECONDS + 1)
        done = []

        def renew_now(token, path):
            if not done:
                done.append(token)
                worker = threading.Thread(target=floors.renew, args=("ghu_MADEUPRENEWED",))
                worker.start()
                worker.join(5)
                done.append(worker.is_alive())
        floor.gh.gate = renew_now
        runner = threading.Thread(target=floors.shown)
        runner.start()
        runner.join(10)
        self.assertFalse(runner.is_alive())
        self.assertEqual(done[1:], [False])                                       # the renewal finished while the door was asking
        floor.gh.gate = None
        self.assertEqual(floors.user_hub.token, "ghu_MADEUPRENEWED")
        floor.later(app.KEPT_SECONDS + 1)
        floors.shown()
        self.assertEqual(floor.gh.user[-1][0], "ghu_MADEUPRENEWED")


class AskedOnceInAWhile(unittest.TestCase):
    """Which repositories a person can reach is asked of GitHub at most once in KEPT_SECONDS for them (and once more
    in that time before they may be signed out), one ask at a time, and one ask waits reach.MOST_SECONDS at most."""

    def test_nothing_a_person_asks_within_kept_seconds_asks_it_again(self):
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        was = floor.gh.installations()
        for _ in range(3):
            floor.listing(mine)
            for project in (SHOP, SITE_ID, "EXAMPLE/SHOP", MINE, NOTHING):
                for what in ("describe", "state", "history", "access", "cost"):
                    floor.about(mine, project, what)
            floor.ask(mine, "/api/v1/me")
            floor.later(60)
        self.assertLess(3 * 60, app.KEPT_SECONDS)
        self.assertEqual(floor.gh.installations(), was)
        floor.later(app.KEPT_SECONDS)
        floor.listing(mine)
        floor.listing(mine)
        self.assertEqual(floor.gh.installations(), was + 1)

    def test_asked_afresh_before_a_sign_out_at_most_once_in_kept_seconds(self):
        floor = Floor(self)
        floor.gh.add(MINE, 104, right="down")                                    # served, reachable, and GitHub will not say about it
        floor.put(MINE)
        _, _, mine = floor.sign_in()
        floor.gh.rights.update({SHOP: "gone", SITE: "gone"})
        floor.later(app.KEPT_SECONDS + 1)                                         # what GitHub said of each is old
        self.assertEqual(list(floor.about(mine, SITE_ID)), NOT_HERE)
        was = floor.gh.installations()
        for _ in range(4):                                                        # each would ask afresh: every project they were let in to says no
            self.assertEqual(list(floor.about(mine, SHOP)), NOT_HERE)
            floor.later(5)
        self.assertEqual(floor.gh.installations(), was + 1)                       # asked afresh once; it was not a definite none (the mine could not be told)
        self.assertEqual(floor.listing(mine)[0], 503)                             # nobody signed out on it
        self.assertEqual(floor.gh.installations(), was + 1)

    def test_requests_that_wait_for_an_ask_that_cannot_tell_do_not_each_ask_again(self):
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        floors = floor.floors(mine)
        floor.later(app.KEPT_SECONDS + 1)
        floor.gh.fail = 404                                                       # (not sent again by kept.KeptHub: one question an ask)
        floor.gh.gate = lambda token, path: time.sleep(0.3) if path == "/user/installations" else None
        was = floor.gh.installations()

        def shown():
            try:
                return floors.shown()
            except app.CannotAnswer as e:
                return str(e)
        said = together(shown, shown, shown)
        self.assertEqual([type(one) for one in said], [str] * 3)
        self.assertEqual(floor.gh.installations(), was + 1)
        floor.gh.fail, floor.gh.gate = None, None
        self.assertEqual([one["id"] for one in floors.shown()[0]], [SHOP, SITE_ID])      # the next request asks, and nothing was kept of the failure

    def test_one_ask_has_a_budget_and_past_it_cannot_tell_never_a_part_of_the_list(self):
        self.assertEqual(reach.MOST_SECONDS, 15)
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        floors = floor.floors(mine)
        held = floors.reached
        floor.later(app.KEPT_SECONDS + 1)
        floor.gh.timeouts, floor.gh.slow = [], 0.3
        with mock.patch.object(reach, "MOST_SECONDS", 0.5):
            began = time.monotonic()
            status, said = floor.listing(mine)
            took = time.monotonic() - began
        self.assertEqual(status, 503)
        self.assertIn("GitHub took too long to say which projects are open to you", said["error"])
        self.assertLess(took, 2.0)
        self.assertTrue(floor.gh.timeouts and all(0 < one <= 0.5 for one in floor.gh.timeouts), floor.gh.timeouts)      # each question given what was left of it
        self.assertIs(floors.reached, held)                                       # nothing of it kept: the last whole answer stands until it is old
        self.assertIsNone(floors.user_hub.deadline)
        floor.gh.slow = 0.0
        self.assertEqual(ids(floor.listing(mine)), [SHOP, SITE_ID])               # nobody signed out
        # The worst case a request can wait without it: up to 100 questions, each sent three times with a minute's timeout.
        self.assertEqual((reach.MOST_REQUESTS, review_gate.ATTEMPTS), (100, 3))


class FiftyToAPage(unittest.TestCase):
    def test_the_first_page_is_githubs_first_fifty_served_and_the_same_at_every_refresh(self):
        floor = Floor(self, records=False)
        names = [f"many/r{n:02d}" for n in range(70)]
        for n, name in enumerate(names):
            floor.gh.add(name, 1000 + n)
        for name in reversed(names[5:]):                                          # the records put in another order, and the first five not served
            floor.put(name)
        floor.gh.reachable = names
        _, _, mine = floor.sign_in()
        first = floor.listing(mine)
        self.assertEqual((ids(first), first[1]["more"]), (names[5:55], True))
        for _ in range(3):
            floor.later(app.KEPT_SECONDS + 1)
            again = floor.listing(mine)
            self.assertEqual((ids(again), again[1]["more"], again[1]["next"]), (names[5:55], True, first[1]["next"]))
        self.assertEqual(floor.about(mine, names[60])[0], 200)                   # (since 0.101.0: a deep link beyond the first page opens)
        rest = floor.ask(mine, "/api/v1/projects?after=" + first[1]["next"])
        self.assertEqual((ids(rest), rest[1]["more"]), (names[55:], False))
        page = pathlib.Path(app.PAGE).read_text()
        self.assertIn('const pageAfter = next => api("projects?after=" + encodeURIComponent(next));', page)


class EachProjectsOwnDeciding(unittest.TestCase):
    def test_the_page_offers_deciding_by_the_projects_own_answer_never_by_me(self):
        page = pathlib.Path(app.PAGE).read_text()
        self.assertIn('const mayDecide = () => !!(access && access.may && access.may.includes("decide"));', page)
        self.assertIn('access = await api("projects/" + project + "/access");', page)              # the project's own answer
        self.assertNotIn("read_only", page)                                                         # /me's floor-wide hint is never read by the page
        self.assertIn('function goToFloor(name) { remember(name); history.replaceState(null, "", "#" + name); location.reload(); }', page)      # another floor: asked afresh
        self.assertEqual(page.count("mayDecide()") >= 3, True)
        floor = Floor(self)                                                       # where the two differ: /me says the floor decides, the site's record says no
        _, _, mine = floor.sign_in()
        self.assertFalse(floor.ask(mine, "/api/v1/me")[1]["read_only"])
        self.assertEqual((floor.about(mine, SITE_ID)[1]["may"], floor.about(mine, SHOP)[1]["may"]), (["look", "decide"], ["look", "decide"]))


class TheBoundWithAJobUnderWay(unittest.TestCase):
    def test_a_room_let_go_while_its_job_runs_has_the_job_done_once_and_one_state(self):
        with mock.patch.object(app, "ROOMS_KEPT", 2):
            floor = Floor(self)
        _, _, mine = floor.sign_in()
        self.assertEqual(floor.about(mine, SHOP, "state")[0], 503)               # a reading left to be done
        rooms, first = floor.copy.signins.rooms, floor.copy.signins.rooms.get(SHOP)
        going, go = threading.Event(), threading.Event()
        floor.world.read_how = lambda gh: (going.set(), go.wait(10))
        out = [None]
        worker = threading.Thread(target=lambda: out.__setitem__(0, floor.copy(named(SHOP))))
        worker.start()
        self.assertTrue(going.wait(10))
        floor.copy(named(SITE_ID))
        floor.copy(named(TILL))                                                   # two other projects' Rooms wanted: the shop's is let go while its job runs
        self.assertNotIn(kept_as(SHOP), rooms.made())
        self.assertEqual(floor.copy(named(SHOP)), {"factory": "jobs", "done": 0})      # a Room made again for it finds its job taken: not done twice
        second = rooms.get(SHOP)
        self.assertIsNot(second, first)
        go.set()
        worker.join(10)
        self.assertEqual((out[0], floor.jobs(SHOP), len(floor.world.read)), ({"factory": "jobs", "done": 1}, [], 1))
        self.assertEqual(floor.copy(named(SHOP)), {"factory": "jobs", "done": 0})
        self.assertEqual(second.look(), first.look())                             # one state, in the store, whichever Room is asked
        status, mine_said = floor.about(mine, SHOP, "state")                      # the person's floor, still on the first Room
        _, _, other = floor.sign_in()
        status_other, other_said = floor.about(other, SHOP, "state")              # another person's, made on the second
        self.assertIsNot(floor.floors(other).floors[SHOP].room, floor.floors(mine).floors[SHOP].room)      # two Room objects for the shop on this copy
        self.assertEqual((status, status_other, mine_said["as_of"]), (200, 200, other_said["as_of"]))
        self.assertEqual(len(floor.world.read), 1)


class AnotherSpelling(unittest.TestCase):
    """A record put again for the SAME repository with its name in other capitals: the record's spelling at the time
    of the request is the project's name from then on, and the person keeps the project without signing in again."""

    def check(self, before, after):
        floor = Floor(self, records=False)
        floor.put(before)
        floor.put(SITE_ID, decide=False)
        _, _, mine = floor.sign_in()
        self.assertEqual(ids(floor.listing(mine)), [before, SITE_ID])
        self.assertEqual(floor.about(mine, before, "state")[0], 503)              # a reading left under the first spelling
        room = floor.copy.signins.rooms.get(SHOP)
        floor.put(after)                                                          # the same repository, its record put again in other capitals
        floor.later(served.CACHE_SECONDS + 1)
        for spelling in (after, before, SHOP):
            status, said = floor.about(mine, spelling)
            self.assertEqual((status, said.get("project")), (200, after), spelling)
        self.assertEqual(ids(floor.listing(mine)), [after, SITE_ID])
        self.assertEqual(sorted(floor.floors(mine).floors), sorted([after, SITE_ID]))
        self.assertIn(after, floor.floors(mine).known)
        self.assertNotIn(before, floor.floors(mine).known)
        self.assertIs(floor.copy.signins.rooms.get(after), room)                  # one Room, its name the record's now
        self.assertEqual((room.project, room.kept_as), (after, kept_as(SHOP)))
        self.assertEqual(floor.copy(named(before)), {"factory": "jobs", "done": 1})      # the job left under the first spelling is done under the new
        self.assertEqual((floor.jobs(SHOP), len(floor.world.read)), ([], 1))
        status, said = floor.about(mine, after, "state")
        self.assertEqual(status, 200)
        floor.about(mine, after, "state?fresh=1")                                 # another left now names the room by its new name
        self.assertEqual(floor.world.api.invoked[-1][1], named(after))

    def test_small_letters_to_capitals(self):
        self.check(SHOP, "Example/SHOP")

    def test_capitals_to_small_letters(self):
        self.check("Example/SHOP", SHOP)


class OnlyTheRoomItWasLeftIn(unittest.TestCase):
    def test_a_job_is_never_run_on_a_floor_for_another_repository_than_its_room(self):
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        self.assertEqual(floor.about(mine, SHOP, "state")[0], 503)               # a reading left for the shop's repository, 101
        jobs = floor.new_copy()
        real = jobs.signins.rooms.get

        def and_then_renamed(project, default=None):
            # Between the run finding the Room (the record said 101) and asking whether the person may see the
            # project, the name is put again for another repository (999), which the person may see: the floor
            # they are let in to is the new repository's. Only the check that the floor's Room is the job's stops it.
            found = real(project, default)
            if getattr(found, "kept_as", None) == kept_as(SHOP) and floor.gh.repos[SHOP]["id"] == 101:
                floor.gh.repos[SHOP]["id"] = 999
                floor.put(SHOP, number=999)
                jobs.signins.serving.held = {}
            return found
        jobs.signins.rooms.get = and_then_renamed
        self.assertEqual(jobs(named(SHOP)), {"factory": "jobs", "done": 0})
        self.assertEqual((floor.jobs(SHOP, 101), floor.jobs(SHOP, 999), floor.world.read), (["reading"], [], []))      # left where it was, for its own repository
        self.assertNotIn(f"{lam.HOST}|room/{kept_as(SHOP, 999)}", {k for k, v in floor.world.table.items.items() if "reading" in json.dumps(v)})


class ARecordThatCannotBeRead(unittest.TestCase):
    """An item under a project's record name that is not a value at all (tests/test_served.py, `malformed`): the store
    answered, so that project is not served, as if it had no record; everything else goes on. A store that cannot be
    asked is still "cannot answer just now"."""
    LINE = "The record project/example/shop cannot be used"

    def test_each_kind_shuts_that_project_alone(self):
        import test_served
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        other = floor.new_copy()
        self.assertEqual(ids(floor.listing(mine)), [SHOP, SITE_ID])
        for what, item in test_served.malformed(f"{lam.HOST}|project/example/shop"):
            floor.world.table.items[f"{lam.HOST}|project/example/shop"] = item
            floor.later(served.SAY_SECONDS + 1)                                   # (past the list's memory, and past the last time it was said)
            began = time.monotonic()
            for copy in (floor.copy, other):
                self.assertEqual(list(floor.about(mine, SHOP, copy=copy)), NOT_HERE, what)
                self.assertEqual(floor.about(mine, SITE_ID, copy=copy)[0], 200, what)
                self.assertEqual(ids(floor.listing(mine, copy=copy)), [SITE_ID], what)
            self.assertLess(time.monotonic() - began, 5, what)
            status, _, again = floor.sign_in()                                  # somebody who can reach it signs in, and is let in to the rest
            self.assertEqual((status, ids(floor.listing(again))), (200, [SITE_ID]), what)
            self.assertEqual(floor.listing(mine)[0], 200, what)                    # and nobody was signed out
            floor.put(SHOP)                                                       # put again: served again, as a record put back is
            floor.later(app.KEPT_SECONDS + 1)
            self.assertEqual(ids(floor.listing(mine)), [SHOP, SITE_ID], what)
        self.assertNotIn(test_served.MARK, floor.world.log())
        said = floor.world.log().count(self.LINE)
        self.assertEqual(said, 2 * (len(test_served.malformed()) - 1))          # once on each copy each time (the huge one is a value, with a field this version does not know)

    def test_a_flood_of_requests_says_it_once_on_each_copy(self):
        import test_served
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        floor.world.table.items[f"{lam.HOST}|project/example/shop"] = test_served.malformed(f"{lam.HOST}|project/example/shop")[0][1]
        for _ in range(40):
            floor.later(served.CACHE_SECONDS + 1)
            self.assertEqual(list(floor.about(mine, SHOP)), NOT_HERE)
        self.assertEqual(floor.world.log().count(self.LINE), 1)

    def test_a_store_that_cannot_be_asked_is_still_cannot_answer_and_signs_nobody_out(self):
        import test_served
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        floor.world.table.items[f"{lam.HOST}|project/example/shop"] = test_served.malformed(f"{lam.HOST}|project/example/shop")[0][1]
        floor.later(served.CACHE_SECONDS + 1)
        self.assertEqual(ids(floor.listing(mine)), [SITE_ID])
        mend = floor.unreadable()                                                 # now the list cannot be asked at all
        for said in (floor.about(mine, SHOP), floor.about(mine, SITE_ID), floor.listing(mine)):
            self.assertEqual(said[0], 503, said)
        floor.later(app.KEPT_SECONDS + 1)
        self.assertEqual(floor.listing(mine)[0], 503)
        mend()
        self.assertEqual(ids(floor.listing(mine)), [SITE_ID])

    def test_the_only_project_a_person_had_is_as_good_as_removed(self):
        import test_served
        floor = Floor(self)
        _, _, mine = floor.sign_in()
        floor.remove(SITE_ID)
        floor.world.table.items[f"{lam.HOST}|project/example/shop"] = test_served.malformed(f"{lam.HOST}|project/example/shop")[4][1]
        floor.later(served.CACHE_SECONDS + 1)
        self.assertEqual(floor.listing(mine)[0], 401)                            # a definite answer: the store answered for each


if __name__ == "__main__":
    unittest.main()
