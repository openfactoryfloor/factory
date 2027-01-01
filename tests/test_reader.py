"""The reader (factory/reader.py), with a made-up office, a made-up GitHub and made-up passes: what it may ask, where its pass goes,
when it stops, what its log says, and that docs/READER.md says the settings there are."""
import ast
import base64
import contextlib
import io
import json
import os
import pathlib
import re
import sys
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "hosting"))

import made_up_aws  # noqa: E402
import made_up_busy as mb  # noqa: E402
import reader_settings as settings  # noqa: E402
import test_batch_start as tbs  # noqa: E402
from test_batch import C1, HEAD, LAST  # noqa: E402
from factory import kept, reader, review_gate  # noqa: E402

NUMBER = 4242
ONE, TWO = "ghs_" + "a" * 36, "ghs_" + "b" * 36         # made up
SOURCE = (ROOT / "factory" / "reader.py").read_text(encoding="utf-8")
PAGE = (ROOT / "docs" / "READER.md").read_text(encoding="utf-8")
SHA = "a" * 40


class Wire:
    """The made-up GitHub, which notes what each request carried, and may say how much is left, or answer with something else."""
    opened, seconds = 0, 0.0

    def __init__(self, left=None, instead=None, tags_by_pass=False):
        self.github, self.sent, self.left, self.instead, self.tags_by_pass = mb.GitHub(mb.Busy()), [], left, instead, tags_by_pass

    def __call__(self, req, timeout):
        self.sent.append((req.get_method(), req.full_url, dict(req.header_items()), req.data, timeout))
        found = self.instead(req) if self.instead is not None else None
        if found is not None:
            raise found
        if self.tags_by_pass and req.get_header("Authorization") != self.sent[0][2]["Authorization"]:
            req.headers.pop("If-none-match", None)       # (a GitHub whose tags are good for the pass they were given to alone)
        try:
            resp = self.github(req, timeout)
        except urllib.error.HTTPError as e:
            self.limits(e.headers)
            raise
        self.limits(resp.headers)
        return resp

    def limits(self, headers):
        if self.left is not None:
            headers["x-ratelimit-remaining"] = str(self.left(len(self.sent)))
        headers["x-ratelimit-reset"] = str(int(time.time()) + 3000)


def passes(*given, name=mb.SHOP):
    left = list(given or (ONE, TWO))

    def pass_for(number):
        pass_for.asked.append(number)
        found = left.pop(0)
        if isinstance(found, Exception):
            raise found
        return reader.Pass(found, int(time.time()) + 3000, name)
    pass_for.asked = []
    return pass_for


class Run:
    def __init__(self, wire=None, pass_for=None, **more):
        self.wire, self.pass_for, self.lines = wire or Wire(), pass_for or passes(), []
        self.reader = reader.Reader(self.pass_for, say=self.lines.append, inner=lambda: self.wire, wall=lambda: mb.NOW.timestamp(), **more)
        self.said = self.reader(NUMBER)

    def numbers(self, what):
        line = next(one for one in self.lines if one.startswith(f"Reader {NUMBER}: questions {what}:"))
        return [int(n) for n in re.findall(r"(\d+) (?:asked|charged|free|failed|not on the list|wanted graphql)", line)]


class WhatItMeasures(unittest.TestCase):
    def test_four_readings_two_passes_and_nothing_written(self):
        run = Run()
        self.assertEqual((run.said, run.pass_for.asked, run.wire.github.wrote, run.wire.github.unknown), ("done", [NUMBER, NUMBER], [], []))
        asked, charged, free, failed, unlisted, graphql = run.numbers("first")
        self.assertEqual((asked, free, failed, unlisted, graphql), (charged, 0, 0, 0, 0))
        self.assertGreater(asked, 100)
        for what in ("again, same pass", "again, another pass", "as a page does"):
            asked, charged, free, failed, unlisted, _ = run.numbers(what)
            self.assertEqual((charged, free, failed, unlisted), (1, asked - 1, 0, 0), what)      # (the factory file, which is read afresh)
        self.assertLess(run.numbers("as a page does")[0], run.numbers("again, another pass")[0])
        self.assertEqual(sum(": whole, " in one for one in run.lines), 4)
        self.assertIn(f"Reader {NUMBER}: author access: answered.", run.lines)
        self.assertEqual(run.lines[-1], f"Reader {NUMBER}: done: nothing was kept.")

    def test_it_would_show_tags_that_end_with_their_pass(self):
        run = Run(Wire(tags_by_pass=True))
        self.assertEqual(run.numbers("again, same pass")[1], 1)
        asked, charged, free, *_ = run.numbers("again, another pass")
        self.assertEqual((charged, free), (asked, 0))

    def test_an_author_that_may_not_be_asked_about_is_one_line(self):
        run = Run(Wire(instead=lambda req: review_gate.HTTPError(req.full_url, 403, "No", {}, io.BytesIO(b"")) if "/collaborators/" in req.full_url else None))
        self.assertEqual(run.said, "done")
        self.assertIn(f"Reader {NUMBER}: author access: github said 403.", run.lines)

    def test_they_are_read_as_a_page_is(self):
        """The same call as the page's own reading (shared.Projects._through_the_copy): seven days, events kept."""
        seen, real = [], reader.status.gather
        with mock.patch.object(reader.status, "gather", lambda *a, **k: seen.append((a[2], sorted(k), len(k["remembered"]))) or real(*a, **k)):
            Run()
        self.assertEqual([(days, names) for days, names, _ in seen], [(7, ["keep_events", "now", "remembered"])] * 4 + [(7, ["keep_events", "remembered"])])
        self.assertEqual([n for *_, n in seen][:3], [0, 0, 0])
        self.assertGreater(seen[3][2], 1)                # only the page's goes by what was settled

    def test_a_project_read_in_full_asks_nothing_that_is_not_on_the_list(self):
        """With lessons kept, a release line watched and a builder whose jobs are noted, as the made-up project's own factory file has not."""
        more = mb.RULES.replace("    workflow: deploy.yml\n", "    workflow: deploy.yml\n    watch: smoke.yml\n") + "lessons:\n  file: docs/LESSONS.md\n"
        wire = Wire()
        real = wire.github.busy.answer
        wire.github.busy.answer = lambda path: (more.encode() if path == "contents/factory.yml" else {"type": "file", "path": "docs/LESSONS.md", "encoding": "base64", "size": 11, "content": base64.b64encode(b"- a lesson\n").decode()} if path.startswith("contents/docs/LESSONS") else
                                                [{"commit": {"committer": {"date": mb.at(50)}}}] if path.startswith("commits?path=") else real(path))
        run = Run(wire)
        self.assertEqual(run.said, "done", run.lines[-3:])
        self.assertEqual(run.numbers("first")[4], 0)
        for word in ("lessons file", "lessons changed"):
            self.assertTrue(any(f"kind first: {word} 1 asked" in one for one in run.lines), word)
        self.assertTrue(any("actions/workflows/smoke.yml/runs?status=failure" in url for _, url, *_ in wire.sent))


