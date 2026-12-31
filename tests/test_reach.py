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

from factory import kept, reach, served, store
import made_up_http as httperror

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
                    raise httperror.HTTPError(req.full_url, what, "no", {**LIMITS, "x-ratelimit-remaining": str(self.remaining)}, io.BytesIO(b"{}"))
                if isinstance(what, bytes):
                    return Answer(what, {**LIMITS, "x-ratelimit-remaining": str(self.remaining)})
                raise what
        body = json.dumps(self.answer(url.path, urllib.parse.parse_qs(url.query))).encode()
        tag = '"%x"' % (hash(body) & 0xFFFFFFFF)
        headers = {**LIMITS, "ETag": tag}
        if req.get_header("If-none-match") == tag:
            raise httperror.HTTPError(req.full_url, 304, "Not Modified", {**headers, "x-ratelimit-remaining": str(self.remaining)}, io.BytesIO(b""))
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
        self.assertEqual(found, reach.Reach((reach.Candidate("o/a", 1, True), reach.Candidate("o/b", 2, False), reach.Candidate("o/c", 3, False)), False, ("o",),
                                            (reach.Installation("o", False, None, 3),)))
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

    def test_the_accounts_are_each_once_in_githubs_order_and_never_a_suspended_or_malformed_one(self):
        # (0.144.0) for the repositories listing alone: which accounts the app is installed on, for showing
        side = MadeUpGitHub({1: [repo(1, "northgate/a")], 2: [], 3: [], 4: [], 5: [], 6: []})
        side.extra = {1: {"account": {"login": "northgate"}}, 2: {"account": {"login": "someone"}}, 3: {"account": {"login": "NorthGate"}},
                      4: {"account": {"login": "bad/name"}}, 5: {"account": None}, 6: {"account": {"login": "gone"}, "suspended_at": "2026-12-01T00:00:00Z"}}
        self.assertEqual(reach.reachable(hub(side)).accounts, ("northgate", "someone"))
        self.assertEqual(reach.Reach((), False).accounts, ())                 # (defaulted: what was made without it reads as before)

    def test_when_it_was_last_pushed_to_comes_from_the_same_answer_or_is_none(self):
        # (0.144.0) for showing "last activity" alone; never part of what the door compares (served_entry, the Hint's digest)
        side = MadeUpGitHub({1: [repo(1, "o/a", pushed_at="2026-12-29T10:00:00Z", updated_at="2026-12-30T10:00:00Z"), repo(2, "o/b", updated_at="2026-12-01T00:00:00Z"),
                                 repo(3, "o/c", pushed_at="yesterday"), repo(4, "o/d", pushed_at=17), repo(5, "o/e")]})
        found = reach.reachable(hub(side)).candidates
        self.assertEqual([c.pushed for c in found], ["2026-12-29T10:00:00Z", "2026-12-01T00:00:00Z", None, None, None])
        self.assertEqual(found[0][:3], ("o/a", 1, True))
        self.assertEqual(len(side.seen), 2)                                    # nothing more asked for it

    def test_each_installation_says_whether_it_was_given_selected_repositories_and_where_to_choose(self):
        # (0.145.1) from the same answer: repository_selection and html_url, the latter held to GitHub's own settings pages
        side = MadeUpGitHub({1: [repo(1, "o/a"), repo(2, "o/b")], 2: [repo(3, "someone/x")], 3: [], 4: []})
        side.extra = {1: {"account": {"login": "o"}, "repository_selection": "selected", "html_url": "https://github.com/organizations/o/settings/installations/1"},
                      2: {"account": {"login": "someone"}, "repository_selection": "all", "html_url": "https://github.com/settings/installations/2"},
                      3: {"account": {"login": "p"}, "repository_selection": "selected", "html_url": "https://evil.example/settings/installations/3"},
                      4: {"account": {"login": "q"}, "html_url": "https://github.com/settings/installations/4?x=1"}}
        self.assertEqual(reach.reachable(hub(side)).installations, (
            reach.Installation("o", True, "https://github.com/organizations/o/settings/installations/1", 2),
            reach.Installation("someone", False, "https://github.com/settings/installations/2", 1),
            reach.Installation("p", True, None, 0), reach.Installation("q", False, None, 0)))
        self.assertEqual(len(side.seen), 5)                                    # nothing more asked for it

    def test_total_count_is_never_believed(self):
        side = MadeUpGitHub({1: many(1, 3)})
        found = reach.reachable(hub(side))                                    # it says 99999 installations and 0 repositories
        self.assertEqual((len(found.candidates), found.more), (3, False))


