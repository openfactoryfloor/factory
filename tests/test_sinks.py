"""Sending events out (factory/sinks.py, `python -m factory.events send`). Nothing here reaches any network: the
sinks are a made-up transport, and the one real connection is to a server on this machine."""
import datetime
import hashlib
import hmac
import http.client
import http.server
import json
import pathlib
import tempfile
import threading
import time
import unittest
from unittest import mock

import yaml

from factory import config, events, keep, kept, sinks, status  # noqa: F401 - kept: imported before GitHub is replaced below
from test_events import A, RULES, FakeGitHub, pull, record, status as gate_status

ROOT = pathlib.Path(__file__).resolve().parents[1]
NOW = datetime.datetime(2026, 2, 1, tzinfo=datetime.timezone.utc)
ADDRESS = "https://events.example.com/factory?from=floor"
HIDDEN = "https://hooks.example.net/services/T000/B000/made-up-not-a-real-address"
KEY = "an-invented-signing-key-for-tests-only-0123"
OTHER_KEY = "another-invented-signing-key-for-tests-9876"


def merged_history():
    """One change, reviewed and merged: what `export` writes for it is what each sink must receive."""
    gh = FakeGitHub(prs=[pull(12, state="closed", merged_at="2026-01-15T13:00:00Z", closed_at="2026-01-15T13:00:00Z")],
                    statuses={A: [gate_status("2026-01-15T12:10:00Z", "failure", f"No independent review recorded for {A[:7]}", ident=1),
                                  gate_status("2026-01-15T12:40:00Z", "success", f"Review record for {A[:7]} by @carol", ident=2)]},
                    comments={12: [record(A, "pass", "2026-01-15T12:39:00Z", login="carol", ident=7)]})
    return gh


def rules(entries: str) -> dict:
    return config.parse(RULES + "events:\n" + entries)


class Receiver:
    """A made-up transport: what each address was sent, and how it answers (a code, or an exception to raise)."""

    def __init__(self, answers=None):
        self.got, self.answers = [], answers or {}

    def __call__(self, address, body, headers, timeout):
        self.got.append((address, body, dict(headers), timeout))
        answer = self.answers.get(address, 200)
        if callable(answer):
            answer = answer()
        if isinstance(answer, BaseException) or (isinstance(answer, type) and issubclass(answer, BaseException)):
            raise answer
        return answer

    def to(self, address):
        return [(json.loads(b), h) for a, b, h, _ in self.got if a == address]