class WhatItMayAsk(unittest.TestCase):
    GOOD = {"factory file": "contents/factory.yml", "lessons file": "contents/docs/LESSONS.md", "lessons changed": "commits?path=docs/LESSONS.md&per_page=1",
            "changes": "pulls?state=open&sort=created&direction=desc&per_page=100", "change": "pulls/7", "change commits": "pulls/7/commits?per_page=100&page=1",
            "requests": "issues?state=closed&labels=feature&since=2026-12-25T00%3A00%3A00Z&per_page=100", "request": "issues/7", "comments": "issues/7/comments?per_page=100&page=2",
            "request events": "issues/7/events?per_page=100&page=1", "comment": "issues/comments/7", "statuses": f"commits/{SHA}/statuses?per_page=100&page=1",
            "checks": f"commits/{SHA}/check-runs?filter=latest&per_page=100&page=1", "notices": "check-runs/7/annotations?per_page=50",
            "runs": "actions/runs?created=%3E2026-12-25T00:00:00Z&per_page=100&page=1", "workflow runs": "actions/workflows/deploy.yml/runs?branch=main&per_page=100",
            "jobs": "actions/runs/7/jobs?per_page=100", "compared": f"compare/{SHA}...{SHA}", "commit": f"commits/{SHA}", "author access": "collaborators/alice/permission",
            "batch branch": "branches/release-1.x", "batch factory file": "contents/factory.yml?ref=" + SHA, "requests by one account": "issues?state=open&creator=github-actions%5Bbot%5D&per_page=100&page=1"}

    def test_the_list_whole(self):
        """THE GUARD: every question there is. A new kind is a reviewed change here."""
        self.assertEqual([word for word, _ in reader.QUESTIONS], list(self.GOOD))
        for word, path in self.GOOD.items():
            self.assertEqual(reader.question(path), word)
            self.assertEqual(reader.question(path, reader.RAW), word if word in ("factory file", "batch factory file") else None)
        self.assertEqual(reader.AS_WRITTEN, ("factory file", "batch factory file"))
        self.assertEqual(reader.question("actions/runs/7/jobs?per_page=100&filter=all"), "jobs")

    def test_what_is_never_asked(self):
        for path in ("", "contents/", "contents/src/app.py", "contents/factory.yml?ref=x", "contents/docs/LESSONS.md/x", "contents/docs/../.env", "contents/docs/LESSONSxmd", "contents/factoryxyml", "contents/other.yml", "contents/.github/workflows/ci.yml",
                     "zipball", "tarball/main", "actions/jobs/7/logs", "actions/runs/7/logs", "actions/runs/7/artifacts", "actions/artifacts/7/zip", "actions/secrets", "actions/variables",
                     "git/trees/" + SHA, "git/blobs/" + SHA, "git/ref/heads/main", "pulls/7/files?per_page=100", "pulls/7.diff", "hooks", "keys", "collaborators", "collaborators/alice",
                     "collaborators/alice/../bob/permission", "code-scanning/alerts", "pulls/0", "pulls/7/", "pulls/7\n", "pulls/7?x=1", "pulls/7#x", "issues/7/comments",
                     f"compare/main...{SHA}", "commits/main", f"commits/{SHA}/../../contents/x", "actions/workflows/../../../x/runs?per_page=1", "actions/runs?created=x&per_page=1&page=1&x=1",
                     "issues?state=open&labels=a&since=b&q=c&per_page=1", None, 7,
                     "branches", "branches/", "branches?per_page=100", "branches/main/protection", "branches/main/", "branches/a/b", "branches/a%2Fb", "branches/a..b", "branches/..", "branches/.a", "branches/main?x=1", "branches/main\n",
                     "branches/" + "a" * 101, "rules/branches/main", "contents/factory.yml?ref=main", "contents/factory.yml?ref=" + SHA[1:], "contents/factory.yml?ref=" + SHA.upper(), f"contents/factory.yml?ref={SHA}&x=1",
                     "contents/factory.yml?ref=refs/heads/main", "contents/docs/LESSONS.md?ref=" + SHA, "contents/src/app.py?ref=" + SHA, "contents/factory.yml?x=1&ref=" + SHA, "actions/runs/7/jobs?per_page=100&filter=latest",
                     "actions/runs/7/jobs?filter=all", "actions/runs/7/logs?per_page=1&filter=all", "actions/runs/7/attempts/1/jobs?per_page=100", "issues?state=all&creator=alice&per_page=100", "issues?state=open&creator=a/b&per_page=100",
                     "issues?state=open&creator=*&per_page=100", "issues?state=open&creator=a%2Fb&per_page=100", "issues?state=open&creator=a%5Badmin%5D&per_page=100", "issues?state=open&creator=&per_page=100", "issues?state=open&creator=alice", "issues?state=open&creator=alice&labels=x&per_page=100"):
            self.assertIsNone(reader.question(path), path)
            self.assertIsNone(reader.question(path, reader.RAW), path)
        for accept in ("application/vnd.github.diff", "application/vnd.github.patch", None, "*/*"):
            self.assertIsNone(reader.question("pulls/7", accept))

    def hub(self):
        wire = Wire()
        return wire, reader.Hub(mb.SHOP, reader.Way(reader.Pass(ONE, int(time.time()) + 3000, mb.SHOP), time.monotonic() + 60, time.monotonic, wire))

    def test_the_hub_has_no_other_way(self):
        wire, hub = self.hub()
        for path in ("contents/src/app.py", "git/trees/" + SHA):
            for ask in (hub.get, hub.conditional, lambda p: hub._request("GET", p, accept=reader.RAW), lambda p: hub.pages(p, 10)):
                with self.assertRaises(reader.Stop):
                    ask(path)
        for method, body in (("POST", {"a": 1}), ("PUT", None), ("PATCH", {}), ("DELETE", None), ("GET", {})):
            with self.assertRaises(reader.Stop):
                hub._request(method, "pulls/100", body)
        for name in ("redirected", "job_log", "request_once", "set_status", "raw_file"):
            self.assertFalse(hasattr(hub, name), name)
        with self.assertRaises(ValueError):
            hub.graphql("query { viewer { login } }", {})
        self.assertEqual((wire.sent, hub.graphqls), ([], 1))

    def test_what_the_hub_is_made_from_is_known(self):
        """THE GUARD: a new way to ask GitHub, in the classes this is made from, is looked at here."""
        ways = {name for cls in (review_gate.GitHub, kept.KeptHub) for name, one in vars(cls).items() if callable(one) and not name.startswith("__")}
        self.assertEqual(ways, INHERITED)

    def test_the_way_puts_the_pass_on_nothing_but_a_question_about_that_project(self):
        good = {"url": f"https://api.github.com/repos/{mb.SHOP}/pulls/100", "method": "GET", "data": None, "accept": reader.JSON, "who": "Bearer " + reader.STAND_IN}
        for change in ({}, {"url": "https://api.github.com/repos/example/other/pulls/100"}, {"url": "https://api.github.com/repos/example/ship/pulls/100"}, {"url": f"https://api.github.com/repos/{mb.SHOP}x/pulls/100"},
                       {"url": f"https://evil.example/repos/{mb.SHOP}/pulls/100"}, {"url": f"http://api.github.com/repos/{mb.SHOP}/pulls/100"}, {"url": f"https://api.github.com:444/repos/{mb.SHOP}/pulls/100"},
                       {"url": f"https://x@api.github.com/repos/{mb.SHOP}/pulls/100"}, {"url": "https://api.github.com/user"}, {"url": "https://api.github.com/graphql"},
                       {"url": good["url"] + "/merge"}, {"url": good["url"] + "?x=1"}, {"method": "POST"}, {"method": "DELETE"}, {"data": b"{}"}, {"accept": "*/*"}, {"who": "Bearer " + TWO}):
            wire, one = Wire(), {**good, **change}
            way = reader.Way(reader.Pass(ONE, int(time.time()) + 3000, mb.SHOP), time.monotonic() + 60, time.monotonic, wire)
            req = urllib.request.Request(one["url"], data=one["data"], method=one["method"], headers={"Accept": one["accept"], "Authorization": one["who"], "If-None-Match": '"x"', "X-More": "y"})
            if change:
                with self.assertRaises(reader.Stop):
                    way(req)
                self.assertEqual(wire.sent, [], change)
                continue
            way(req)
            (method, url, headers, data, timeout), = wire.sent
            self.assertEqual((method, url, data), ("GET", good["url"], None))
            self.assertEqual(headers, {"Accept": reader.JSON, "X-github-api-version": "2022-11-28", "User-agent": "factory-reader", "Authorization": "Bearer " + ONE, "If-none-match": '"x"'})
            self.assertLessEqual(timeout, reader.REQUEST_SECONDS)

    def test_a_redirect_is_never_followed(self):
        class Moved:
            status, reason, headers = 302, "Found", {"Location": "https://evil.example/"}

            def read(self):
                return b""
        way, asked = reader.Straight(), []
        conn = mock.Mock(sock=object(), timeout=3)
        conn.getresponse.return_value = Moved()
        way.local.held, way.local.thaws = {("https", "api.github.com"): conn}, kept.THAWS[0]
        with mock.patch.object(reader.urllib.request, "getproxies", return_value={}), mock.patch.object(reader.urllib.request, "urlopen", side_effect=AssertionError("followed")), \
                mock.patch.object(reader.signin, "straight", side_effect=lambda req, timeout: asked.append(req.full_url) or "straight"):
            self.assertEqual(way(urllib.request.Request("https://api.github.com/x"), timeout=3), "straight")
        self.assertEqual(asked, ["https://api.github.com/x"])      # (the same address again, by the opener that follows nothing)

    def test_a_connection_that_cannot_be_opened_is_said_as_the_network(self):
        way = reader.Straight()
        with mock.patch.object(reader.urllib.request, "getproxies", return_value={}), mock.patch("http.client.HTTPSConnection.connect", side_effect=ConnectionRefusedError("x")):
            with self.assertRaises(urllib.error.URLError):
                way(urllib.request.Request("https://api.github.com/x"), timeout=1)
        self.assertEqual(way.opened, 0)

    def test_the_connections_opened_are_counted_once_each(self):
        way = reader.Straight()

        def connect(conn):
            conn.sock = mock.Mock()
        with mock.patch("http.client.HTTPSConnection.connect", connect):
            way._connection("https", "api.github.com", 3)
            way._connection("https", "api.github.com", 3)
        self.assertEqual(way.opened, 1)