class Caps(unittest.TestCase):
    def test_the_caps_are_these(self):
        self.assertEqual((reach.PER_PAGE, reach.INSTALLATION_PAGES, reach.REPOSITORY_PAGES, reach.MOST, reach.MOST_REQUESTS),
                         (100, 5, 30, 3000, 100))
        # (Since 0.101.0 no cap of its own on the projects served: the door walks the candidates a page at a time.)
        self.assertFalse(hasattr(reach, "MOST_SERVED") or hasattr(reach, "candidates_served"))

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
                raise httperror.HTTPError(req.full_url, 502, "bad", {}, io.BytesIO(b""))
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
        serving = served.Fixed(["o/a", "o/b", "O/C"])
        self.assertEqual([reach.served_entry(one, serving) is not None for one in (self.A, self.B, self.C)], [True, True, False])

    def listed(self, records, clock=lambda: 1000.0):
        memory = store.Memory(clock=clock)
        for name, (number, show) in records.items():
            memory.put(served.key(name), served.record(name, number, show, False))
        return served.Listed(memory)

    def test_a_listed_floor_checks_the_number_and_shows_public_only_while_public(self):
        serving = self.listed({"O/A": (1, "always"), "o/b": (2, "public"), "o/c": (30, "always")})
        found = [reach.served_entry(one, serving) for one in (self.A, self.B, self.C, reach.Candidate("o/d", 4, True))]
        # o/a: its record, whatever the capitals (the entry names it as the record does). o/b: private, and its record
        # shows it only while public. o/c: GitHub's number is another repository's (renamed away, a newcomer at the
        # old name). o/d: no record.
        self.assertEqual([one.id if one else None for one in found], ["O/A", None, None, None])
        self.assertEqual(reach.served_entry(self.B._replace(public=True), serving).id, "o/b")

    def test_a_list_that_cannot_be_read_is_passed_on_never_a_no(self):
        class Down:
            def has(self, project):
                raise served.Unavailable("The list of projects this floor serves could not be read just now.")
        with self.assertRaises(served.Unavailable):
            reach.served_entry(self.A, Down())

        class Broken:
            def get(self, name):
                raise store.StoreError("refused")
        with self.assertRaises(served.Unavailable):
            reach.served_entry(self.A, served.Listed(Broken()))

    def test_one_read_of_the_list_for_each_candidate(self):
        asked = []

        class Counting:
            def has(self, project):
                asked.append(project)
                return served.Entry(project, 1, "always", False, None)
        reach.served_entry(self.A, Counting())
        self.assertEqual(asked, ["o/a"])

    def test_only_candidates(self):
        with self.assertRaises(TypeError):
            reach.served_entry(("o/a", 1, True), served.Fixed(["o/a"]))

    def test_serves_as_is_the_rule_serves_uses(self):
        for found in (None, served.Entry("o/a", 1, "always", False, None), served.Entry("o/a", 1, "public", False, None), served.Entry("o/a", None, "always", True, None)):
            for description in ({"id": 1, "private": False}, {"id": 1, "private": True}, {"id": 2, "private": False}, {"id": True, "private": False},
                                {"id": 1, "private": False, "visibility": "internal"}):
                with self.subTest(found=found, description=description):
                    self.assertEqual(served.serves(found, description), served.serves_as(found, description["id"], served.public(description)))
        self.assertFalse(served.serves_as(served.Entry("o/a", 1, "public", False, None), 1, 1))       # True only, never 1