class Place(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.place = keep.under(keep.Files(pathlib.Path(self.dir.name)), "example/shop")
        self.slept = []

    def send(self, gh, cfg, receiver, environ=None, now=NOW, **kw):
        return sinks.run(gh, cfg, self.place, environ or {}, now=now, post=receiver, sleep=self.slept.append, **kw)

    def kept_text(self):
        return (pathlib.Path(self.dir.name) / "example" / "shop" / sinks.EVENTS_SENT).read_text()


class NothingNamed(Place):
    def test_with_no_sink_nothing_is_read_sent_or_kept(self):
        gh, got = merged_history(), Receiver()
        code, said = self.send(gh, config.parse(RULES), got)
        self.assertEqual((code, gh.asked, got.got), (0, [], []))
        self.assertEqual(list(pathlib.Path(self.dir.name).rglob("*")), [])
        self.assertIn("names no sink", said[0])
        for empty in ("events: []\n", "events:\n"):
            self.assertFalse(sinks.named(config.parse(RULES + empty)))

    def test_the_status_report_reads_nothing_more_and_says_nothing_more(self):
        cfg = config.parse(RULES)
        self.assertFalse(sinks.named(cfg))
        self.assertEqual(status.sending_lines(None), [])


class OneSink(Place):
    def test_a_merged_change_reaches_the_sink_as_export_writes_it_with_its_id_and_a_signature(self):
        cfg = rules(f"  - sink: {ADDRESS}\n    sign_with: FACTORY_SINK_KEY\n")
        got = Receiver()
        code, said = self.send(merged_history(), cfg, got, {"FACTORY_SINK_KEY": KEY})
        self.assertEqual(code, 0)
        written = events.export(merged_history(), cfg, recorded="2026-02-01T00:00:00Z")
        self.assertEqual([t for t in ("change.opened", "change.merged") if t in [e["type"] for e in written]], ["change.opened", "change.merged"])
        self.assertTrue(any(e["type"] == "station.finished" and e["outcome"] == "pass" for e in written))
        sent = got.to(ADDRESS)
        self.assertEqual([event for event, _ in sent], written)          # the same events, in the same order, nothing added
        for (address, body, headers, timeout), event in zip(got.got, written):
            self.assertEqual(body, json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode())
            self.assertEqual(set(headers), {"Content-Type", "User-Agent", "X-Factory-Event-Id", "X-Factory-Signature-256"})
            self.assertEqual(headers["Content-Type"], "application/json")
            self.assertEqual(headers["X-Factory-Event-Id"], event["id"])
            # As a receiver checks it: the HMAC-SHA256 of the raw body, keyed with the shared key.
            expected = "sha256=" + hmac.new(KEY.encode(), body, hashlib.sha256).hexdigest()
            self.assertTrue(hmac.compare_digest(headers["X-Factory-Signature-256"], expected))
            self.assertFalse(hmac.compare_digest(headers["X-Factory-Signature-256"],
                                                 "sha256=" + hmac.new(OTHER_KEY.encode(), body, hashlib.sha256).hexdigest()))
            self.assertEqual(timeout, sinks.TIMEOUT)
        self.assertEqual(said[1:], [f"entry 1: {len(written)} events sent."])

    def test_no_title_and_nothing_but_the_event_is_sent(self):
        got = Receiver()
        self.send(merged_history(), rules(f"  - sink: {ADDRESS}\n"), got)
        for event, headers in got.to(ADDRESS):
            self.assertNotIn("Add a thing", json.dumps(event))           # the pull request's title
            self.assertNotIn("X-Factory-Signature-256", headers)
            self.assertEqual(events.problems(event), [])

    def test_the_worked_example_in_the_guide_is_right(self):
        doc = (ROOT / "docs/EVENTS.md").read_text(encoding="utf-8")
        start = doc.index("<!-- worked example -->")
        block = doc[start:doc.index("<!-- end of worked example -->")]
        key = block.split("key `", 1)[1].split("`", 1)[0]
        body = block.split("```json\n", 1)[1].split("\n```", 1)[0].encode()
        said = block.split("X-Factory-Signature-256: ", 1)[1].split("\n", 1)[0].strip()
        self.assertEqual(said, sinks.signature(key, body))
        self.assertEqual(events.problems(json.loads(body)), [])

    def test_run_again_over_the_same_history_nothing_is_sent_twice(self):
        cfg, got = rules(f"  - sink: {ADDRESS}\n"), Receiver()
        self.send(merged_history(), cfg, got)
        first = len(got.got)
        code, said = self.send(merged_history(), cfg, got, now=NOW + datetime.timedelta(hours=1))
        self.assertEqual((code, len(got.got)), (0, first))
        self.assertEqual(said, ["entry 1: 0 events sent."])

    def test_a_lost_memory_sends_again_and_says_so(self):
        cfg, got = rules(f"  - sink: {ADDRESS}\n"), Receiver()
        _, said = self.send(merged_history(), cfg, got)
        self.assertIn("No memory of what was sent was found", said[0])     # a first run is told the same way
        first = list(got.got)
        (pathlib.Path(self.dir.name) / "example" / "shop" / sinks.EVENTS_SENT).unlink()
        _, said = self.send(merged_history(), cfg, got, environ={"GITHUB_ACTIONS": "true"})
        self.assertEqual(got.got[len(first):], first)                     # the same events, the same ids: a receiver keeps one each
        self.assertIn("No memory of what was sent was found", said[0])
        self.assertIn("::warning title=factory-events::memory=missing at=2026-02-01T00:00:00Z", said)

    def test_an_unreadable_memory_is_a_lost_one_and_is_replaced(self):
        cfg, got = rules(f"  - sink: {ADDRESS}\n"), Receiver()
        self.send(merged_history(), cfg, got)
        path = pathlib.Path(self.dir.name) / "example" / "shop" / sinks.EVENTS_SENT
        for bad in ("not json", "[]", '{"format": 1, "sinks": {"x": {"since": "yesterday", "ids": {}}}}', '{"format": 2, "sinks": {}}'):
            path.write_text(bad)
            _, said = self.send(merged_history(), cfg, got)
            self.assertIn("could not be read", said[0], bad)
            self.assertTrue(sinks.Memory.well_made(json.loads(path.read_text())))

    def test_a_new_sink_beside_an_old_one_gets_the_look_back_and_the_old_one_nothing_new(self):
        got = Receiver()
        self.send(merged_history(), rules(f"  - sink: {ADDRESS}\n"), got)
        before = len(got.to(ADDRESS))
        self.send(merged_history(), rules(f"  - sink: {ADDRESS}\n  - sink_secret: FACTORY_SINK_OPS\n"), got, {"FACTORY_SINK_OPS": HIDDEN})
        self.assertEqual((len(got.to(ADDRESS)), len(got.to(HIDDEN))), (before, before))

    def test_only_sends_the_types_named(self):
        got = Receiver()
        self.send(merged_history(), rules(f"  - sink: {ADDRESS}\n    only: [change.merged, shipment.held]\n"), got)
        self.assertEqual([e["type"] for e, _ in got.to(ADDRESS)], ["change.merged"])

    def test_an_event_older_than_the_limit_is_not_sent_and_old_ids_are_forgotten(self):
        cfg, got = rules(f"  - sink: {ADDRESS}\n"), Receiver()
        later = NOW + datetime.timedelta(days=sinks.OLDEST_DAYS + 1)
        self.send(merged_history(), cfg, got, now=later)
        self.assertEqual(got.got, [])
        self.send(merged_history(), cfg, got)
        self.assertTrue(json.loads(self.kept_text())["sinks"][next(iter(json.loads(self.kept_text())["sinks"]))]["ids"])
        self.send(merged_history(), cfg, got, now=NOW + datetime.timedelta(days=sinks.KEPT_DAYS + 1))
        (sink,) = json.loads(self.kept_text())["sinks"].values()
        self.assertEqual(sink["ids"], {})

    def test_a_sink_no_longer_named_is_forgotten(self):
        got = Receiver()
        self.send(merged_history(), rules(f"  - sink: {ADDRESS}\n  - sink_secret: FACTORY_SINK_OPS\n"), got, {"FACTORY_SINK_OPS": HIDDEN})
        self.send(merged_history(), rules("  - sink_secret: FACTORY_SINK_OPS\n"), got, {"FACTORY_SINK_OPS": HIDDEN})
        self.assertEqual(list(json.loads(self.kept_text())["sinks"]), ["secret:FACTORY_SINK_OPS"])

    def test_only_so_many_go_in_one_run_and_the_rest_in_the_next(self):
        cfg, got = rules(f"  - sink: {ADDRESS}\n"), Receiver()
        total = len(events.export(merged_history(), cfg, recorded="2026-02-01T00:00:00Z"))
        with mock.patch.object(sinks, "PER_RUN", 2):
            _, said = self.send(merged_history(), cfg, got)
            self.assertEqual(said[-2:], [f"entry 1: 2 events sent, {total - 2} left for the next run.",
                                         f"At most 2 events go to one sink in one run; {total - 2} events left for the next run."])
            for _ in range(total):
                self.send(merged_history(), cfg, got)
        self.assertEqual(len(got.got), total)
        self.assertEqual(len({h["X-Factory-Event-Id"] for _, _, h, _ in got.got}), total)


class CutOff(Place):
    """A run that is stopped part-way, or that meets its time limit, keeps what it sent; the next run sends the rest."""

    def total(self, cfg):
        return len(events.export(merged_history(), cfg, recorded="2026-02-01T00:00:00Z"))

    def test_a_run_stopped_after_two_events_remembers_them_and_the_next_does_not_send_them_again(self):
        import os
        import signal
        cfg = rules(f"  - sink: {ADDRESS}\n  - sink_secret: FACTORY_SINK_OPS\n")
        environ = {"FACTORY_SINK_OPS": HIDDEN}
        for how in ("Stopped", "KeyboardInterrupt", "SIGTERM"):
            with self.subTest(how=how):
                self.setUp()
                got = Receiver()

                def post(address, body, headers, timeout, calls=[0]):
                    calls[0] += 1
                    if calls[0] == 3:
                        if how == "SIGTERM":
                            os.kill(os.getpid(), signal.SIGTERM)
                            time.sleep(1)                       # the signal arrives here, in the main thread
                        raise sinks.Stopped() if how == "Stopped" else KeyboardInterrupt()
                    return got(address, body, headers, timeout)
                with sinks.stop_on_signals():
                    code, said = self.send(merged_history(), cfg, post, environ)
                self.assertEqual(code, 1)
                self.assertIn("Stopped part-way", said[0])
                self.assertEqual(len(got.got), 2)
                kept_ids = json.loads(self.kept_text())["sinks"]
                self.assertEqual(sorted(len(v["ids"]) for v in kept_ids.values()), [2])
                first = [h["X-Factory-Event-Id"] for _, _, h, _ in got.got]
                code, said = self.send(merged_history(), cfg, got, environ)
                self.assertEqual(code, 0)
                again = [h["X-Factory-Event-Id"] for a, _, h, _ in got.got[2:] if a == ADDRESS]
                self.assertFalse(set(first) & set(again))
                self.assertEqual(len(first) + len(again), self.total(cfg))
                self.assertEqual(len(got.to(HIDDEN)), self.total(cfg))
        self.assertIs(signal.getsignal(signal.SIGTERM), signal.SIG_DFL)          # put back as it was

    def test_the_memory_is_kept_as_the_run_goes(self):
        snapshots = []

        class Watched(keep.Files):
            def under(self, parts):
                return Watched(self.top, self.below + tuple(parts))

            def save(self, name, text):
                snapshots.append(len(next(iter(json.loads(text)["sinks"].values()))["ids"]))
                super().save(name, text)
        self.place = keep.under(Watched(pathlib.Path(self.dir.name)), "example/shop")
        with mock.patch.object(sinks, "SAVE_EVERY", 2):
            self.send(merged_history(), rules(f"  - sink: {ADDRESS}\n"), Receiver())
        self.assertEqual(snapshots[:2], [2, 4])

    def test_a_run_that_meets_its_time_limit_ends_well_leaves_the_rest_and_says_so(self):
        cfg = rules(f"  - sink: {ADDRESS}\n")
        total, got = self.total(cfg), Receiver()
        clock = [0.0]

        def ticks():
            return clock[0]

        def post(*a):
            clock[0] += 260                          # each event takes 260 seconds
            return got(*a)
        self.assertEqual((sinks.BUDGET, sinks.WORST_EVENT), (540, 34))
        code, said = sinks.run(merged_history(), cfg, self.place, {"GITHUB_ACTIONS": "true"}, now=NOW, post=post, sleep=lambda s: None, ticks=ticks)
        self.assertEqual(code, 0)
        self.assertEqual(len(got.got), 2)            # begun at 0 and 260 seconds; one begun at 520 could end after 540
        self.assertGreater(total, 3)
        self.assertIn(f"Sending stopped at its time limit (9 minutes); {total - 2} events left for the next run.", said)
        self.assertIn(f"::warning title=factory-events::left={total - 2} why=time-limit at=2026-02-01T00:00:00Z", said)
        notes = [{"title": "factory-events", "message": line.split("::", 2)[2]} for line in said if line.startswith("::warning")]
        self.assertEqual(sinks.reported(StatusReport.Actions(notes))["left"], {"count": total - 2, "why": "time-limit"})
        clock[0] = 0.0
        code, said = sinks.run(merged_history(), cfg, self.place, {}, now=NOW, post=got, sleep=lambda s: None, ticks=ticks)
        self.assertEqual(len(got.got), total)
        self.assertEqual(len({h["X-Factory-Event-Id"] for _, _, h, _ in got.got}), total)

    def test_the_budget_holds_the_worst_case(self):
        # The longest one event can take (every try running to https_post's cap, and both pauses) begun at the last
        # moment the budget allows, still ends by the budget; and the budget leaves room in the starter's job.
        self.assertEqual(sinks.WORST_EVENT, sinks.TRIES * 2 * sinks.TIMEOUT + sum(sinks.PAUSES))
        job = yaml.safe_load((ROOT / "starter/factory-events.yml").read_text())["jobs"]["send"]
        self.assertLessEqual(sinks.BUDGET + 60 + 180, job["timeout-minutes"] * 60)     # the settle wait, and three minutes for setting up and keeping


class WhenASinkFails(Place):
    def test_a_sink_that_times_out_or_answers_500_is_left_the_step_succeeds_and_the_other_sink_is_served(self):
        for answer, why in ((TimeoutError, "timeout"), (500, "answered-500"), (503, "answered-503"), (429, "answered-429"),
                            (ConnectionRefusedError, "unreachable"), (OSError("could not reach " + HIDDEN), "unreachable")):
            with self.subTest(answer=answer):
                self.setUp()
                got = Receiver({HIDDEN: answer})
                cfg = rules("  - sink_secret: FACTORY_SINK_OPS\n" + f"  - sink: {ADDRESS}\n")
                code, said = self.send(merged_history(), cfg, got, {"FACTORY_SINK_OPS": HIDDEN, "GITHUB_ACTIONS": "true"})
                self.assertEqual(code, 0)
                self.assertEqual(len([g for g in got.got if g[0] == HIDDEN]), sinks.TRIES)     # one event, tried TRIES times, then left
                self.assertEqual(self.slept, list(sinks.PAUSES[:sinks.TRIES - 1]))
                self.assertTrue(got.to(ADDRESS))
                notice = [s for s in said if s.startswith("::warning") and "sink=" in s]
                self.assertEqual(len(notice), 1)
                self.assertRegex(notice[0], r"sink=FACTORY_SINK_OPS failed=[0-9TZ:-]{20} why=" + why + r"\Z")
                self.assertTrue(any(line.startswith("FACTORY_SINK_OPS: not sent:") for line in said))
                for line in said:
                    self.assertNotIn("hooks.example.net", line)
                # When it is back, the next run sends what it missed, and nothing twice.
                got.answers = {}
                self.send(merged_history(), cfg, got, {"FACTORY_SINK_OPS": HIDDEN})
                ids = [h["X-Factory-Event-Id"] for _, h in got.to(HIDDEN)]
                self.assertEqual(sorted(set(ids)), sorted(h["X-Factory-Event-Id"] for _, h in got.to(ADDRESS)))

    def test_a_redirect_or_a_refusal_is_not_tried_again(self):
        for code, why in ((301, "redirect"), (302, "redirect"), (307, "redirect"), (404, "refused-404"), (401, "refused-401")):
            with self.subTest(code=code):
                self.setUp()
                got = Receiver({ADDRESS: code})
                _, said = self.send(merged_history(), rules(f"  - sink: {ADDRESS}\n"), got)
                self.assertEqual(len(got.got), 1)
                self.assertEqual(self.slept, [])
                self.assertIn("entry 1: not sent:", said[-1])

    def test_a_sink_that_comes_back_on_the_second_try_takes_the_event(self):
        answers = iter([500, 200])
        got = Receiver({ADDRESS: lambda: next(answers, 200)})
        _, said = self.send(merged_history(), rules(f"  - sink: {ADDRESS}\n"), got)
        self.assertNotIn("not sent", " ".join(said))

    def test_a_memory_that_cannot_be_kept_does_not_fail_the_step(self):
        class Broken:
            def load(self, name):
                return None

            def save(self, name, text):
                raise keep.KeepError("events-sent.json could not be kept (PermissionError).")
        code, said = sinks.run(merged_history(), rules(f"  - sink: {ADDRESS}\n"), Broken(), {}, now=NOW, post=Receiver(), sleep=lambda s: None)
        self.assertEqual(code, 0)
        self.assertIn("could not be remembered", said[-1])

    def test_github_failing_fails_the_step_and_sends_nothing(self):
        import urllib.error

        class Down(FakeGitHub):
            def get(self, path):
                raise urllib.error.URLError("down")
        got = Receiver()
        code, said = self.send(Down(), rules(f"  - sink: {ADDRESS}\n"), got)
        self.assertEqual((code, got.got), (2, []))
        self.assertIn("nothing was sent", said[0])


class Entries(Place):
    def problems(self, entries, environ=None):
        return [(s.label, s.problem, s.detail) for s in sinks.read_sinks(rules(entries), environ or {})]

    def test_what_an_entry_may_say(self):
        cases = [
            ("  - sink: http://events.example.com/x\n", "address-refused"),
            ("  - sink_secret: GITHUB_TOKEN\n", "entry-refused"),
            ("  - sink_secret: github_token\n", "entry-refused"),
            ("  - sink_secret: RUNNER_TEMP\n", "entry-refused"),
            ("  - sink_secret: 1ABC\n", "entry-refused"),
            (f"  - sink: {ADDRESS}\n    sink_secret: FACTORY_SINK_OPS\n", "entry-refused"),
            ("  - sign_with: FACTORY_SINK_KEY\n", "entry-refused"),
            (f"  - sink: {ADDRESS}\n    as: text\n", "entry-refused"),
            (f"  - sink: {ADDRESS}\n    only: [change.merged, release.done]\n", "entry-refused"),
            (f"  - sink: {ADDRESS}\n    only: change.merged\n", "entry-refused"),
            (f"  - sink: {ADDRESS}\n    sign_with: GITHUB_TOKEN\n", "entry-refused"),
            (f"  - sink: {ADDRESS}\n    sign_with: FACTORY_SINK_KEY\n", "key-not-set"),
            ("  - sink_secret: FACTORY_SINK_OPS\n", "secret-not-set"),
            ("  - just text\n", "entry-refused"),
        ]
        for entries, problem in cases:
            with self.subTest(entries=entries):
                (found,) = self.problems(entries)
                self.assertEqual(found[1], problem, found)
        found = self.problems(f"  - sink: {ADDRESS}\n    sign_with: FACTORY_SINK_KEY\n", {"FACTORY_SINK_KEY": "short"})
        self.assertEqual(found[0][1], "key-too-short")
        self.assertNotIn("short", found[0][2].replace("shorter", ""))
        twice = self.problems(f"  - sink: {ADDRESS}\n  - sink: {ADDRESS}\n")
        self.assertEqual([p for _, p, _ in twice], [None, "entry-refused"])
        many = self.problems("".join(f"  - sink: https://e{n}.example.com/\n" for n in range(sinks.MAX_SINKS + 2)))
        self.assertEqual([p for _, p, _ in many], [None] * sinks.MAX_SINKS + ["entry-refused"] * 2)

    def test_at_most_ten_sinks(self):
        found = self.problems("".join(f"  - sink: https://e{n}.example.com/\n" for n in range(11)))
        self.assertEqual([p for _, p, _ in found], [None] * 10 + ["entry-refused"])

    def test_a_refused_written_address_is_never_shown(self):
        for bad in ("http://hooks.example.net/T0/secret-path", "https://alice:pw@hooks.example.net/x", "https://169.254.169.254/x",
                    "https://hooks.example.net/x#frag", "https://hooks.example.net:0/x"):
            with self.subTest(bad=bad):
                ((label, problem, detail),) = self.problems(f"  - sink: '{bad}'\n")
                self.assertEqual((label, problem), ("entry 1", "address-refused"))
                for part in ("hooks.example.net", "secret-path", "169.254", "alice", "frag"):
                    self.assertNotIn(part, detail)

    def test_a_refused_address_in_a_secret_is_named_by_the_secret_and_never_shown(self):
        for bad in ("http://hooks.example.net/x", "https://user:pw@hooks.example.net/x", "https://127.0.0.1/x"):
            with self.subTest(bad=bad):
                (found,) = self.problems("  - sink_secret: FACTORY_SINK_OPS\n", {"FACTORY_SINK_OPS": bad})
                self.assertEqual(found[:2], ("FACTORY_SINK_OPS", "address-refused"))
                self.assertIn("FACTORY_SINK_OPS", found[2])
                self.assertNotIn("hooks.example.net", found[2])
                self.assertNotIn("127.0.0.1", found[2])
                got = Receiver()
                code, said = self.send(merged_history(), rules("  - sink_secret: FACTORY_SINK_OPS\n"), got, {"FACTORY_SINK_OPS": bad})
                self.assertEqual((code, got.got), (0, []))
                self.assertNotIn(bad, "\n".join(said) + self.kept_text())

    def test_the_memory_and_the_output_hold_no_address_and_no_key(self):
        got = Receiver({HIDDEN: 500})
        cfg = rules("  - sink_secret: FACTORY_SINK_OPS\n    sign_with: FACTORY_SINK_OPS_KEY\n" + f"  - sink: {ADDRESS}\n")
        _, said = self.send(merged_history(), cfg, got, {"FACTORY_SINK_OPS": HIDDEN, "FACTORY_SINK_OPS_KEY": KEY, "GITHUB_ACTIONS": "true"})
        everything = "\n".join(said) + self.kept_text()
        for secret in (HIDDEN, KEY, ADDRESS, "events.example.com", "hooks.example.net"):
            self.assertNotIn(secret, everything)
        self.assertNotIn("hooks", repr(sinks.read_sinks(cfg, {"FACTORY_SINK_OPS": HIDDEN})))


class Addresses(unittest.TestCase):
    def test_which_addresses_are_sent_to(self):
        good = ("https://events.example.com/factory", "https://events.example.com", "https://events.example.com:8443/in?k=v",
                "https://10.1.2.3/in", "https://192.168.0.9/in", "https://[2001:db8::1]/in", "https://receiver.internal/in",
                "https://8.8.8.8/x")
        bad = ("http://events.example.com/", "ftp://events.example.com/", "events.example.com/x",
               "https://user@events.example.com/", "https://user:pw@events.example.com/", "https://events.example.com/#x", "https://events.example.com/#",
               "https://events.example.com/ x", "https://events.example.com/\r\nX-A: b", "https://evénts.example.com/",
               "https://localhost/", "https://LOCALHOST/", "https://a.localhost/", "https://127.0.0.1/", "https://127.9.9.9:443/",
               "https://[::1]/", "https://0.0.0.0/", "https://[::]/", "https://169.254.169.254/latest", "https://[fe80::1]/",
               "https://[::ffff:127.0.0.1]/", "https://[::ffff:169.254.169.254]/", "https://224.0.0.1/", "https://240.0.0.1/",
               "https://events.example.com:0/", "https://events.example.com:99999/", "https://events.example.com:x/", "https:///x",
               "https://", "", None, 12, "https://" + "a" * 2050 + ".example.com/")
        for address in good:
            self.assertIsNone(sinks.address_problem(address), address)
        for address in bad:
            said = sinks.address_problem(address)
            self.assertIsNotNone(said, address)
            if isinstance(address, str) and len(address) > 12:
                self.assertNotIn(address[8:], said)


class Literals(unittest.TestCase):
    def test_an_ipv4_address_written_as_ipv6_is_read_as_ipv4(self):
        import ipaddress
        self.assertEqual(sinks.literal("::ffff:127.0.0.1"), ipaddress.IPv4Address("127.0.0.1"))
        self.assertEqual(sinks.literal("::ffff:a9fe:a9fe"), ipaddress.IPv4Address("169.254.169.254"))
        self.assertEqual(sinks.literal("2001:db8::1"), ipaddress.IPv6Address("2001:db8::1"))
        self.assertIsNone(sinks.literal("events.example.com"))


class IdsInHeaders(Place):
    def test_an_id_that_could_break_a_header_is_not_sent(self):
        event = events.export(merged_history(), rules(f"  - sink: {ADDRESS}\n"), recorded="2026-02-01T00:00:00Z")[0]
        good = sinks.Memory(self.place)
        for bad in ("abc\r\nX-Injected: 1", "a b", "", "x" * 200, "ü"):
            got = Receiver()
            report = sinks.send([{**event, "id": bad}], sinks.read_sinks(rules(f"  - sink: {ADDRESS}\n"), {}), good, NOW, post=got, sleep=lambda s: None)
            self.assertEqual((got.got, report["skipped"]), ([], 1), bad)


class Transport(unittest.TestCase):
    def test_one_post_to_the_address_with_its_path_and_query_and_the_answer_body_unread(self):
        made = []

        class Conn:
            def __init__(self, host, port, timeout):
                made.append(("made", host, port, timeout))

            def request(self, method, target, body, headers):
                made.append(("request", method, target, body, headers))

            def getresponse(self):
                class Answer:
                    status = 302

                    def read(self, *a):
                        raise AssertionError("the answer's body is not read")
                return Answer()

            def close(self):
                made.append(("closed",))
        code = sinks.https_post("https://events.example.com:8443/in/x?k=v", b"{}", {"A": "b"}, 4, connection=Conn)
        self.assertEqual(code, 302)
        self.assertEqual(made, [("made", "events.example.com", 8443, 4), ("request", "POST", "/in/x?k=v", b"{}", {"A": "b"}), ("closed",)])
        made.clear()
        sinks.https_post("https://events.example.com", b"{}", {}, 4, connection=Conn)
        self.assertEqual(made[0][1:3], ("events.example.com", 443))
        self.assertEqual(made[1][2], "/")

    def test_the_real_connection_is_https_with_certificates_checked(self):
        seen = {}

        class Spy(http.client.HTTPSConnection):
            def __init__(self, host, port=None, timeout=None, context=None):
                seen.update(host=host, port=port, timeout=timeout, verify=context.verify_mode, hostnames=context.check_hostname)
                raise ConnectionRefusedError
        with mock.patch.object(http.client, "HTTPSConnection", Spy):
            with self.assertRaises(ConnectionRefusedError):
                sinks.https_post("https://events.example.com/in", b"{}", {}, 3)
        import ssl
        self.assertEqual(seen, {"host": "events.example.com", "port": 443, "timeout": 3, "verify": ssl.CERT_REQUIRED, "hostnames": True})

    def test_a_server_that_answers_slowly_is_given_up_on(self):
        class Slow:
            def __init__(self, host, port, timeout):
                pass

            def request(self, *a, **k):
                pass

            def getresponse(self):
                time.sleep(2)

            def close(self):
                pass
        began = time.monotonic()
        with self.assertRaises(TimeoutError):
            sinks.https_post("https://events.example.com/", b"{}", {}, 0.2, connection=Slow)
        self.assertLess(time.monotonic() - began, 1.5)
        self.assertEqual(sinks.deliver(lambda *a: (_ for _ in ()).throw(TimeoutError()), "https://e.example.com/", b"", {}, lambda s: None), "timeout")

    def test_a_real_redirect_from_a_server_on_this_machine_is_not_followed(self):
        asked = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                asked.append(self.path)
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(302)
                self.send_header("Location", "/elsewhere")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass
        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        self.assertNotIn(port, (8787, 8793))
        # The address check refuses this machine; the transport is tried directly, over plain HTTP to this machine only.
        plain = lambda host, port, timeout: http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)      # noqa: E731
        why = sinks.deliver(lambda a, b, h, t: sinks.https_post(a, b, h, t, connection=plain), f"https://127.0.0.1:{port}/in", b"{}", {"Content-Type": "application/json"}, lambda s: None)
        self.assertEqual((why, asked), ("redirect", ["/in"]))