class WhenItStops(unittest.TestCase):
    def test_at_half_the_allowance(self):
        run = Run(Wire(left=lambda n: 2500 if n >= 30 else 2600))
        self.assertEqual((run.said, run.pass_for.asked), ("stopped", [NUMBER]))
        self.assertEqual(run.lines[-1], f"Reader {NUMBER}: stopped, half the allowance.")
        self.assertLess(len(run.wire.sent), 30 + 20)     # (those already on their way)
        self.assertEqual(Run(Wire(left=lambda n: 2501)).said, "done")

    def test_at_its_time(self):
        now = [0.0]

        def clock():
            now[0] += 0.5
            return now[0]
        run = Run(clock=clock)
        self.assertEqual((run.said, run.lines[-1]), ("stopped", f"Reader {NUMBER}: stopped, time."))
        self.assertLess(reader.SECONDS + reader.REQUEST_SECONDS, settings.TIMEOUT)

    def test_a_stop_that_a_part_of_the_reading_goes_on_without_still_stops_it(self):
        real = reader.status.gather

        def gather(gh, *a, **k):
            with mock.patch.object(reader.Hub, "half", return_value=True), contextlib.suppress(Exception):
                gh.get("pulls/100")
            return real(gh, *a, **k)
        with mock.patch.object(reader.status, "gather", gather):
            run = Run()
        self.assertEqual((run.said, run.lines[-1]), ("stopped", f"Reader {NUMBER}: stopped, half the allowance."))
        self.assertTrue(any("reading first: cut short" in one for one in run.lines))

    def test_no_question_is_waited_for_longer_than_its_limit_or_than_what_is_left(self):
        for left, given, waited in ((100.0, None, reader.REQUEST_SECONDS), (100.0, 60, reader.REQUEST_SECONDS), (100.0, 3, 3), (5.0, 60, 5.0), (5.0, None, 5.0)):
            wire = Wire()
            way = reader.Way(reader.Pass(ONE, int(time.time()) + 3000, mb.SHOP), 1000.0 + left, lambda: 1000.0, wire)
            hub = reader.Hub(mb.SHOP, way)
            if given is None:
                hub.get("pulls/100")                     # (as a reading asks: with the hub's own patience, which is longer)
            else:
                way(urllib.request.Request(f"https://api.github.com/repos/{mb.SHOP}/pulls/100", headers={"Accept": reader.JSON, "Authorization": "Bearer " + reader.STAND_IN}), timeout=given)
            self.assertEqual([timeout for *_, timeout in wire.sent], [waited], (left, given))
        self.assertEqual(reader.REQUEST_SECONDS, 20.0)

    def test_at_any_no_from_the_office(self):
        for word in reader.NOES:
            for before in ((), (ONE,)):
                run = Run(pass_for=passes(*before, reader.NoPass(word)))
                self.assertEqual(run.said, "no pass")
                self.assertEqual(run.lines[-1], f"Reader {NUMBER}: no pass, {word}{': nothing was kept of it' if word in reader.GONE else ''}.")
                self.assertEqual(bool(run.wire.sent), bool(before))

    def test_at_what_goes_wrong_and_says_it_in_its_own_words(self):
        loud = "ghs_secret example/private a title"
        for error, said in ((urllib.error.URLError(loud), "github not reached"), (review_gate.HTTPError(loud, 401, loud, {}, io.BytesIO(loud.encode())), "github said 401"),
                            (RuntimeError(loud), "a fault"), (KeyError(loud), "a fault")):
            with mock.patch.object(reader.time, "sleep"):
                run = Run(Wire(instead=lambda req, error=error: error))
            self.assertEqual((run.said, run.lines[-1]), ("stopped", f"Reader {NUMBER}: stopped, {said}."))
            self.assertNotIn("secret", "".join(run.lines))


