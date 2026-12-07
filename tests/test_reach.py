"""The projects GitHub says a person can reach through the app's installations: paged, capped, strict, never a guess."""
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.parse

from factory import app, kept, reach, served, store

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOKEN = "made-up-user-token-0123456789"
LIMITS = {"x-ratelimit-limit": "5000", "x-ratelimit-reset": str(int(time.time()) + 1800)}


class Answer:
    def __init__(self, body, headers):
        self.body, self.headers = body, headers

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def repo(number, name, private=False, **more):
    return {"id": number, "full_name": name, "private": private, "permissions": {"pull": True}, **more}


class MadeUpGitHub:
    """GitHub's two /user questions, from `installations` ({number: [repository, ...]}): pages of `per_page`, a tag on
    each answer, "not modified" when the tag sent back matches. `fail`: {path prefix: status or exception}."""

    def __init__(self, installations, remaining=4000):
        self.installations, self.remaining, self.seen, self.fail = installations, remaining, [], {}
        self.extra = {}                                  # {installation number: its object's other fields}

    def answer(self, path, query):
        size, number = int(query["per_page"][0]), int(query["page"][0])
        cut = slice((number - 1) * size, number * size)
        if path == "/user/installations":
            every = [{"id": n, "account": {"login": "o"}, **self.extra.get(n, {})} for n in self.installations]
            return {"total_count": 99999, "installations": every[cut]}
        parts = path.split("/")
        if parts[:3] == ["", "user", "installations"] and parts[4:] == ["repositories"]:
            return {"total_count": 0, "repository_selection": "all", "repositories": self.installations[int(parts[3])][cut]}
        raise AssertionError(path)

    def __call__(self, req, timeout=None):
        assert req.get_header("Authorization") == "Bearer " + TOKEN
        url = urllib.parse.urlsplit(req.full_url)
        assert url.scheme == "https" and url.netloc == "api.github.com", req.full_url
        self.seen.append((url.path + "?" + url.query, req.get_header("If-none-match")))
        for prefix, what in self.fail.items():
            if url.path.startswith(prefix):
                if isinstance(what, int):
                    raise urllib.error.HTTPError(req.full_url, what, "no", {**LIMITS, "x-ratelimit-remaining": str(self.remaining)}, io.BytesIO(b"{}"))
                if isinstance(what, bytes):
                    return Answer(what, {**LIMITS, "x-ratelimit-remaining": str(self.remaining)})
                raise what
        body = json.dumps(self.answer(url.path, urllib.parse.parse_qs(url.query))).encode()
        tag = '"%x"' % (hash(body) & 0xFFFFFFFF)
        headers = {**LIMITS, "ETag": tag}
        if req.get_header("If-none-match") == tag:
            raise urllib.error.HTTPError(req.full_url, 304, "Not Modified", {**headers, "x-ratelimit-remaining": str(self.remaining)}, io.BytesIO(b""))
        self.remaining -= 1
        return Answer(body, {**headers, "x-ratelimit-remaining": str(self.remaining)})


def hub(side):
    return reach.UserHub(TOKEN, opener=side, sleep=lambda s: None)


def many(first, count, owner="o"):
    return [repo(first + i, f"{owner}/r{first + i}") for i in range(count)]


