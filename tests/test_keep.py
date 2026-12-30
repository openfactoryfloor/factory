"""Somewhere for a hosted app to keep its history (factory/keep.py), and the history kept there (history.py)."""
import datetime
import io
import json
import pathlib
import sys
import tempfile
import threading
import time
import unittest
import urllib.error

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from factory import app, keep  # noqa: E402
import made_up_http as httperror
from factory import history as kept_history  # noqa: E402

SECRET = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"           # AWS's own published example, not anybody's key
ACCESS = {"id": "AKIAIOSFODNN7EXAMPLE", "secret": SECRET, "token": "", "until": None}
EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


class Signing(unittest.TestCase):
    def test_it_signs_as_aws_says_in_its_own_worked_example(self):
        # "Example: GET Object" from the S3 API reference (Signature Version 4, authorization header).
        sent = keep.sign("GET", "examplebucket.s3.amazonaws.com", "/test.txt", {"Range": "bytes=0-9"}, EMPTY, "us-east-1", ACCESS,
                         datetime.datetime(2013, 5, 24, tzinfo=datetime.timezone.utc))
        self.assertEqual(sent["Authorization"], "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request, "
                         "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41")

    def test_a_session_token_is_sent_and_signed(self):
        sent = keep.sign("GET", "b.s3.eu-west-2.amazonaws.com", "/k", {}, EMPTY, "eu-west-2", {**ACCESS, "token": "TOK"}, datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc))
        self.assertEqual(sent["x-amz-security-token"], "TOK")
        self.assertIn("x-amz-security-token", sent["Authorization"])


class Resp:
    def __init__(self, body=b""):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, most=-1):
        return self.body if most < 0 else self.body[:most]


class S3:
    """A bucket in memory. Remembers what it was asked."""

    def __init__(self):
        self.held, self.asked, self.fail = {}, [], None

    def __call__(self, req, timeout):
        self.asked.append((req.get_method(), req.full_url, dict(req.header_items())))
        if self.fail:
            raise httperror.HTTPError(req.full_url, self.fail, "no", {}, io.BytesIO(b"<Error>secret words from S3</Error>"))
        if req.get_method() == "PUT":
            self.held[req.full_url] = req.data
            return Resp()
        if req.full_url not in self.held:
            raise httperror.HTTPError(req.full_url, 404, "none", {}, io.BytesIO(b""))
        return Resp(self.held[req.full_url])


class Buckets(unittest.TestCase):
    def bucket(self, s3, **more):
        return keep.Bucket("floor-keep", "floors", "eu-west-2", access=lambda: {**ACCESS, "token": "TOK"}, opener=s3, **more)

    def test_what_is_kept_comes_back_and_nothing_kept_is_none(self):
        s3 = S3()
        b = self.bucket(s3)
        self.assertIsNone(b.load("example__shop.history.json"))
        b.save("example__shop.history.json", '{"a": "é"}')
        self.assertEqual(b.load("example__shop.history.json"), '{"a": "é"}')
        method, url, headers = s3.asked[1]
        self.assertEqual((method, url), ("PUT", "https://floor-keep.s3.eu-west-2.amazonaws.com/floors/example__shop.history.json"))
        self.assertTrue(headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/"))

    def test_a_refusal_is_said_without_the_access_or_s3s_words_in_it(self):
        s3 = S3()
        s3.fail = 403
        for work in (lambda b: b.load("x.json"), lambda b: b.save("x.json", "{}")):
            with self.assertRaises(keep.KeepError) as said:
                work(self.bucket(s3))
            for hidden in (SECRET, "TOK", "AKIA", "secret words"):
                self.assertNotIn(hidden, str(said.exception))
            self.assertIn("403", str(said.exception))

    def test_only_a_plain_name_is_kept_under(self):
        s3 = S3()
        for bad in ("../x", "a/b", "", "x?y", "x y"):
            with self.assertRaises(keep.KeepError):
                self.bucket(s3).save(bad, "{}")
        self.assertEqual(s3.asked, [])

    def test_access_about_to_lapse_is_asked_for_again(self):
        now, given = [datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)], []

        def access():
            given.append(1)
            return {**ACCESS, "until": now[0] + datetime.timedelta(hours=1)}
        b = keep.Bucket("floor-keep", "", "eu-west-2", access=access, opener=S3(), clock=lambda: now[0])
        b.save("x.json", "{}")
        b.save("x.json", "{}")
        self.assertEqual(len(given), 1)
        now[0] += datetime.timedelta(minutes=56)
        b.save("x.json", "{}")
        self.assertEqual(len(given), 2)