class WhatIsNotOnTheList(unittest.TestCase):
    """It is never sent, the reading goes on without it, and the log says its shape and nothing of the project's."""

    def asking(self, *paths, accept=reader.JSON):
        real = reader.status.gather

        def gather(gh, *a, **k):
            for path in paths:
                with contextlib.suppress(urllib.error.HTTPError):
                    gh._request("GET", path, accept=accept)
            return real(gh, *a, **k)
        with mock.patch.object(reader.status, "gather", gather):
            return Run()

    def test_all_four_readings_are_made_and_it_is_never_sent(self):
        run = self.asking("contents/src/app.py", "git/trees/" + SHA)
        self.assertEqual((run.said, run.lines[-1]), ("done", f"Reader {NUMBER}: done: nothing was kept."))
        self.assertEqual(sum(": whole, " in one for one in run.lines), 4)
        for what in ("first", "again, same pass", "again, another pass", "as a page does"):
            self.assertEqual(run.numbers(what)[4], 2, what)
            self.assertIn(f"Reader {NUMBER}: not on the list {what}: 1 of contents/*.", run.lines)
            self.assertIn(f"Reader {NUMBER}: not on the list {what}: 1 of git/trees/SHA.", run.lines)
        self.assertEqual([url for _, url, *_ in run.wire.sent if "app.py" in url or "/git/" in url], [])

    def test_a_lessons_file_kept_elsewhere_is_taken_as_not_there_and_the_rest_is_read(self):
        more = mb.RULES + "lessons:\n  file: docs/OTHER.md\n"
        wire = Wire()
        real = wire.github.busy.answer
        wire.github.busy.answer = lambda path: more.encode() if path == "contents/factory.yml" else real(path)
        run = Run(wire)
        self.assertEqual((run.said, run.numbers("first")[4]), ("done", 1))
        self.assertIn(f"Reader {NUMBER}: not on the list first: 1 of contents/*.", run.lines)

    def test_each_time_is_counted_and_it_has_our_own_word(self):
        run = self.asking("branches/a", "branches/b", "git/labels")
        self.assertEqual(run.numbers("first")[4], 3)
        self.assertIn(f"Reader {NUMBER}: not on the list first: 2 of branches/*.", run.lines)
        self.assertEqual(reader._why(reader.Unlisted()), "not on the list")

    def test_a_shape_holds_nothing_of_the_projects(self):
        """THE GUARD: GitHub's own words, N, SHA and *, and the names of GitHub's own parameters, whatever is asked."""
        for path, accept, said in (("branches/alice-secret", reader.JSON, "branches/*"), ("branches/a/b?secret=1", reader.JSON, "branches/*?*"), ("contents/docs/SECRET.md?ref=alice", reader.JSON, "contents/*?ref"),
                                   ("contents/factory.yml?ref=" + SHA, reader.RAW, "contents/*?ref as written"), ("pulls/7", "application/vnd.github.diff", "pulls/N in another form"),
                                   ("actions/runs/7/jobs?per_page=100&filter=all", reader.JSON, "actions/runs/N/jobs?per_page&filter"), ("actions/workflows/alice.yml/runs?actor=alice", reader.JSON, "actions/workflows/*/runs?*"),
                                   ("issues?state=open&creator=alice&per_page=100", reader.JSON, "issues?state&creator&per_page"), ("collaborators/alice/permission", reader.RAW, "collaborators/* as written"),
                                   ("compare/alice...bob", reader.JSON, "compare/*"), (f"commits/{SHA}/pulls", reader.JSON, "commits/SHA/pulls"), ("alice/secret/SHOP", reader.JSON, "*"), ("", reader.JSON, "(the repository)"),
                                   ("pulls?alice", reader.JSON, "pulls?*"), (None, reader.JSON, "*"), ("x?" + "&".join(f"secret{n}=1" for n in range(40)), reader.JSON, "*?" + "&".join("*" * 12))):
            self.assertEqual(reader.shape(path, accept), said)
        words = kept.PATH_WORDS | reader.PARAMETERS | {"N", "SHA", "*"}
        self.assertNotIn("secret", words)
        self.assertEqual(reader.PARAMETERS, {"branch", "created", "creator", "direction", "event", "filter", "head", "labels", "page", "path", "per_page", "ref", "sha", "since", "sort", "state", "status"})

    def test_many_shapes_are_said_by_how_many_more(self):
        run = self.asking(*(f"{a}/{b}" for a in ("git", "tags", "rules", "releases") for b in ("labels", "merge", "refs", "heads")), "git/labels")
        said = [one.partition(": ")[2] for one in run.lines if "not on the list first" in one]
        self.assertEqual((len(said), said[0], said[-1]), (reader.SHAPES + 1, "not on the list first: 2 of git/labels.", "not on the list first: and 4 more shapes."))

    def test_every_line_with_a_shape_is_a_shape_and_nothing_else(self):
        """THE GUARD, of the lines a run has only where something was not on the list."""
        run = self.asking("contents/src/alice.py", "branches/bob", "issues?creator=carol&state=open")
        said = [one for one in run.lines if ": not on the list " in one]
        self.assertEqual(len(said), 12)
        for one in said:
            self.assertRegex(one, rf"\AReader {NUMBER}: not on the list (?:first|again, same pass|again, another pass|as a page does): \d+ of [A-Za-z_*()/&?,-]+(?: as written| in another form)?\.\Z")
        for never in ("alice", "bob", "carol", "src", "shop"):
            self.assertNotIn(never, "\n".join(run.lines))

    def test_refused_at_the_last_check_it_still_ends_everything(self):
        """Where the pass is put on, a question off the list is a fault of ours, and no reading goes on past it."""
        with mock.patch.object(reader, "question", lambda path, accept=reader.JSON, real=reader.question: None if path.startswith("issues/comments/") and sys._getframe(1).f_code.co_name == "__call__" else real(path, accept)):
            run = Run()
        self.assertEqual((run.said, run.lines[-1]), ("stopped", f"Reader {NUMBER}: stopped, not on the list."))