class StatusReport(unittest.TestCase):
    GOOD = {"id": 5, "conclusion": "success", "html_url": "https://github.test/run/5", "updated_at": "2026-02-01T00:02:00Z"}

    class Actions:
        """The sending workflow's runs as GitHub lists them, newest first; run 5's job 9 left `notes`. `jobs` gives
        other runs' jobs: {run id: [jobs]}."""

        def __init__(self, notes, runs=None, jobs=None):
            self.notes, self.runs, self.jobs, self.asked = notes, runs if runs is not None else [StatusReport.GOOD], jobs or {}, []

        def get(self, path):
            self.asked.append(path)
            if path == f"actions/workflows/{sinks.WORKFLOW}/runs?status=completed&per_page={sinks.RUNS_READ}":
                return {"workflow_runs": self.runs[:sinks.RUNS_READ]}
            if path == f"actions/workflows/{sinks.WORKFLOW}/runs?status=success&per_page=1":
                return {"workflow_runs": [r for r in self.runs if r["conclusion"] == "success"][:1]}
            if path == "actions/runs/5/jobs?per_page=20":
                return {"jobs": [{"id": 9, "name": "send", "conclusion": "success", "steps": [{"name": "Send", "conclusion": "success"}]}]}
            if path.startswith("actions/runs/") and path.endswith("/jobs?per_page=20"):
                return {"jobs": self.jobs.get(int(path.split("/")[2]), [])}
            if path == "check-runs/9/annotations?per_page=50":
                return self.notes
            raise AssertionError(path)

    def test_a_newer_run_that_did_not_succeed_is_reported_with_when_the_last_good_one_ended(self):
        def bad(ident, how, when="2026-02-01T01:00:00Z"):
            return {"id": ident, "conclusion": how, "html_url": f"https://github.test/run/{ident}", "updated_at": when}
        stopped_job = [{"id": 70, "conclusion": "cancelled", "steps": [{"name": "Send", "conclusion": "cancelled"}]}]
        replaced_job = [{"id": 71, "conclusion": "cancelled", "steps": []}]
        for runs, jobs, said in (
                ([bad(8, "failure"), self.GOOD], {}, "THE NEWEST SENDING RUN FAILED at 2026-02-01 01:00 UTC. The last one that finished well ended at 2026-02-01 00:02 UTC."),
                ([bad(8, "timed_out"), self.GOOD], {}, "THE NEWEST SENDING RUN RAN OUT OF TIME at 2026-02-01 01:00 UTC."),
                ([bad(8, "cancelled"), self.GOOD], {8: stopped_job}, "THE NEWEST SENDING RUN WAS STOPPED at 2026-02-01 01:00 UTC."),
                ([bad(8, "failure")] * 3 + [bad(7, "failure")] * 7, {}, "None of the sending runs read finished well."),
                ([bad(8, "failure")] * 10 + [self.GOOD], {}, "The last one that finished well ended at 2026-02-01 00:02 UTC.")):
            with self.subTest(said=said):
                gh = self.Actions([], runs, jobs)
                found = sinks.reported(gh)
                self.assertIn(said, " ".join(status.sending_lines(found)))
                self.assertLessEqual(len(gh.asked), 5)
        # A run that was waiting and was replaced by a newer one is cancelled before it starts: nothing to say.
        gh = self.Actions([], [bad(8, "cancelled"), bad(6, "cancelled"), self.GOOD], {8: replaced_job, 6: stopped_job})
        self.assertEqual(status.sending_lines(sinks.reported(gh)), [])
        self.assertEqual(sum(1 for p in gh.asked if p.endswith("/jobs?per_page=20") and "/5/" not in p), 1)    # one such look, no more

    def test_the_newest_successful_run_is_the_one_read(self):
        older = {**self.GOOD, "id": 4, "updated_at": "2026-01-31T00:00:00Z"}
        found = sinks.reported(self.Actions([{"title": "factory-events", "message": "memory=missing at=2026-02-01T00:00:00Z"}], [self.GOOD, older]))
        self.assertEqual((found["as_of"], found["memory"], found["trouble"]), ("2026-02-01T00:02:00Z", "missing", None))

    def test_a_run_that_left_events_for_the_next_is_reported(self):
        found = sinks.reported(self.Actions([{"title": "factory-events", "message": "left=1200 why=time-limit at=2026-02-01T00:00:00Z"}]))
        self.assertEqual(found["left"], {"count": 1200, "why": "time-limit"})
        self.assertIn("left 1200 events for the next run: it reached its time limit.", " ".join(status.sending_lines(found)))

    def test_the_status_report_names_the_sink_that_failed_and_when(self):
        notes = [{"title": "factory-events", "message": "sink=FACTORY_SINK_OPS failed=2026-02-01T00:01:07Z why=timeout"},
                 {"title": "factory-events", "message": "sink=entry-2 failed=2026-02-01T00:01:09Z why=answered-500"},
                 {"title": "factory-events", "message": "memory=missing at=2026-02-01T00:01:00Z"},
                 {"title": "something else", "message": "sink=X failed=2026-02-01T00:01:09Z why=timeout"},
                 {"title": "factory-events", "message": "sink=Y failed=2026-02-01T00:01:09Z why=timeout and more"},
                 {"title": "factory-events", "message": "sink=Z failed=2026-13-45T99:99:99Z why=timeout"}]
        found = sinks.reported(self.Actions(notes))
        self.assertEqual([(f["sink"], f["when"], f["why"]) for f in found["failed"]],
                         [("FACTORY_SINK_OPS", "2026-02-01T00:01:07Z", "timeout"), ("entry 2", "2026-02-01T00:01:09Z", "answered-500")])
        self.assertEqual(found["memory"], "missing")
        lines = status.sending_lines(found)
        self.assertEqual(lines[:4], ["", "Sending events",
                                     "  NOT SENT to FACTORY_SINK_OPS at 2026-02-01 00:01 UTC: it did not answer in time. The next run tries again.",
                                     "  NOT SENT to entry 2 at 2026-02-01 00:01 UTC: it answered HTTP 500 each time it was tried. The next run tries again."])
        self.assertIn("no memory", lines[4])

    def test_nothing_is_said_when_all_went_well_or_nothing_can_be_read(self):
        import urllib.error
        self.assertEqual(status.sending_lines(sinks.reported(self.Actions([]))), [])
        self.assertIsNone(sinks.reported(self.Actions([], runs=[])))
        self.assertIsNone(sinks.reported(self.Actions([], runs=[{"id": 3, "conclusion": "skipped"}])))

        class Refused:
            def get(self, path):
                raise urllib.error.HTTPError("x", 404, "no", {}, None)
        self.assertIsNone(sinks.reported(Refused()))

    def test_the_notice_a_run_leaves_is_the_one_the_report_reads(self):
        report = {"as_of": "2026-02-01T00:00:00Z", "sent": {"entry 1": 0}, "waiting": {}, "skipped": 0, "memory": "unreadable", "kept": None,
                  "failed": [{"sink": "entry 1", "when": "2026-02-01T00:00:05Z", "why": "refused-404", "detail": "x"},
                             {"sink": "FACTORY_SINK_OPS", "when": "2026-02-01T00:00:06Z", "why": "secret-not-set", "detail": "y"}]}
        notes = [{"title": line.split("::")[1].split("title=")[1], "message": line.split("::", 2)[2]}
                 for line in sinks.told(report, True) if line.startswith("::warning")]
        found = sinks.reported(self.Actions(notes))
        self.assertEqual([(f["sink"], f["why"]) for f in found["failed"]], [("entry 1", "refused-404"), ("FACTORY_SINK_OPS", "secret-not-set")])
        self.assertEqual(found["memory"], "unreadable")
        self.assertFalse([line for line in sinks.told(report, False) if line.startswith("::")])


