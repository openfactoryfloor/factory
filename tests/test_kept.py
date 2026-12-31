"""Asking GitHub without paying twice: answers are kept with their tags, and a "not modified" costs nothing."""
import contextlib
import io
import os
import json
import pathlib
import tempfile
import time
import unittest
import urllib.error
from unittest import mock

from factory import app, kept
import made_up_http as httperror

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


class GitHubSide:
    """What GitHub would do: an answer with a tag, and "not modified" when the tag sent back still matches."""

    def __init__(self, remaining=4000):
        self.things, self.remaining, self.seen = {}, remaining, []

    def __call__(self, req, timeout=None):
        path = req.full_url.split("/repos/example/shop/")[1]
        self.seen.append((path, req.get_header("If-none-match")))
        body, tag = self.things[path]
        headers = {**LIMITS, "ETag": tag}
        if req.get_header("If-none-match") == tag:
            raise httperror.HTTPError(req.full_url, 304, "Not Modified", {**headers, "x-ratelimit-remaining": str(self.remaining)}, io.BytesIO(b""))
        self.remaining -= 1
        return Answer(body, {**headers, "x-ratelimit-remaining": str(self.remaining)})


class Kept(unittest.TestCase):
    def test_the_second_asking_is_free_and_a_changed_answer_is_paid_for_once(self):
        side = GitHubSide()
        side.things["pulls/1"] = (b'{"title": "one"}', '"a"')
        gh = kept.KeptHub("example/shop", "t", opener=side)
        self.assertEqual(gh.get("pulls/1"), {"title": "one"})
        self.assertEqual(gh.get("pulls/1"), {"title": "one"})
        self.assertEqual((gh.counts, side.remaining), ({"asked": 2, "free": 1, "paid": 1}, 3999))
        self.assertEqual(side.seen, [("pulls/1", None), ("pulls/1", '"a"')])
        side.things["pulls/1"] = (b'{"title": "two"}', '"b"')
        self.assertEqual(gh.get("pulls/1"), {"title": "two"})
        self.assertEqual(gh.get("pulls/1"), {"title": "two"})
        self.assertEqual((gh.counts["paid"], gh.allowance["remaining"]), (2, 3998))
        gh.start_counting()
        self.assertEqual(gh.counts, {"asked": 0, "free": 0, "paid": 0})

    def test_each_request_is_counted_under_its_kind_with_nothing_of_the_project_named(self):
        # (0.143.0) slice 0 of the freshness plan: what a reading is made of, when FACTORY_MEASURE_READINGS=1
        self.enterContext(mock.patch.dict(os.environ, {kept.MEASURE: "1"}))
        sha = "0123456789abcdef0123456789abcdef01234567"
        seen = set()

        def github(req, timeout=None):                                           # any path: a tag, and "not modified" the second time
            headers = {**LIMITS, "ETag": '"t"', "x-ratelimit-remaining": "4000"}
            if req.full_url in seen and req.get_header("If-none-match") == '"t"':
                raise urllib.error.HTTPError(req.full_url, 304, "Not Modified", headers, io.BytesIO(b""))
            seen.add(req.full_url)
            return Answer(b"{}", headers)
        gh = kept.KeptHub("example/shop", "t", opener=github)
        for path in ("pulls/12/commits?per_page=100", "pulls/13/commits?per_page=100", f"commits/{sha}/status", "contents/secret-plan/notes.md?ref=hidden-branch", ""):
            gh.get(path)
        gh.get("pulls/12/commits?per_page=100")                                 # asked again: not modified, free
        self.assertEqual(gh.kinds, {"pulls/N/commits": [2, 1], "commits/SHA/status": [1, 0], "contents/*": [1, 0], "(the repository)": [1, 0]})
        for private in ("secret", "notes", "hidden", "12", sha):
            self.assertNotIn(private, " ".join(gh.kinds))
        gh.start_counting()
        self.assertEqual(gh.kinds, {})

    def test_after_contents_branches_and_a_ref_everything_is_one_star_whatever_words_it_holds(self):
        for path, kind in (("contents/pulls/12/commits/runs.md?ref=x", "contents/*"), ("contents/a", "contents/*"), ("branches/main/protection", "branches/*"),
                           ("branches/issues/pulls/actions/runs", "branches/*"), ("git/ref/heads/pulls/commits", "git/ref/*"), ("git/ref/tags/v1", "git/ref/*"),
                           ("contents", "contents"), ("collaborators/issues/permission", "collaborators/*"), ("git/trees/" + "a" * 40, "git/trees/SHA"), ("pulls/12/commits", "pulls/N/commits")):
            with self.subTest(path=path):
                self.assertEqual(kept.path_kind(path), kind)

    def test_the_log_line_is_off_unless_the_setting_is_exactly_1(self):
        def github(req, timeout=None):
            return Answer(b"{}", {**LIMITS, "x-ratelimit-remaining": "4000"})
        for value, on in ((None, False), ("1", True), ("0", False), ("true", False), ("yes", False), (" 1", False), ("1 ", False), ("", False), ("on", False)):
            with self.subTest(value=value):
                env = {k: v for k, v in os.environ.items() if k != kept.MEASURE}
                if value is not None:
                    env[kept.MEASURE] = value
                err = io.StringIO()
                with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stderr(err):
                    floor = app.Projects({"example/shop": "t"}, hub=lambda name, token: kept.KeptHub(name, token, kept.Store(), opener=github))
                    gh = floor.hubs["example/shop"]
                    said = floor._ask("example/shop", "report", lambda: {"read": gh.get("pulls/12/commits")})      # a reading, as the server makes one
                self.assertEqual(said["read"], {})
                self.assertEqual(gh.counts, {"asked": 1, "free": 0, "paid": 1})       # counted as before, either way
                self.assertEqual(gh.kinds, {"pulls/N/commits": [1, 0]} if on else None)
                self.assertEqual(bool(err.getvalue()), on)

    def test_a_readings_log_line_says_what_it_was_made_of_charged_first(self):
        gh = kept.KeptHub("example/shop", "t", opener=None)
        gh.counts, gh.kinds = {"asked": 6, "free": 2, "paid": 4}, {"issues": [1, 0], "pulls/N/commits": [3, 1], "actions/runs": [0, 1]}
        import contextlib
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            app.Projects.made_of(None, "example/shop", gh)
        self.assertEqual(err.getvalue(), "Reading of example/shop: 4 charged, 2 free (not modified), 6 asked; by kind, charged+free: "
                                         "pulls/N/commits 3+1, issues 1+0, actions/runs 0+1\n")

    def test_what_was_kept_survives_a_restart_in_a_file_only_its_owner_can_read(self):
        with tempfile.TemporaryDirectory() as home:
            path = pathlib.Path(home) / "factory" / "example__shop.json"
            side = GitHubSide()
            side.things["pulls/1"] = ('{"title": "café"}'.encode(), '"a"')
            first = kept.KeptHub("example/shop", "secret-token", kept.Store(path), opener=side)
            first.get("pulls/1")
            first.store.save()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("secret-token", path.read_text(encoding="utf-8"))
            again = kept.KeptHub("example/shop", "secret-token", kept.Store(path), opener=side)
            self.assertEqual(again.get("pulls/1"), {"title": "café"})
            self.assertEqual(again.counts, {"asked": 1, "free": 1, "paid": 0})
            path.write_text("not json")
            self.assertEqual(kept.Store(path).kept, {})                       # a cache: losing it loses nothing
            self.assertEqual(kept.store_for("example/shop", {"XDG_CACHE_HOME": home}).path, path)

    def test_nearly_used_up_it_asks_only_what_may_be_free_and_refuses_the_rest(self):
        side = GitHubSide(remaining=501)
        side.things["pulls/1"], side.things["pulls/2"] = (b"{}", '"a"'), (b"{}", '"b"')
        gh = kept.KeptHub("example/shop", "t", opener=side)
        gh.get("pulls/1")                                                     # 500 left: at the floor
        self.assertTrue(gh.low())
        self.assertEqual(gh.get("pulls/1"), {})                              # kept: asking again may be free, and is
        with self.assertRaises(kept.LowAllowance) as said:
            gh.get("pulls/2")                                                 # nothing kept: it would be paid for
        self.assertIn("500 of 5,000 requests left", str(said.exception))
        self.assertEqual(side.remaining, 500)

    def test_an_allowance_used_up_is_said_at_once_and_writes_go_straight_through(self):
        def refused(req, timeout=None):
            raise httperror.HTTPError(req.full_url, 403, "rate limit", {**LIMITS, "x-ratelimit-remaining": "0"}, io.BytesIO(b""))
        slept = []
        gh = kept.KeptHub("example/shop", "t", opener=refused, sleep=slept.append)
        with self.assertRaises(urllib.error.HTTPError):
            gh.get("pulls/1")
        self.assertEqual((slept, gh.allowance["remaining"]), ([], 0))        # no waiting and trying again

    def test_the_app_says_what_a_reading_cost_and_turns_a_low_allowance_into_a_plain_answer(self):
        class Low:
            counts, allowance, store = {"asked": 3, "free": 2, "paid": 1}, {"limit": 5000, "remaining": 400, "resets": 0}, kept.Store()

            def __init__(self, repo, token):
                pass

            def start_counting(self):
                pass

            def _request(self, *a, **k):
                raise kept.LowAllowance("GitHub's hourly allowance for your login is nearly used.")
        projects = app.Projects({"example/shop": "t"}, hub=Low)
        with self.assertRaises(app.CannotAnswer) as said:
            projects.describe("example/shop")
        self.assertIn("nearly used", str(said.exception))
        self.assertEqual(projects.cost("example/shop"), {"last_reading": {"asked": 3, "free": 2, "paid": 1}, "allowance": {"limit": 5000, "remaining": 400, "resets": 0}})
        json.dumps(projects.cost("example/shop"))