class Batching(Wire):
    """A project whose line releases in batches: the made-up busy project, and test_batch_start's three merges since the last release."""
    RULES = tbs.LINED + "    batch: {}\n"

    def __init__(self, rules=RULES, branch="main", **more):
        super().__init__(**more)
        self.github.busy = Batched(self.github.busy, rules, branch)


class Batched:
    def __init__(self, busy, rules, branch):
        self.busy, self.rules, self.branch, self.hub = busy, rules, branch, tbs.WaitHub(rules)
        for run in self.hub.runs:
            run["head_branch"] = branch

    def answer(self, path):
        if path in ("contents/factory.yml", f"contents/factory.yml?ref={HEAD}"):
            return self.rules.encode()
        if path == "branches/" + self.branch:
            return {"name": self.branch, "commit": {"sha": HEAD}}
        if path.startswith("branches/") or "?ref=" in path:
            return None
        if path.startswith("actions/workflows/deploy.yml/runs?"):
            return {"workflow_runs": self.hub.runs}
        if path.startswith("actions/runs/77/jobs?"):
            return {"jobs": [{"id": n, "status": "completed", "run_attempt": 1, **job} for n, job in enumerate(self.hub.jobs[77], 1)]}
        if path in self.hub.compares:
            return self.hub.compares[path]
        if path.startswith("issues?state=open&creator="):
            return []
        return self.busy.answer(path)