class ContainerAccess(unittest.TestCase):
    def test_it_is_read_from_the_environment_or_from_where_aws_hands_it_to_a_container(self):
        self.assertEqual(keep.container_access({"AWS_ACCESS_KEY_ID": "A", "AWS_SECRET_ACCESS_KEY": "S"}, opener=None)["id"], "A")
        asked = []

        def opener(req, timeout):
            asked.append((req.full_url, req.get_header("Authorization")))
            return Resp(json.dumps({"AccessKeyId": "A", "SecretAccessKey": "S", "Token": "T", "Expiration": "2026-01-01T01:00:00Z"}).encode())
        got = keep.container_access({"AWS_CONTAINER_CREDENTIALS_RELATIVE_URI": "/v2/credentials/abc", "AWS_CONTAINER_AUTHORIZATION_TOKEN": "auth"}, opener)
        self.assertEqual((got["id"], got["token"], got["until"].hour), ("A", "T", 1))
        self.assertEqual(asked, [("http://169.254.170.2/v2/credentials/abc", "auth")])

    def test_the_containers_authorisation_is_sent_nowhere_else(self):
        def opener(req, timeout):
            raise AssertionError("asked " + req.full_url)
        for where in ("http://evil.example.com/creds", "https://169.254.170.2/x", "http://169.254.169.254/latest", "http://169.254.170.2.evil.example.com/x", ""):
            with self.assertRaises(keep.KeepError):
                keep.container_access({"AWS_CONTAINER_CREDENTIALS_FULL_URI": where, "AWS_CONTAINER_AUTHORIZATION_TOKEN": "auth"}, opener)

    def test_a_bad_answer_is_said_without_repeating_it(self):
        with self.assertRaises(keep.KeepError) as said:
            keep.container_access({"AWS_CONTAINER_CREDENTIALS_RELATIVE_URI": "/x"}, lambda req, timeout: Resp(b'{"SecretAccessKey": "' + SECRET.encode() + b'"}'))
        self.assertNotIn(SECRET, str(said.exception))


class Where(unittest.TestCase):
    def test_keep_takes_a_whole_directory_or_a_bucket_with_its_region(self):
        self.assertIsInstance(keep.keeper("/var/factory", {}), keep.Files)
        b = keep.keeper("s3://floor-keep/floors/a", {"AWS_REGION": "eu-west-2"})
        self.assertEqual((b.bucket, b.prefix, b.region), ("floor-keep", "floors/a", "eu-west-2"))
        for bad, env in (("relative/dir", {}), ("s3://floor-keep", {}), ("s3://floor.keep/x", {"AWS_REGION": "eu-west-2"}), ("s3://Bad_Bucket/x", {"AWS_REGION": "eu-west-2"}), ("s3://floor-keep/a b", {"AWS_REGION": "eu-west-2"}),
                         ("s3://floor-keep/../x", {"AWS_REGION": "eu-west-2"}), ("s3://floor-keep/x", {"AWS_REGION": "evil.example.com/"})):
            with self.assertRaises(keep.KeepError, msg=bad):
                keep.keeper(bad, env)

    def test_files_are_the_owners_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = keep.Files(pathlib.Path(tmp) / "kept")
            self.assertIsNone(f.load("a.json"))
            f.save("a.json", "{}")
            self.assertEqual(f.load("a.json"), "{}")
            self.assertEqual((pathlib.Path(tmp) / "kept" / "a.json").stat().st_mode & 0o777, 0o600)


REPORT = {"as_of": "2026-01-16T12:00:00Z", "days": 7, "open": [], "closed": [], "lines": None,
          "accepted": [{"number": 9, "title": "Done", "url": "u", "item": None, "ended": "2026-01-14T09:30:00Z", "events": [{"type": "change.opened", "time": "2026-01-14T09:00:00Z"}]}]}