class WholeReport(unittest.TestCase):
    def test_the_report_reads_the_sending_run_only_when_a_sink_is_named_and_says_what_failed(self):
        from test_status import NOW as STATUS_NOW, Hub

        class Both(Hub):
            def get(self, path):
                if path.startswith("actions/") or path.startswith("check-runs/"):
                    self.asked.append(path)
                    return StatusReport.Actions([{"title": "factory-events", "message": "sink=FACTORY_SINK_OPS failed=2026-01-16T11:00:00Z why=timeout"}]).get(path)
                return super().get(path)
        plain, named = Both([pull()]), Both([pull()])
        report = status.gather(plain, config.parse(RULES), 7, STATUS_NOW)
        self.assertNotIn("sending", report)
        self.assertFalse([p for p in plain.asked if p.startswith(("actions/", "check-runs/"))])
        self.assertNotIn("Sending events", status.render(report))
        report = status.gather(named, rules("  - sink_secret: FACTORY_SINK_OPS\n"), 7, STATUS_NOW)
        self.assertIn("NOT SENT to FACTORY_SINK_OPS at 2026-01-16 11:00 UTC: it did not answer in time. The next run tries again.", " ".join(status.render(report).split()))


class Starter(unittest.TestCase):
    def test_the_starter_sends_from_the_default_branch_one_run_at_a_time_and_can_only_read(self):
        data = yaml.safe_load((ROOT / "starter/factory-events.yml").read_text(encoding="utf-8"))
        on = data.pop(True)
        self.assertEqual(set(on), {"workflow_run", "schedule", "workflow_dispatch"})       # never a pull request's own trigger
        self.assertEqual(data["concurrency"], {"group": "factory-events", "cancel-in-progress": False})
        self.assertEqual(data["permissions"], {})
        (job,) = data["jobs"].values()
        self.assertEqual(set(job["permissions"].values()), {"read"})
        steps = job["steps"]
        for step in steps:
            self.assertNotIn("${{", step.get("run", ""))
            used = step.get("uses")
            if used:
                self.assertRegex(used, r"@[0-9a-f]{40}\Z")
            if str(used).startswith("actions/checkout@"):
                self.assertEqual((step["with"]["repository"], step["with"]["persist-credentials"]), ("openfactoryfloor/factory", False))
        send = [s for s in steps if "factory.events send" in s.get("run", "")]
        self.assertEqual(len(send), 1)
        self.assertEqual(send[0]["env"], {"GITHUB_TOKEN": "${{ github.token }}"})          # the sinks' secrets are added by name, by hand
        keys = {s["with"]["key"] for s in steps if "actions/cache" in s.get("uses", "")}
        self.assertEqual(keys, {"factory-events-sent-${{ github.run_id }}-${{ github.run_attempt }}"})
        self.assertEqual([s.get("if") for s in steps if "actions/cache/save" in s.get("uses", "")], ["always()"])
        self.assertEqual(sinks.WORKFLOW, "factory-events.yml")


class Command(Place):
    def test_send_from_the_command_line(self):
        from factory import events as ev
        gh = merged_history()
        gh._request = lambda method, path, accept=None: (RULES + f"events:\n  - sink: {ADDRESS}\n").encode()
        got = Receiver()
        env = {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "made-up", "PATH": "/usr/bin"}
        with mock.patch.object(ev.review_gate, "GitHub", lambda repo, token: gh), mock.patch.dict("os.environ", env, clear=True), \
                mock.patch.object(sinks, "https_post", got), mock.patch.object(sinks.time, "sleep", lambda s: None), \
                mock.patch.object(sinks, "OLDEST_DAYS", 36500), mock.patch.object(sinks, "KEPT_DAYS", 36500), mock.patch("sys.stdout"):
            code = ev.main(["send", "--keep", self.dir.name])
        self.assertEqual(code, 0)
        self.assertTrue(got.to(ADDRESS))
        self.assertTrue((pathlib.Path(self.dir.name) / "example" / "shop" / sinks.EVENTS_SENT).exists())


if __name__ == "__main__":
    unittest.main()