class HowABatchStands(unittest.TestCase):
    """What the first real run met (1 January 2027): how a batch stands begins at the releasing branch's tip (waiting.report)."""
    EVERY = ("first", "again, same pass", "again, another pass", "as a page does")

    def run_it(self, wire):
        reports, real = [], reader.status.gather
        with mock.patch.object(reader.status, "gather", lambda *a, **k: reports.append(real(*a, **k)) or reports[-1]):
            run = Run(wire)
        return run, [next(line for line in one["lines"] if line["line"] == "api")["batch"] for one in reports]

    def test_it_is_read_whole_each_time_and_nothing_is_missing(self):
        run, batches = self.run_it(Batching())
        self.assertEqual((run.said, run.wire.github.unknown, run.wire.github.wrote), ("done", [], []))
        self.assertEqual([run.numbers(what)[3:5] for what in self.EVERY], [[0, 0]] * 4)
        self.assertEqual([(one.get("waiting"), [c["number"] for c in one.get("changes") or []], one.get("error")) for one in batches], [(2, [12, 14], None)] * 5)      # (and when it is drawn again)
        asked = [url.split(mb.SHOP + "/", 1)[1] for _, url, *_ in run.wire.sent]
        self.assertEqual({path for path in asked if "branches/" in path or "?ref=" in path or "creator=" in path},
                         {"branches/main", "contents/factory.yml?ref=" + HEAD, "issues?state=open&creator=github-actions%5Bbot%5D&per_page=100&page=1"})
        self.assertIn(f"compare/{LAST}...{HEAD}", asked)
        self.assertIn(f"compare/{LAST}...{C1}", asked)

    def test_the_branch_is_the_one_the_factory_file_names(self):
        run, batches = self.run_it(Batching(Batching.RULES.replace("branch: main", "branch: release-1.x"), "release-1.x"))
        self.assertEqual((run.said, [run.numbers(what)[4] for what in self.EVERY], [one.get("waiting") for one in batches]), ("done", [0] * 4, [2] * 5))

    def test_a_branch_with_a_slash_is_not_asked_and_the_rest_is_read(self):
        run, batches = self.run_it(Batching(Batching.RULES.replace("branch: main", "branch: release/one"), "release/one"))
        self.assertEqual((run.said, [run.numbers(what)[4] for what in self.EVERY]), ("done", [1] * 4))
        self.assertIn(f"Reader {NUMBER}: not on the list first: 1 of branches/*.", run.lines)
        self.assertEqual([url for _, url, *_ in run.wire.sent if "/branches/" in url], [])
        self.assertTrue(all(one.get("error") for one in batches))

    def hub(self, branch="main"):
        wire = Batching()
        hub = reader.Hub(mb.SHOP, reader.Way(reader.Pass(ONE, int(time.time()) + 3000, mb.SHOP), time.monotonic() + 60, time.monotonic, wire))
        hub.branch = branch
        return wire, hub

    def refused(self, hub, path, accept=reader.JSON):
        with self.assertRaises(reader.Unlisted, msg=path):
            hub._request("GET", path, accept=accept)

    def test_no_other_branch_and_none_before_the_factory_file_is_read(self):
        """THE GUARD: a shape allows any plain branch name; the hub allows one."""
        wire, hub = self.hub(None)
        self.refused(hub, "branches/main")
        self.refused(hub, "branches/None")
        hub.branch = "main"
        for path in ("branches/change-100", "branches/mai", "branches/mainx", "branches/Main"):
            self.refused(hub, path)
        self.assertEqual(wire.sent, [])
        self.assertEqual(hub.get("branches/main")["commit"]["sha"], HEAD)

    def test_the_factory_file_at_a_commit_only_at_the_tip_github_named_in_this_reading(self):
        """THE GUARD: never at a change's own head, though GitHub named that too."""
        wire, hub = self.hub()
        at_tip = "contents/factory.yml?ref=" + HEAD
        self.refused(hub, at_tip, reader.RAW)
        head = hub.get("pulls/100")["head"]["sha"]
        self.refused(hub, "contents/factory.yml?ref=" + head, reader.RAW)
        hub.get("branches/main")
        self.refused(hub, "contents/factory.yml?ref=" + head, reader.RAW)
        self.assertEqual(hub._request("GET", at_tip, accept=reader.RAW).decode(), Batching.RULES)
        self.assertEqual(sum("?ref=" in url for _, url, *_ in wire.sent), 1)
        _, other = self.hub()                            # the next reading has heard of none
        self.refused(other, at_tip, reader.RAW)

    def test_only_the_branchs_own_answer_names_its_tip(self):
        """A change's answer shaped like a branch's names none."""
        wire, hub = self.hub()
        real = wire.github.busy.answer
        wire.github.busy.answer = lambda path: {"commit": {"sha": HEAD}} if path == "pulls/100" else real(path)
        self.assertEqual(hub.get("pulls/100")["commit"]["sha"], HEAD)
        self.refused(hub, "contents/factory.yml?ref=" + HEAD, reader.RAW)

    def test_a_tip_that_is_not_a_commit_lets_nothing_in(self):
        for said in ({"commit": {"sha": "main"}}, {"commit": {"sha": SHA + "\n"}}, {"commit": {"sha": 7}}, {"commit": None}, {"commit": "x"}, [], None, "x"):
            _, hub = self.hub()
            hub._tip(json.dumps(said).encode())
            self.assertEqual(hub.tips, frozenset(), said)
        hub._tip(b"not json")
        self.assertEqual(hub.tips, frozenset())