class Asking(unittest.TestCase):
    def test_one_installation_with_three_repositories_is_two_requests(self):
        side = MadeUpGitHub({7: [repo(1, "o/a"), repo(2, "o/b", private=True, visibility="private"), repo(3, "o/c", visibility="internal")]})
        found = reach.reachable(hub(side))
        self.assertEqual(found, reach.Reach((reach.Candidate("o/a", 1, True), reach.Candidate("o/b", 2, False), reach.Candidate("o/c", 3, False)), False))
        self.assertEqual([p for p, _ in side.seen], ["/user/installations?per_page=100&page=1", "/user/installations/7/repositories?per_page=100&page=1"])

    def test_three_installations_holding_250_repositories_is_five_requests_and_pages_follow_on(self):
        side = MadeUpGitHub({1: many(1, 120), 2: many(1000, 80), 3: many(2000, 50)})
        found = reach.reachable(hub(side))
        self.assertEqual((len(found.candidates), found.more), (250, False))
        self.assertEqual([c.repo for c in found.candidates], list(range(1, 121)) + list(range(1000, 1080)) + list(range(2000, 2050)))
        self.assertEqual(len(side.seen), 5)
        self.assertIn(("/user/installations/1/repositories?per_page=100&page=2", None), side.seen)

    def test_a_full_last_page_asks_once_more_and_finds_it_empty(self):
        side = MadeUpGitHub({1: many(1, 100)})
        found = reach.reachable(hub(side))
        self.assertEqual((len(found.candidates), found.more, len(side.seen)), (100, False, 3))

    def test_no_installations_is_an_answer_of_none(self):
        side = MadeUpGitHub({})
        self.assertEqual(reach.reachable(hub(side)), reach.Reach((), False))
        self.assertEqual(len(side.seen), 1)

    def test_a_second_asking_with_nothing_changed_is_only_not_modified_and_free(self):
        side = MadeUpGitHub({1: many(1, 120), 2: many(1000, 3)})
        gh = hub(side)
        first = reach.reachable(gh)
        paid, side.seen = side.remaining, []
        gh.start_counting()
        self.assertEqual(reach.reachable(gh), first)
        self.assertEqual(side.remaining, paid)                                # nothing counted against the allowance
        self.assertEqual(gh.counts, {"asked": 4, "free": 4, "paid": 0})
        self.assertTrue(all(tag for _, tag in side.seen))                     # every question carried the tag kept

    def test_the_same_repository_twice_is_one_candidate_and_the_first_order_holds(self):
        side = MadeUpGitHub({1: [repo(5, "o/x"), repo(6, "o/y")], 2: [repo(6, "o/y"), repo(9, "O/X"), repo(10, "o/z")], 1_000: [repo(5, "o/x")]})
        found = reach.reachable(hub(side))
        self.assertEqual([c.name for c in found.candidates], ["o/x", "o/y", "o/z"])

    def test_an_installation_listed_twice_is_asked_about_once_and_a_suspended_one_not_at_all(self):
        side = MadeUpGitHub({1: [repo(5, "o/x")], 2: [repo(6, "o/y")]})
        side.extra[2] = {"suspended_at": "2026-12-01T00:00:00Z"}
        original = side.answer

        def twice(path, query):
            said = original(path, query)
            if path == "/user/installations":
                said["installations"] = said["installations"] + said["installations"][:1] + [{"id": True}, {"id": "3"}, {"id": 0}, None]
            return said
        side.answer = twice
        found = reach.reachable(hub(side))
        self.assertEqual([c.name for c in found.candidates], ["o/x"])
        self.assertEqual(len(side.seen), 2)

    def test_anything_malformed_is_never_a_candidate(self):
        bad = [
            None, "o/a", [], {},
            {"id": 1, "private": False},                                      # no name
            {"full_name": "o/b", "private": False},                           # no number
            {"id": 2, "full_name": "o/c"},                                    # no private
            repo(3, "o/../d"), repo(4, "o"), repo(5, "o/e/f"), repo(6, " o/g"), repo(7, 7),
            repo(True, "o/h"), repo(1.0, "o/i"), repo(0, "o/j"), repo(-4, "o/k"), repo("8", "o/l"), repo(2 ** 63, "o/m"),
            repo(9, "o/n", private=0), repo(10, "o/p", private="false"), repo(11, "o/q", private=None),
            repo(12, "o/r", visibility=None), repo(13, "o/s", visibility=1),
        ]
        side = MadeUpGitHub({1: bad + [repo(99, "o/good")]})
        self.assertEqual(reach.reachable(hub(side)).candidates, (reach.Candidate("o/good", 99, True),))

    def test_public_is_served_public_itself(self):
        side = MadeUpGitHub({1: [repo(1, "o/a", visibility="public"), repo(2, "o/b", private=True), repo(3, "o/c", visibility="internal"),
                                 repo(4, "o/d", private=True, visibility="public")]})
        self.assertEqual([c.public for c in reach.reachable(hub(side)).candidates], [True, False, False, False])

    def test_total_count_is_never_believed(self):
        side = MadeUpGitHub({1: many(1, 3)})
        found = reach.reachable(hub(side))                                    # it says 99999 installations and 0 repositories
        self.assertEqual((len(found.candidates), found.more), (3, False))


