"""Asking GitHub without paying twice: answers are kept with their tags, and a "not modified" costs nothing."""
import io
import json
import pathlib
import tempfile
import time
import unittest
import urllib.error

from factory import app, kept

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
            raise urllib.error.HTTPError(req.full_url, 304, "Not Modified", {**headers, "x-ratelimit-remaining": str(self.remaining)}, io.BytesIO(b""))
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
            raise urllib.error.HTTPError(req.full_url, 403, "rate limit", {**LIMITS, "x-ratelimit-remaining": "0"}, io.BytesIO(b""))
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