class Loading(unittest.TestCase):
    """factory.reach is loaded by `app.build` alone, in two lines and for two uses, and by nothing else: not by
    importing any part of the app that runs, and never on a floor that signs nobody in.

    WIDENED ON EDD'S WORD (30 Dec 2026, for 0.144.0: "I would expect to see all the other repositories available ...
    even if they haven't had the Factory installed yet"). Until then it was loaded for a floor whose projects are
    records in its store (FACTORY_PROJECTS=store) alone, for its door. Now, and nothing wider:
      - FOR THE DOOR, exactly as before: one line in `build`, for a listed floor alone, handed to SignIns as
        `reaching` and from there to each person's Floors (Floors._reach). Exactly one place loads it for the door.
      - FOR THE LISTING, the one new place: one line in `build`, for a floor that signs people in (`args.sign_in`),
        handed to SignIns as `listing` and from there to each person's Floors as `listing_reach`, used by the repositories
        route alone (Floors.available, GET /api/v1/repositories), which only shows.
    ON EACH KIND OF FLOOR (worded as the security review of #227 asked, 30 Dec 2026):
      - A floor given a fixed list: the door is exactly as it was. It never has reach as `reaching`, never asks reach
        who may come in, and answers byte for byte as before (below).
      - A floor whose projects are records in its store: the door's own ask (`Floors._reach`) may also be started by
        the listing. It is the same ask the projects page starts, kept as long, and it can only narrow what the door
        holds (it lets go of what is no longer among the candidates); it never lets anybody in.
    The listing's own client, its kept answer and its lock (`listing_hub`, `listing_held`, `listing_lock`) are named
    only where they are made, in the token's renewal, and in the listing's own function (ListingIsApart, below), so the
    door cannot read them on either kind of floor. A floor that signs nobody in never loads reach, and has no
    repositories route."""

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
        "        mine = copy.signins.make('t')\n"
        "        reach = sys.modules.get('factory.reach')\n"
        "        self.loaded = (reach is not None, copy.signins.reaching is reach, mine.reaching is reach, copy.signins.listing is reach, mine.listing_reach is reach)\n"
        "t = T(); r = unittest.TestResult(); t.run(r)\n"
        "assert not r.errors and not r.failures, r.errors + r.failures\n"
        "print(t.loaded)\n")

    def test_on_lambda_every_floor_loads_it_for_the_listing_and_only_a_listed_one_for_its_door(self):
        # (loaded, the door has it, a person's door has it, the listing has it, a person's listing has it)
        self.assertEqual(self.run_alone("SETTINGS = {}\n" + self.BUILT), "(True, False, False, True, True)")                                          # one project
        self.assertEqual(self.run_alone("SETTINGS = {'GITHUB_REPOSITORY': None, 'GITHUB_REPOSITORIES': 'example/shop,example/site'}\n" + self.BUILT),
                         "(True, False, False, True, True)")                                                                                           # several
        self.assertEqual(self.run_alone("SETTINGS = {'GITHUB_REPOSITORY': None, 'FACTORY_PROJECTS': 'store'}\n" + self.BUILT), "(True, True, True, True, True)")      # its door too

    def test_in_process_a_floor_with_no_sign_in_never_loads_it_and_one_with_a_sign_in_only_for_the_listing(self):
        for argv, loaded in (("['--repo', 'example/shop']", "(False, None, None)"),                                                                # your own machine
                             ("['--repo', 'example/shop', '--repo', 'example/site', '--hosted', 'https://floor.example.com', '--sign-in', 'Iv1.0123456789abcdef']",
                              "(True, False, True)")):                                                                                                 # hosted, in process
            with self.subTest(argv=argv):
                body = ("import io, contextlib\nfrom unittest import mock\nfrom factory import app\n"
                        "with mock.patch.dict('os.environ', {'GITHUB_TOKEN': 'made-up'}, clear=True), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):\n"
                        f"    built = app.build({argv})\n"
                        "    assert not isinstance(built, int), built\n"
                        "    built.handler(); signins = built.signins\n"
                        "reach = sys.modules.get('factory.reach')\n"
                        "print((reach is not None, None if signins is None else signins.reaching is reach, None if signins is None else signins.listing is reach))")
                self.assertEqual(self.run_alone(body), loaded)
        # Behind a shared store (shared.SignIns), with several projects: on Lambda's copy, above, is that very path.

    def test_the_two_lines_that_load_it_are_in_build_one_for_the_door_and_one_for_the_listing(self):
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
        self.assertEqual([name for name, _ in found], ["app.py", "app.py"])
        tree = ast.parse((ROOT / "factory" / "app.py").read_text())
        build = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "build")
        lines = {node.lineno for _, node in found}
        for one in (node for _, node in found):
            self.assertEqual((one.module, one.level), (None, 1))                                       # `from . import reach as ...`
            self.assertEqual([a.name for a in one.names], ["reach"])
        # Each is the only statement of an `if` in build: the door's under `if by_records:`, the listing's under `if args.sign_in:`.
        ifs = {ast.unparse(node.test): node for node in ast.walk(build) if isinstance(node, ast.If) and len(node.body) == 1 and node.body[0].lineno in lines}
        self.assertEqual(sorted(ifs), ["args.sign_in", "by_records"])
        self.assertEqual(ifs["by_records"].body[0].names[0].asname, "reaching")                         # exactly one place loads it for the door
        self.assertEqual(ifs["args.sign_in"].body[0].names[0].asname, "listing")                       # and exactly one for the listing
        # The listing's is handed on as `listing` and nothing else: never as the door's `reaching`.
        source = ast.unparse(build)
        self.assertNotIn("reaching=listing", source)
        self.assertNotIn("'reaching': listing", source)

    def test_on_a_fixed_list_the_door_answers_byte_for_byte_as_before_and_asks_reach_nothing(self):
        import lazy_scenarios as scenes
        import test_lazy_floors as lazy
        # On Lambda, built by app.build (which now hands every person's floors the listing): every answer and every
        # request, of GitHub, the table and the bucket, exactly what v0.94.1 measured (test_lazy_floors.BEFORE).
        self.assertEqual(scenes.on_lambda_floor(), lazy.BEFORE["on lambda"])
        # In process, the same server handed the listing, and asked the repositories listing between every step:
        # every answer of the door and every question to GitHub as without it, and nothing asked under /user.
        self.assertEqual(scenes.in_process(listing=None), lazy.BEFORE["in process"])
        handed = scenes.in_process(listing=reach, between=True)
        apart, seen, listed = handed.pop("between")
        self.assertEqual(handed, lazy.BEFORE["in process"])
        # The listing itself: answered every time, asking no project's GitHub and reading nothing, and GitHub's two
        # /user questions asked once in all (kept LISTING_SECONDS), with the person's own hub.
        self.assertEqual(apart, [[200, 0, 0, 0]] * 11)
        self.assertEqual(seen, ["/user/installations", "/user/installations/1/repositories"])
        self.assertEqual([(one["id"], one["factory"]) for one in listed["repositories"]],
                         [("example/shop", "here"), ("example/site", "here"), ("example/till", "here"), ("example/nothing", "not_listed")])
        self.assertEqual((listed["kind"], listed["accounts"], listed["more"]), ("list", ["example"], False))

    def test_the_listing_gives_nothing_to_somebody_not_signed_in_and_a_floor_with_no_sign_in_has_none(self):
        import test_on_lambda as lam
        world = lam.Function(self)
        copy = world.copy()
        self.assertTrue(copy.ready(), world.log())
        status, said, *_ = lam.read(copy(lam.event("GET", "/api/v1/repositories")))
        self.assertEqual((status, said), (401, {"error": "Sign in with GitHub to see this.", "sign_in": True}))
        from factory import app
        status, said = app.answer(app.Projects({"example/shop": "t"}), "/api/v1/repositories", {})
        self.assertEqual((status, said), (404, {"error": "This floor does not list repositories: it signs nobody in."}))