class Caps(unittest.TestCase):
    def test_the_caps_are_these(self):
        self.assertEqual((reach.PER_PAGE, reach.INSTALLATION_PAGES, reach.REPOSITORY_PAGES, reach.MOST, reach.MOST_REQUESTS, reach.MOST_SERVED),
                         (100, 5, 30, 3000, 100, 50))
        self.assertEqual(reach.MOST_SERVED, app.MAX_PROJECTS)

    def test_installations_stop_after_five_full_pages_and_say_there_may_be_more(self):
        side = MadeUpGitHub({n: [] for n in range(1, 601)})
        old = reach.MOST_REQUESTS
        reach.MOST_REQUESTS = 10_000
        try:
            found = reach.reachable(hub(side))
        finally:
            reach.MOST_REQUESTS = old
        self.assertTrue(found.more)
        installation_pages = [p for p, _ in side.seen if p.startswith("/user/installations?")]
        self.assertEqual(len(installation_pages), 5)
        self.assertEqual(len(side.seen), 5 + 500)

    def test_one_installation_stops_after_thirty_pages_and_says_so(self):
        side = MadeUpGitHub({1: many(1, 3100), 2: [repo(50_000, "o/other")]})
        old = reach.MOST
        reach.MOST = 10_000
        try:
            found = reach.reachable(hub(side))
        finally:
            reach.MOST = old
        self.assertEqual((len(found.candidates), found.more), (3001, True))
        self.assertEqual(found.candidates[-1].name, "o/other")                 # the next installation is still asked
        self.assertEqual(len(side.seen), 1 + 30 + 1)

    def test_at_most_3000_candidates_and_more_said(self):
        side = MadeUpGitHub({1: many(1, 2950), 2: many(10_000, 100)})
        found = reach.reachable(hub(side))
        self.assertEqual((len(found.candidates), found.more), (3000, True))
        self.assertEqual(found.candidates[-1].repo, 10_049)

    def test_exactly_3000_is_not_more(self):
        side = MadeUpGitHub({1: many(1, 2950), 2: many(10_000, 50)})
        found = reach.reachable(hub(side))
        self.assertEqual((len(found.candidates), found.more), (3000, False))

    def test_at_most_100_requests_whatever_the_shape_and_more_said(self):
        side = MadeUpGitHub({n: [repo(n, f"o/r{n}")] for n in range(1, 251)})
        found = reach.reachable(hub(side))
        self.assertEqual(len(side.seen), 100)
        self.assertEqual((len(found.candidates), found.more), (100 - 3, True))   # 3 pages of installations, then 97 installations