class TheOffice(unittest.TestCase):
    GOOD = {"read": "given", "token": ONE, "expires": 1_000_000 + 3600, "name": mb.SHOP}

    def ask(self, body, status=200, headers=(), function="factory-hosted-example-reads"):
        sent = []

        def opener(req, timeout):
            sent.append((req, timeout))
            resp = io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
            found = mock.MagicMock(status=status, headers=dict(headers), read=resp.read)
            found.__enter__.return_value = found
            found.__exit__.return_value = False
            return found
        return reader.Office(function, "eu-west-2", access=lambda: dict(made_up_aws.ACCESS), opener=opener, wall=lambda: 1_000_000), sent

    def test_one_signed_call_with_a_number_and_nothing_else(self):
        office, sent = self.ask(self.GOOD)
        given = office(NUMBER)
        self.assertEqual(tuple(given), (ONE, 1_003_600, mb.SHOP))
        (req, timeout), = sent
        self.assertEqual((req.get_method(), req.full_url, json.loads(req.data), timeout),
                         ("POST", "https://lambda.eu-west-2.amazonaws.com/2015-03-31/functions/factory-hosted-example-reads/invocations", {"read": NUMBER}, reader.OFFICE_SECONDS))
        self.assertEqual(req.get_header("X-amz-invocation-type"), "RequestResponse")
        self.assertIn("/eu-west-2/lambda/aws4_request", req.get_header("Authorization"))
        self.assertIs(reader.Office.__init__.__defaults__[1], reader.signin.straight)
        for shown in (repr(given), str(given), f"{given}", repr(office), repr(reader.Way(given, 0, None, Wire()))):
            self.assertNotIn(ONE, shown)

    def test_a_no_is_its_word_and_anything_else_is_unavailable(self):
        for word in reader.NOES:
            with self.assertRaises(reader.NoPass) as caught:
                self.ask({"read": word})[0](NUMBER)
            self.assertEqual(str(caught.exception), word)
        good = self.GOOD
        bad = [{"read": "a word of its own " + ONE}, {"read": "refused", "why": ONE}, {}, [], None, b"not json " + ONE.encode(), json.dumps(good).encode() + b" " * reader.LARGEST, {**good, "more": 1},
               {**good, "token": "gho_" + "a" * 36}, {**good, "token": ONE + "\r\nX: y"}, {**good, "token": None}, {**good, "expires": "soon"}, {**good, "expires": True}, {**good, "expires": 1_000_000},
               {**good, "expires": 1_000_000 + 7200}, {**good, "name": "example"}, {**good, "name": "example/.."}, {**good, "name": "example/shop/../other"}, {**good, "name": "example/shop?x"},
               {k: v for k, v in good.items() if k != "expires"}]
        for body in bad:
            with self.assertRaises(reader.NoPass) as caught:
                self.ask(body)[0](NUMBER)
            self.assertEqual((str(caught.exception), caught.exception.__cause__), ("unavailable", None))
            self.assertTrue(caught.exception.__suppress_context__ or caught.exception.__context__ is None)
        for more in ({"status": 202}, {"headers": {"X-Amz-Function-Error": "Unhandled"}}):
            with self.assertRaises(reader.NoPass):
                self.ask(good, **more)[0](NUMBER)

    def test_only_a_read_office_is_named(self):
        for name in ("", None, "factory-hosted-example-passes", "factory-hosted-example", "x/../y-reads", "arn:aws:lambda:eu-west-2:0:function:x-reads", "factory-hosted-example-reads\n"):
            with self.assertRaises(ValueError):
                self.ask(self.GOOD, function=name)


class TheHandler(unittest.TestCase):
    def call(self, event, **env):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"AWS_REGION": "eu-west-2", "FACTORY_READ_OFFICE": "x-example-reads", **env}), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            said = reader.handler(event, None)
        return said, out.getvalue() + err.getvalue()

    def test_a_number_and_nothing_else(self):
        with mock.patch.object(reader, "Reader", side_effect=AssertionError("read")):
            for event in (None, {}, [], NUMBER, {"read": str(NUMBER)}, {"read": True}, {"read": 0}, {"read": -1}, {"read": 1.0}, {"read": 10 ** 19}, {"read": None},
                          {"read": NUMBER, "name": "example/shop"}, {"read": NUMBER, "days": 90}, {"Read": NUMBER}, {"detail": {"read": NUMBER}}):
                self.assertEqual(self.call(event), ({"reader": "refused"}, "Reader: refused.\n"), event)

    def test_its_answer_is_a_fixed_word_whatever_happens(self):
        for side in (None, RuntimeError(ONE)):
            with mock.patch.object(reader.Reader, "__call__", return_value="done", side_effect=side):
                self.assertEqual(self.call({"read": NUMBER}), ({"reader": "stopped" if side else "done"}, ""))
        for env in ({"FACTORY_READ_OFFICE": ""}, {"AWS_REGION": "x.example"}):
            self.assertEqual(self.call({"read": NUMBER}, **env), ({"reader": "stopped"}, "Reader: stopped, its settings.\n"))

    def test_what_it_calls_prints_nothing_into_the_log(self):
        real = reader.status.gather

        def loud(*a, **k):
            print("a title")
            print("a title", file=sys.stderr)
            return real(*a, **k)
        wire = Wire()
        with mock.patch.object(reader, "Office", return_value=passes()), mock.patch.object(reader, "Straight", lambda: wire), mock.patch.object(reader.status, "gather", loud):
            said, log = self.call({"read": NUMBER})
        self.assertEqual(said, {"reader": "done"})
        self.assertIn(f"Reader {NUMBER}: began.", log)
        self.assertNotIn("title", log)