def event(number, kind, **more):
    """One of a change's events, as events.py writes them."""
    return {"spec": "factory.event/0.1", "id": f"e-{number}-{kind}", "factory": "example", "building": "example/shop", "line": None, "time": "2026-01-14T09:00:00Z",
            "recorded": "2026-01-16T12:00:00Z", "change": {"number": number, "commit": "a" * 40}, "type": kind, **more}


class Memory:
    def __init__(self):
        self.held, self.saves, self.fail, self.gate = {}, [], False, None

    def load(self, name):
        if self.fail:
            raise keep.KeepError("S3 refused to give back it (HTTP 403).")
        return self.held.get(name)

    def save(self, name, text):
        if self.gate:
            self.gate.wait(5)
        if self.fail:
            raise keep.KeepError("S3 refused to keep it (HTTP 403).")
        self.saves.append(text)
        self.held[name] = text


def settle(h):
    for _ in range(200):
        with h.lock:
            if not h.saving:
                return
        time.sleep(0.01)
    raise AssertionError("still saving")


class KeptHistory(unittest.TestCase):
    def test_a_new_run_begins_from_what_the_last_one_kept(self):
        mem, found = Memory(), app.history(REPORT)
        first = kept_history.History(keeper=mem, name="p.json")
        first.add(REPORT, found["steps"], found["changes"])
        first.save()
        settle(first)
        again = kept_history.History(keeper=mem, name="p.json")
        self.assertEqual((again.reading["as_of"], len(again.steps)), ("2026-01-16T12:00:00Z", len(first.steps)))

    def test_it_is_sent_only_when_it_has_changed_and_the_newest_wins(self):
        mem, found = Memory(), app.history(REPORT)
        h = kept_history.History(keeper=mem, name="p.json")
        h.add(REPORT, found["steps"], found["changes"])
        mem.gate = threading.Event()
        h.save()                                         # being sent, held up
        for n in range(3):                               # three more while it is: only the last is sent after
            h.note({"when": f"2026-01-16T12:0{n}:00Z", "request": 4, "step": "go_ahead"})
            h.save()
        mem.gate.set()
        settle(h)
        self.assertEqual(len(mem.saves), 2)
        self.assertEqual(sum(1 for s in json.loads(mem.saves[-1])["steps"].values() if s.get("step") == "go_ahead"), 3)
        h.save()                                         # nothing changed
        settle(h)
        self.assertEqual(len(mem.saves), 2)

    def test_what_goes_wrong_is_said_once_and_never_stops_anything(self):
        mem, said, found = Memory(), [], app.history(REPORT)
        mem.fail = True
        h = kept_history.History(keeper=mem, name="p.json", say=said.append)
        self.assertEqual((h.reading, len(said)), (None, 1))
        h.add(REPORT, found["steps"], found["changes"])
        for n in range(3):
            h.note({"when": f"2026-01-16T12:0{n}:00Z", "request": 4, "step": "go_ahead"})
            h.save()
            settle(h)
        self.assertEqual(len(said), 2)                   # once for reading back, once for keeping
        mem.fail = False
        h.save()                                         # nothing changed, but it was never kept: tried again
        settle(h)
        self.assertEqual(len(mem.saves), 1)

    def test_what_was_kept_is_not_trusted_to_be_well_made(self):
        deep = '{"format": 1, "steps": ' + "[" * 100000 + "]" * 100000 + "}"
        for text in ("not json", "[]", '{"format": 99}', '{"format": 1, "steps": 3}', deep, '{"format": 1, "waiting": [1], "changes": 4, "requests": "x", "since": 5}'):
            mem = Memory()
            mem.held["p.json"] = text
            h = kept_history.History(keeper=mem, name="p.json")
            self.assertEqual((h.steps, h.reading, h.waiting, h.changes, h.since), ({}, None, {}, {}, None), text[:40])

    def test_a_kept_reading_that_is_not_one_this_app_wrote_is_read_afresh_and_odd_entries_are_left_out(self):
        good = {"as_of": "2026-01-16T12:00:00Z", "open": [], "accepted": [{"number": 9, "events": []}], "closed": [], "lines": None}
        for reading, kept in ((good, True), ({**good, "accepted": {"number": 9}}, False), ({**good, "as_of": 5}, False), ({**good, "lines": "x"}, False), ({**good, "hoppers": []}, False),
                              ({**good, "open": [{"number": 9, "events": [event(9, "change.opened")]}]}, True), ("x", False)):
            mem = Memory()
            mem.held["p.json"] = json.dumps({"format": 1, "reading": reading, "waiting": {"4": "bugs", "x": "bugs", "5": 7}, "changes": {"9": {"title": "t"}, "y": {}, "8": 3}})
            h = kept_history.History(keeper=mem, name="p.json")
            self.assertEqual(h.reading is not None, kept, reading)
            self.assertEqual((h.waiting, h.changes), ({"4": "bugs"}, {"9": {"title": "t"}}))
            found = app.history(REPORT)
            h.add(REPORT, found["steps"], found["changes"])              # and a reading added to it goes through
            self.assertEqual(h.answer(REPORT)["to"], REPORT["as_of"])

    def test_what_is_ill_made_in_a_kept_reading_is_dropped_and_the_rest_is_kept(self):
        tested = event(7, "station.finished", station="testing", outcome="failed", reason={"code": "checks.failed"}, data={"factory": {"checks": {"failed": ["tests"], "passed": []}}})
        sound = [{"number": 9, "updated": "u9", "events": [event(9, "change.opened"), event(9, "change.merged")]}, {"number": 7, "updated": "u7", "events": [tested]}, {"number": 6}]
        odd = [3, {"number": "9"}, {"number": 1, "events": "x"}, {"number": 1, "events": ["x"]}, {"number": 1, "events": [{"type": 4}]},
               {"number": 1, "events": [{"type": "change.opened"}]},                                               # a type, and nothing else an event has
               {"number": 1, "events": [event(1, "change.opened"), {**event(1, "change.merged"), "time": 5}]},      # one bad event spoils the change, not the reading
               {"number": 1, "events": [{k: v for k, v in event(1, "action.cleared").items() if k != "change"}]},   # the spec lets it go without a change; a reading does not
               {"number": 1, "events": [{**event(1, "change.opened"), "change": {"number": 2}}]},                   # another change's event
               {"number": 1, "events": [{**event(1, "change.opened"), "actor": "somebody"}]},
               {"number": 1, "events": [{**event(1, "change.opened"), "data": {"factory": "x"}}]},
               {"number": 1, "events": [{**tested, "change": {"number": 1}, "data": {"factory": {"checks": {}}}}]},        # a checks event that does not say what failed
               {"number": 1, "events": [{**tested, "change": {"number": 1}, "data": {"factory": {"checks": {"failed": 3}}}}]},
               {"number": 1, "events": [{**event(1, "station.entered", station="testing"), "data": {"factory": {"checks": {"failed": []}}}}]}]      # a checks event with no outcome
        for bad in odd:
            mem = Memory()
            reading = {"as_of": "2026-01-16T12:00:00Z", "rules": "abc", "open": [bad, sound[2]], "accepted": [sound[0], bad], "closed": [bad, sound[1]], "lines": [{"line": "api"}],
                       "hoppers": {"hoppers": [{"id": "bugs", "waiting": []}], "bin": {"items": [{"number": 4}]}}}
            mem.held["p.json"] = json.dumps({"format": 1, "reading": reading})
            h = kept_history.History(keeper=mem, name="p.json")
            self.assertEqual((h.reading["open"], h.reading["accepted"], h.reading["closed"]), ([sound[2]], [sound[0]], [sound[1]]), bad)
            self.assertEqual((h.reading["lines"], h.reading["hoppers"], h.reading["rules"]), (reading["lines"], reading["hoppers"], "abc"))
            # What a reading remembers of ended changes begins from it: only the sound ones, so the next reading goes through.
            projects = app.Projects({"example/shop": "t"}, hub=lambda n, t: object(), histories=lambda n: h)
            self.assertEqual(sorted(k for k in projects._settled("example/shop") if k != "rules"), [7, 9])
        for part, value in (("lines", [3]), ("hoppers", {"bin": "x"}), ("hoppers", {"bin": {"items": [4]}}), ("hoppers", {"hoppers": "x"}), ("hoppers", {"hoppers": [{"waiting": [5]}]})):
            mem = Memory()
            mem.held["p.json"] = json.dumps({"format": 1, "reading": {"as_of": "2026-01-16T12:00:00Z", "open": [], "accepted": [sound[0]], "closed": [], "lines": None, part: value}})
            h = kept_history.History(keeper=mem, name="p.json")
            self.assertEqual((h.reading[part], h.reading["accepted"]), (None, [sound[0]]), value)

    def test_a_reading_goes_through_after_a_kept_one_whose_ended_change_carried_what_is_not_an_event(self):
        # The fault this guards: a kept ended change, settled, whose event has a type and no change. Remembered as
        # it was, every reading failed on it for good (status.gather works from remembered events again each time).
        from factory import status
        spoiled = {"number": 9, "updated": "2026-01-14T09:30:00Z", "events": [{"type": "station.finished", "time": "2026-01-14T09:10:00Z", "station": "qa", "outcome": "skipped"}]}
        mem = Memory()
        mem.held["p.json"] = json.dumps({"format": 1, "reading": {"as_of": "2026-01-16T12:00:00Z", "open": [], "accepted": [spoiled], "closed": [], "lines": None}})
        h = kept_history.History(keeper=mem, name="p.json")
        projects = app.Projects({"example/shop": "t"}, hub=lambda n, t: object(), histories=lambda n: h)
        remembered = projects._settled("example/shop")
        self.assertEqual(remembered, {})

        class Hub:
            repo = "example/shop"

            def get(self, path):
                if path.startswith("pulls?state=closed"):
                    return [{"number": 9, "merged_at": "2026-01-14T09:30:00Z", "closed_at": "2026-01-14T09:30:00Z", "updated_at": "2026-01-14T09:30:00Z", "created_at": "2026-01-14T09:00:00Z",
                             "head": {"sha": "a" * 40}, "base": {"ref": "main"}}]
                return []
        cfg, now = {"raw": {"spec": "factory/0.1"}, "review": None, "risk": []}, datetime.datetime(2026, 1, 16, 12, 5, tzinfo=datetime.timezone.utc)
        real, status.read_changes = status.read_changes, lambda gh, cfg, numbers, context, stamp, **_: {n: [] for n in numbers}
        try:
            # As it was kept (what loading used to let through), the reading fails, and would again every time:
            held = {9: ("2026-01-14T09:30:00Z", spoiled["events"], "2026-01-16T12:00:00Z", {"builder": 0, "others": 1, "whole": True}), "rules": status.hashlib.sha256(json.dumps(cfg["raw"], sort_keys=True, default=str).encode()).hexdigest()}
            with self.assertRaises(KeyError):
                status.gather(Hub(), cfg, 7, now, keep_events=True, remembered=held)
            self.assertIn(9, held)
            # As it is loaded now, the change is read again and the reading goes through.
            report = status.gather(Hub(), cfg, 7, now, keep_events=True, remembered=remembered)
            self.assertEqual([c["number"] for c in report["accepted"]], [9])
        finally:
            status.read_changes = real