class ListingIsApart(unittest.TestCase):
    """(0.144.1, security review of #227) The listing's own client, its kept answer and its lock are named, in the whole
    of factory/, only where they are made (Floors.__init__), in the token's renewal (Floors.renew, which hands the
    client the renewed token and does nothing else with it) and in the listing's own function (Floors.available). So
    no later edit can let the door, on either kind of floor, read what the listing asked or kept. And the reach the
    listing is handed is named only where it is made, handed on, asked whether it is there, and used."""

    OWN = {"listing_hub": {"Floors.__init__", "Floors.renew", "Floors.available"},
           "listing_held": {"Floors.__init__", "Floors.available"},
           "listing_lock": {"Floors.__init__", "Floors.available"},
           "listing_back": {"Floors.__init__", "Floors.available"},              # (0.153.0) what a return from GitHub asked
           "listing_reach": {"Floors.__init__", "Floors.available", "SignIns.floors_for", "answer"},
           # (0.151.0) the accounts' numbers, from the same answer: for saying a person's own role alone, never the door's
           "listing_numbers": {"Floors.__init__", "Floors.available", "Floors.role"}}

    def where_named(self):
        import ast
        found = {name: set() for name in self.OWN}
        for path in sorted((ROOT / "factory").glob("*.py")):
            tree = ast.parse(path.read_text(), str(path))

            def walk(node, inside):
                for child in ast.iter_child_nodes(node):
                    here = inside
                    if isinstance(child, ast.ClassDef):
                        here = child.name
                    elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and "." not in inside and not (inside and inside.islower()):
                        here = f"{inside}.{child.name}" if inside else child.name      # Class.method, or a function; anything nested keeps its outer name
                    if isinstance(child, ast.Attribute) and child.attr in found:
                        found[child.attr].add((path.name, here))
                    if isinstance(child, ast.Name) and child.id in found:
                        found[child.id].add((path.name, here))
                    if isinstance(child, ast.Constant) and isinstance(child.value, str) and child.value in found:
                        found[child.value].add((path.name, here))      # (getattr by name counts too)
                    walk(child, here)
            walk(tree, "")
        return found

    def test_each_is_named_only_where_it_is_made_renewed_and_used(self):
        found = self.where_named()
        for name, allowed in self.OWN.items():
            with self.subTest(name=name):
                self.assertEqual({file for file, _ in found[name]}, {"app.py"})
                self.assertEqual({where for _, where in found[name]}, allowed)

    def test_the_renewal_only_hands_the_listings_client_the_new_token(self):
        import ast
        tree = ast.parse((ROOT / "factory" / "app.py").read_text())
        floors = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Floors")
        renew = next(n for n in floors.body if isinstance(n, ast.FunctionDef) and n.name == "renew")
        uses = [ast.unparse(n) for n in ast.walk(renew) if isinstance(n, ast.If) and "listing_hub" in ast.unparse(n.test)]
        self.assertEqual(uses, ["if self.listing_hub is not None:\n    self.listing_hub.token = token"])

    def test_the_doors_own_functions_name_none_of_them(self):
        found = self.where_named()
        door = {"Floors._reach", "Floors._walk", "Floors._let_in", "Floors.door", "Floors._door_listed", "Floors.page", "Floors.listing", "Floors.names",
                "Floors._ask_all", "Floors._ask_each", "Floors.floor", "Floors._floor", "Floors.opened", "Floors._floor_listed", "Floors.door_one"}
        for name in self.OWN:
            self.assertFalse({where for _, where in found[name]} & door, name)


if __name__ == "__main__":
    unittest.main()