class Connections(unittest.TestCase):
    """The opener that keeps its connection open: one connection for a thread's questions, and urlopen's manners."""

    def setUp(self):
        import http.server
        import threading
        seen = self.seen = {"connections": 0, "requests": 0, "drop_next": False}

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                seen["connections"] += 1
                super().setup()

            def do_GET(self):                            # noqa: N802
                seen["requests"] += 1
                if seen["drop_next"]:
                    seen["drop_next"] = False
                    self.close_connection = True
                    self.connection.close()
                    return
                code = 304 if self.headers.get("If-None-Match") == '"t"' else 404 if self.path == "/gone" else 302 if self.path == "/moved" else 200
                body = b"" if code == 304 else json.dumps({"path": self.path}).encode()
                self.send_response(code)
                self.send_header("ETag", '"t"')
                if code == 302:
                    self.send_header("Location", "/there")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        if not getattr(self, "closed", False):
            self.server.shutdown()
            self.server.server_close()

    def ask(self, opener, path, **headers):
        import urllib.request
        with opener(urllib.request.Request(self.base + path, headers=headers), timeout=5) as resp:
            return json.loads(resp.read()), resp.headers.get("ETag")

    def test_a_threads_questions_go_down_one_connection(self):
        opener = kept.Keepalive()
        self.addCleanup(opener.close)
        for n in range(5):
            self.assertEqual(self.ask(opener, f"/a?n={n}"), ({"path": f"/a?n={n}"}, '"t"'))
        self.assertEqual((self.seen["connections"], self.seen["requests"]), (1, 5))

    def test_it_has_urlopens_manners(self):
        import urllib.error
        opener = kept.Keepalive()
        self.addCleanup(opener.close)
        for path, headers, code in (("/gone", {}, 404), ("/a", {"If-None-Match": '"t"'}, 304)):
            with self.assertRaises(urllib.error.HTTPError) as said:
                self.ask(opener, path, **headers)
            self.assertEqual((said.exception.code, said.exception.headers.get("ETag")), (code, '"t"'))
            said.exception.close()
        self.assertEqual(self.ask(opener, "/moved")[0], {"path": "/there"})      # a redirect is followed, as urlopen follows it
        self.assertEqual(self.ask(opener, "/after")[0], {"path": "/after"})      # and the kept connection still works

    def test_what_a_client_hands_on_has_nothing_left_open_and_refuses_a_read_after_close(self):
        import io
        import urllib.error
        from factory import review_gate
        real = urllib.error.HTTPError("u", 404, "Not Found", {"ETag": '"t"'}, io.BytesIO(b"{}"))
        handed = review_gate.quiet(real)
        self.assertIsInstance(handed, urllib.error.HTTPError)
        self.assertEqual((handed.code, handed.reason, handed.headers.get("ETag"), handed.read()), (404, "Not Found", '"t"', b"{}"))
        handed.close()
        with self.assertRaises(ValueError):
            handed.read()                                        # as urllib's own refuses once closed
        with self.assertRaises(ValueError):
            real.read()                                          # the real one was closed by quiet

    def test_a_kept_connection_waits_only_as_long_as_the_question_now_asked_may(self):
        opener = kept.Keepalive()
        self.addCleanup(opener.close)
        self.ask(opener, "/a")
        import urllib.request
        with opener(urllib.request.Request(self.base + "/b"), timeout=1.5) as resp:
            resp.read()
        conn = next(iter(opener.local.held.values()))
        self.assertEqual((conn.timeout, conn.sock.gettimeout(), self.seen["connections"]), (1.5, 1.5, 1))

    def test_a_connection_that_went_stale_is_replaced_and_the_question_asked_again(self):
        opener = kept.Keepalive()
        self.addCleanup(opener.close)
        self.ask(opener, "/a")
        self.seen["drop_next"] = True
        self.assertEqual(self.ask(opener, "/b")[0], {"path": "/b"})
        self.assertEqual(self.seen["connections"], 2)

    def test_a_host_that_cannot_be_reached_is_a_urlerror(self):
        import urllib.error
        import urllib.request
        self.server.shutdown()
        self.server.server_close()
        with self.assertRaises(urllib.error.URLError):
            kept.Keepalive()(urllib.request.Request(self.base + "/a"), timeout=2)
        self.closed = True

    def test_a_machine_behind_a_proxy_goes_the_ordinary_way(self):
        from unittest import mock
        import urllib.request
        opener = kept.Keepalive()
        self.addCleanup(opener.close)
        with mock.patch("urllib.request.getproxies", return_value={"http": "http://proxy.invalid:3128"}), mock.patch("urllib.request.proxy_bypass", return_value=False), \
                mock.patch("urllib.request.urlopen", return_value="the ordinary way") as ordinary:
            self.assertEqual(opener(urllib.request.Request(self.base + "/a"), timeout=5), "the ordinary way")
        self.assertEqual((ordinary.call_count, self.seen["requests"]), (1, 0))

    def test_the_kept_hub_reads_through_it(self):
        from factory import review_gate
        old, review_gate.API = review_gate.API, self.base
        try:
            opener = kept.Keepalive()
            self.addCleanup(opener.close)
            hub = kept.KeptHub("o/r", "tok", opener=opener)
            self.assertEqual(hub.get("x"), {"path": "/repos/o/r/x"})
            self.assertEqual(hub.get("x"), {"path": "/repos/o/r/x"})         # the second is "not modified", from what was kept
            self.assertEqual((hub.counts["asked"], hub.counts["free"], self.seen["connections"]), (2, 1, 1))
        finally:
            review_gate.API = old