class Failing(unittest.TestCase):
    def assert_unknown(self, fail, code=None, cause=None, words=None):
        side = MadeUpGitHub({1: many(1, 150), 2: many(1000, 3)})
        side.fail = fail
        with self.assertRaises(reach.Unknown) as said:
            reach.reachable(hub(side))
        self.assertEqual(said.exception.code, code)
        if cause is not None:
            self.assertIsInstance(said.exception.__cause__, cause)
        if words:
            self.assertIn(words, str(said.exception))
        self.assertNotIn(TOKEN, str(said.exception) + repr(said.exception) + repr(said.exception.__cause__) + str(said.exception.__cause__))
        return said.exception

    def test_every_status_from_github_is_unknown_with_its_code_never_a_list(self):
        for where in ("/user/installations", "/user/installations/1/", "/user/installations/2/"):
            for code in (401, 403, 404, 422, 500):
                with self.subTest(where=where, code=code):
                    e = self.assert_unknown({where: code}, code=code, cause=urllib.error.HTTPError)
                    self.assertEqual(e.__cause__.code, code)              # as the door reads a project's (Floors._let_in)

    def test_a_refused_token_says_so(self):
        self.assert_unknown({"/user/installations": 401}, code=401, words="did not accept the sign-in")

    def test_a_later_page_failing_leaks_nothing_of_the_earlier_ones(self):
        side = MadeUpGitHub({1: many(1, 150)})
        original = side.__call__

        def second_page_fails(req, timeout=None):
            if "page=2" in req.full_url and "/repositories" in req.full_url:
                raise urllib.error.HTTPError(req.full_url, 502, "bad", {}, io.BytesIO(b""))
            return original(req, timeout)
        with self.assertRaises(reach.Unknown):
            reach.reachable(reach.UserHub(TOKEN, opener=second_page_fails, sleep=lambda s: None))

    def test_github_not_reached_is_unknown(self):
        for fault in (urllib.error.URLError("down"), TimeoutError("slow"), ConnectionResetError("gone")):
            with self.subTest(fault=fault):
                self.assert_unknown({"/user/installations/2/": fault}, cause=type(fault), words="could not be reached")

    def test_an_answer_that_cannot_be_read_is_unknown(self):
        for body in (b"not json", b"\xff\xfe", b"[]", b'{"installations": {}}', b'{"total_count": 1}', b"null"):
            with self.subTest(body=body):
                self.assert_unknown({"/user/installations": body}, words="could not be read")
        self.assert_unknown({"/user/installations/1/": b'{"repositories": null}'}, words="could not be read")

    def test_a_low_allowance_is_unknown_and_asks_nothing_new(self):
        side = MadeUpGitHub({1: many(1, 3)}, remaining=501)
        gh = hub(side)
        with self.assertRaises(reach.Unknown) as said:
            # the first answer leaves 500 of 5,000: the floor. The installations page is then kept, but the
            # repositories of installation 1 are not, so asking for them would be paid for, and is not done.
            reach.reachable(gh)
        self.assertIsInstance(said.exception.__cause__, kept.LowAllowance)
        self.assertIn("nearly used", str(said.exception))
        self.assertEqual(len(side.seen), 1)

    def test_an_allowance_used_up_is_unknown_at_once(self):
        side = MadeUpGitHub({1: many(1, 3)}, remaining=0)
        side.fail = {"/user/installations": 403}
        with self.assertRaises(reach.Unknown) as said:
            reach.reachable(hub(side))
        self.assertEqual(said.exception.code, 403)
        self.assertEqual(len(side.seen), 1)                                   # no trying again: it only waits

    def test_the_token_is_in_no_repr_and_the_hub_only_reads(self):
        gh = hub(MadeUpGitHub({}))
        self.assertNotIn(TOKEN, repr(gh))
        with self.assertRaises(ValueError):
            gh._request("POST", "user/installations", {})
        self.assertNotIn(TOKEN, repr(reach.reachable(gh)))


class OwnStore(unittest.TestCase):
    def test_a_hub_takes_no_store_from_outside(self):
        for given in ((TOKEN, kept.Store()), (TOKEN, None)):
            with self.assertRaises(TypeError):
                reach.UserHub(*given, opener=MadeUpGitHub({}))
        with self.assertRaises(TypeError):
            reach.UserHub(TOKEN, store=kept.Store(), opener=MadeUpGitHub({}))

    def test_its_store_is_in_memory_alone_and_saving_writes_nothing(self):
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            before = dict(os.environ)
            os.environ["XDG_CACHE_HOME"] = home
            try:
                gh = hub(MadeUpGitHub({1: many(1, 3)}))
                reach.reachable(gh)
                self.assertIsNone(gh.store.path)
                self.assertTrue(gh.store.kept)
                gh.store.save()
            finally:
                os.environ.clear()
                os.environ.update(before)
            self.assertEqual(list(pathlib.Path(home).rglob("*")), [])

    def test_two_hubs_never_share_kept_answers(self):
        side = MadeUpGitHub({1: many(1, 3)})
        first, second = hub(side), hub(side)
        self.assertIsNot(first.store, second.store)
        reach.reachable(first)
        side.seen = []
        reach.reachable(second)
        self.assertEqual([tag for _, tag in side.seen], [None, None])          # nothing of the first's tags is sent
        self.assertEqual(second.counts, {"asked": 2, "free": 0, "paid": 2})