class Starting(unittest.TestCase):
    def test_keep_goes_only_with_hosted_and_says_what_is_wrong_with_where(self):
        import contextlib
        import os
        from unittest import mock
        for argv, words in ((["--repo", "example/shop", "--keep", "/tmp/x"], "--keep goes with --hosted"),
                            (["--repo", "example/shop", "--hosted", "https://floor.example.com", "--sign-in", "Iv1.abcdef0123456789", "--keep", "s3://floor-keep/x"], "AWS_REGION"),
                            (["--repo", "example/shop", "--hosted", "https://floor.example.com", "--sign-in", "Iv1.abcdef0123456789", "--keep", "here"], "whole path")):
            err = io.StringIO()
            with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "x" * 20}, clear=True), contextlib.redirect_stderr(err):
                self.assertEqual(app.main(argv), 2, argv)
            self.assertIn(words, err.getvalue())

    def test_the_room_is_given_the_kept_history(self):
        mem = Memory()
        h = kept_history.History(keeper=mem, name="p.json")
        self.assertEqual((h.answer(REPORT)["kept"], kept_history.History().answer(REPORT)["kept"]), (True, False))
        self.assertIs(app.SignIns("Iv1.client", "example/shop", let_in="write", history=h).room.history, h)


if __name__ == "__main__":
    unittest.main()