class TheLog(unittest.TestCase):
    def test_numbers_and_fixed_words(self):
        """THE GUARD: every line of a whole run is one of these shapes, and nothing GitHub said is in any."""
        n, what = r"\d+(?:\.\d+)?", r"(?:first|again, same pass|again, another pass|as a page does)"
        words = "|".join(re.escape(word) for word, _ in reader.QUESTIONS)
        shapes = [r"began", rf"a pass in {n} s", rf"reading {what}: (?:whole|cut short), {n} s, processor {n} s, {n} s to what was held",
                  rf"questions {what}: {n} asked, {n} charged, {n} free, {n} failed, {n} s added up, {n} characters, {n} not on the list, {n} wanted graphql",
                  rf"connections {what}: {n} opened, {n} s added up", rf"kind {what}: (?:{words}) {n} asked, {n} charged, {n} free, {n} failed, {n} s, {n} characters",
                  rf"allowance {what}: {n} of {n} left", r"author access: (?:answered|not understood|nobody to ask about|github said \d+)",
                  rf"the reading: {n} characters, written in {n} s, opened in {n} s", rf"the copy: {n} characters, opened in {n} s", rf"drawn again: {n} s", r"done: nothing was kept"]
        run = Run()
        for line in run.lines:
            self.assertRegex(line, rf"\AReader {NUMBER}: (?:{'|'.join(shapes)})\.\Z")
        text = "\n".join(run.lines)
        for never in ("example", "shop", "alice", "bob", "carol", "ghs_", "http", "Change 1", "deploy", "cafe"):
            self.assertNotIn(never, text)

    def test_nothing_else_writes_and_nothing_is_kept(self):
        tree = ast.parse(SOURCE)
        prints = [ast.unparse(one) for one in ast.walk(tree) if isinstance(one, ast.Call) and getattr(one.func, "id", "") == "print"]
        self.assertEqual(sorted(prints), ["print('Reader: refused.', file=sys.stderr, flush=True)", "print('Reader: stopped, its settings.', file=sys.stderr, flush=True)",
                                          "print(line, file=out, flush=True)"])
        calls = {getattr(one.func, "attr", getattr(one.func, "id", "")) for one in ast.walk(tree) if isinstance(one, ast.Call)}
        self.assertEqual(calls & {"open", "write", "write_text", "put", "put_if", "put_new", "named", "Copies", "store_for", "keeper", "system", "Popen", "run", "basicConfig", "getLogger", "print_exc"}, set())
        loaded = {name.name for one in ast.walk(tree) if isinstance(one, (ast.Import, ast.ImportFrom)) for name in one.names}
        self.assertEqual(loaded & {"store", "logging", "traceback", "subprocess", "shared", "app", "decide"}, set())


class WhereThePassGoes(unittest.TestCase):
    def test_on_the_wire_and_nowhere_else(self):
        seen, real = [], reader.status.gather
        with mock.patch.object(reader.status, "gather", lambda gh, *a, **k: seen.append(gh) or real(gh, *a, **k)):
            run = Run()
        self.assertEqual({h["Authorization"] for _, _, h, _, _ in run.wire.sent}, {"Bearer " + ONE, "Bearer " + TWO})
        for reading in seen:
            self.assertEqual(reading.hub.token, reader.STAND_IN)
            self.assertNotIn("ghs_", json.dumps([reading.hub.store.kept, reading.next_copy()], default=repr))
        self.assertNotIn("ghs_", "".join(run.lines))
        self.assertNotIn("ghs_", repr(vars(run.reader)))

    def test_the_source_reads_a_pass_in_one_place(self):
        self.assertEqual(len(re.findall(r"\._pass\.token", SOURCE)), 1)

    def test_nothing_else_loads_it(self):
        for path in [*(ROOT / "factory").rglob("*.py"), *(ROOT / "hosting").glob("*.py")]:
            if path.name != "reader.py":
                self.assertNotRegex(path.read_text(encoding="utf-8"), r"import[^\n]*\breader\b|factory\.reader import", path.name)


class ThePage(unittest.TestCase):
    """docs/READER.md, held to hosting/reader_settings.py."""

    def given(self, name):
        found = re.findall(rf"```json {re.escape(name)}\n(.*?)```", PAGE, re.S)
        self.assertEqual(len(found), 1, name)
        return json.loads(found[0])

    def test_its_role_has_the_name_the_read_office_lets_in(self):
        """The office's own policy names this role, whole, and nobody else (its repository has the same test): changed here alone, the reader is refused."""
        self.assertEqual(settings.role_name("FLOOR"), "factory-floor-FLOOR-reader-lambda")
        self.assertEqual(PAGE.count("aws iam create-role --role-name factory-floor-NAME-reader-lambda "), 1)
        self.assertIn("--role arn:aws:iam::ACCOUNT:role/factory-floor-NAME-reader-lambda ", PAGE)

    def test_the_policies_whole(self):
        policies = settings.policies("ACCOUNT", "REGION", "NAME", "OFFICE")
        self.assertEqual(list(policies), ["ask-the-read-office", "write-own-log"])
        for name, policy in policies.items():
            self.assertEqual(self.given(name), policy)
            self.assertIn(f"--role-name {settings.role_name('NAME')} --policy-name {name} --policy-document file://{name}.json", PAGE)
            self.assertIn(f"delete-role-policy --role-name {settings.role_name('NAME')} --policy-name {name}\n", PAGE)
        self.assertEqual(PAGE.count("aws iam put-role-policy"), 2)
        self.assertEqual(json.dumps(policies).count("*"), 1)       # the log's own streams
        self.assertEqual(self.given("trust")["Statement"], [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}])
        self.assertEqual(self.given("environment"), {"Variables": settings.environment("OFFICE")})

    def test_the_function(self):
        for said in (f"--function-name {settings.function_name('NAME')} ", f'{{"Command": ["{settings.HANDLER}"]}}', "--architectures arm64 ",
                     f"--memory-size {settings.MEMORY} --timeout {settings.TIMEOUT} ", f"--reserved-concurrent-executions {settings.COPIES}\n",
                     f"--maximum-retry-attempts {settings.RETRIES} --maximum-event-age-in-seconds {settings.EVENT_AGE}\n", f"--retention-in-days {settings.LOG_DAYS}\n"):
            self.assertIn(said, PAGE)
        module, name = settings.HANDLER.rsplit(".", 1)
        self.assertTrue(callable(getattr(sys.modules[module], name)))

    def test_every_word_it_may_stop_with_is_explained(self):
        for word in (*reader.NOES, "half the allowance", "time", "not on the list", "github not reached", "factory file", "a fault"):
            self.assertRegex(PAGE, rf"(?:`|stopped, ){re.escape(word)}`")


# Those that ask: `conditional` and `_request` are the reader's own; `get`, `pages`, `_conditional` and `_timed` come through them;
# `graphql`, `redirected`, `job_log`, `request_once`, `set_status` and `raw_file` are not there. The rest ask nothing.
INHERITED = {"_request", "get", "pages", "conditional", "_conditional", "_timed", "graphql", "redirected", "job_log", "request_once", "set_status", "raw_file",
             "_url", "_note", "low", "start_counting"}

if __name__ == "__main__":
    unittest.main()