class Served(unittest.TestCase):
    A, B, C = reach.Candidate("o/a", 1, True), reach.Candidate("o/b", 2, False), reach.Candidate("o/c", 3, True)

    def test_a_fixed_list_keeps_the_names_it_was_given_exactly(self):
        picked = reach.candidates_served(reach.Reach((self.A, self.B, self.C), False), served.Fixed(["o/a", "o/b", "O/C"]))
        self.assertEqual(picked, reach.Picked((self.A, self.B), False))

    def listed(self, records, clock=lambda: 1000.0):
        memory = store.Memory(clock=clock)
        for name, (number, show) in records.items():
            memory.put(served.key(name), served.record(name, number, show, False))
        return served.Listed(memory)

    def test_a_listed_floor_checks_the_number_and_shows_public_only_while_public(self):
        serving = self.listed({"O/A": (1, "always"), "o/b": (2, "public"), "o/c": (30, "always")})
        picked = reach.candidates_served([self.A, self.B, self.C, reach.Candidate("o/d", 4, True)], serving)
        # o/a: its record, whatever the capitals. o/b: private, and its record shows it only while public.
        # o/c: GitHub's number is another repository's (renamed away, a newcomer at the old name). o/d: no record.
        self.assertEqual(picked, reach.Picked((self.A,), False))
        self.assertEqual(reach.candidates_served([self.B._replace(public=True)], serving).candidates, (self.B._replace(public=True),))

    def test_a_list_that_cannot_be_read_is_passed_on_never_a_no(self):
        class Down:
            def has(self, project):
                raise served.Unavailable("The list of projects this floor serves could not be read just now.")
        with self.assertRaises(served.Unavailable):
            reach.candidates_served([self.A], Down())

        class Broken:
            def get(self, name):
                raise store.StoreError("refused")
        with self.assertRaises(served.Unavailable):
            reach.candidates_served([self.A], served.Listed(Broken()))

    def test_at_most_fifty_and_more_said_and_a_cut_reach_stays_cut(self):
        every = [reach.Candidate(f"o/r{n}", n, True) for n in range(1, 61)]
        serving = served.Fixed([c.name for c in every])
        picked = reach.candidates_served(every, serving)
        self.assertEqual((len(picked.candidates), picked.more), (50, True))
        self.assertEqual(reach.candidates_served(every[:50], serving), reach.Picked(tuple(every[:50]), False))
        self.assertTrue(reach.candidates_served(reach.Reach(tuple(every[:2]), True), serving).more)

    def test_a_name_differing_only_in_capitals_is_kept_once_the_first(self):
        upper = reach.Candidate("O/A", 7, True)
        serving = served.Fixed(["o/a", "O/A"])
        self.assertEqual(reach.candidates_served([self.A, upper], serving), reach.Picked((self.A,), False))
        self.assertEqual(reach.candidates_served([upper, self.A], serving), reach.Picked((upper,), False))
        # one that is not served does not stand in the way of a later one that is
        listed = self.listed({"o/a": (1, "always")})
        self.assertEqual(reach.candidates_served([upper, self.A], listed), reach.Picked((self.A,), False))

    def test_only_candidates(self):
        with self.assertRaises(TypeError):
            reach.candidates_served([("o/a", 1, True)], served.Fixed(["o/a"]))

    def test_serves_as_is_the_rule_serves_uses(self):
        for found in (None, served.Entry("o/a", 1, "always", False, None), served.Entry("o/a", 1, "public", False, None), served.Entry("o/a", None, "always", True, None)):
            for description in ({"id": 1, "private": False}, {"id": 1, "private": True}, {"id": 2, "private": False}, {"id": True, "private": False},
                                {"id": 1, "private": False, "visibility": "internal"}):
                with self.subTest(found=found, description=description):
                    self.assertEqual(served.serves(found, description), served.serves_as(found, description["id"], served.public(description)))
        self.assertFalse(served.serves_as(served.Entry("o/a", 1, "public", False, None), 1, 1))       # True only, never 1


class Loading(unittest.TestCase):
    """factory.reach is loaded by `app.build` for a floor whose projects are records in its store, and by nothing
    else: not by importing any part of the app that runs, not by any floor given a fixed list (on your own machine,
    behind a shared store, or on AWS Lambda), and not by the server on your own machine. The one line in factory/
    that loads it is in `build`."""

    def run_alone(self, body: str) -> str:
        """Run `body` in a fresh Python with nothing loaded, made-up AWS and GitHub only, and no network to reach.
        -> the last line it printed."""
        script = (f"import sys; sys.path.insert(0, {str(ROOT)!r}); sys.path.insert(0, {str(ROOT / 'tests')!r})\n" + body)
        done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120, env={"PATH": os.environ.get("PATH", "")})
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        return done.stdout.strip().splitlines()[-1]

    def test_importing_what_runs_loads_none_of_it(self):
        self.assertEqual(self.run_alone("from factory import app, shared, on_lambda, served, kept\nprint('factory.reach' in sys.modules)"), "False")

    BUILT = (
        "import os, io, contextlib, unittest\n"
        "import test_on_lambda as lam\n"
        "from factory import app\n"
        "class T(unittest.TestCase):\n"
        "    def runTest(self):\n"
        "        world = lam.Function(self, **SETTINGS)\n"
        "        copy = world.copy()\n"
        "        assert copy.ready(), world.log()\n"
        "        copy.signins.make('t')\n"
        "        self.loaded = 'factory.reach' in sys.modules\n"
        "t = T(); r = unittest.TestResult(); t.run(r)\n"
        "assert not r.errors and not r.failures, r.errors + r.failures\n"
        "print(t.loaded)\n")

    def test_a_fixed_list_floor_on_lambda_loads_none_of_it_and_a_listed_one_does(self):
        self.assertEqual(self.run_alone("SETTINGS = {}\n" + self.BUILT), "False")                                         # one project
        self.assertEqual(self.run_alone("SETTINGS = {'GITHUB_REPOSITORY': None, 'GITHUB_REPOSITORIES': 'example/shop,example/site'}\n" + self.BUILT), "False")      # several
        self.assertEqual(self.run_alone("SETTINGS = {'GITHUB_REPOSITORY': None, 'FACTORY_PROJECTS': 'store'}\n" + self.BUILT), "True")      # the only one that does

    def test_a_fixed_list_floor_in_process_or_behind_a_shared_store_loads_none_of_it(self):
        for argv in ("['--repo', 'example/shop']",                                                                   # your own machine
                     "['--repo', 'example/shop', '--repo', 'example/site', '--hosted', 'https://floor.example.com', '--sign-in', 'Iv1.0123456789abcdef']"):      # hosted, in process
            with self.subTest(argv=argv):
                body = ("import io, contextlib\nfrom unittest import mock\nfrom factory import app\n"
                        "with mock.patch.dict('os.environ', {'GITHUB_TOKEN': 'made-up'}, clear=True), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):\n"
                        f"    built = app.build({argv})\n"
                        "    assert not isinstance(built, int), built\n"
                        "    built.handler()\n"
                        "print('factory.reach' in sys.modules)")
                self.assertEqual(self.run_alone(body), "False")
        # Behind a shared store (shared.SignIns), with several projects: on Lambda's copy, above, is that very path.

    def test_the_one_line_that_loads_it_is_in_build(self):
        import ast
        found = []
        for path in sorted((ROOT / "factory").glob("*.py")):
            tree = ast.parse(path.read_text(), str(path))
            for node in ast.walk(tree):
                names = [a.name for a in node.names] if isinstance(node, (ast.Import, ast.ImportFrom)) else []
                module = getattr(node, "module", None) or ""
                if any(re.search(r"\breach\b", one) for one in [*names, module]):
                    found.append((path.name, node))
            for line in path.read_text().splitlines():                                  # (and nothing loads it by name another way)
                self.assertFalse("import_module" in line and "reach" in line, (path.name, line))
                self.assertFalse("__import__" in line and "reach" in line, (path.name, line))
        self.assertEqual([name for name, _ in found], ["app.py"])
        tree = ast.parse((ROOT / "factory" / "app.py").read_text())
        build = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "build")
        inside = [node for node in ast.walk(build) if isinstance(node, ast.ImportFrom) and node.lineno == found[0][1].lineno]
        self.assertEqual(len(inside), 1, "the line that loads factory.reach is not inside app.build")
        self.assertEqual((found[0][1].module, [a.name for a in found[0][1].names]), (None, ["reach"]))      # `from . import reach`
        self.assertEqual(found[0][1].level, 1)


if __name__ == "__main__":
    unittest.main()
