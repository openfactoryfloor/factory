"""Test results in the record: one event for the checks station on each commit, once every required check has ended."""
import contextlib
import re
import shutil
import subprocess
import datetime
import io
import json
import unittest
import urllib.error

from factory import config, connector, events, page, status
import made_up_http as httperror
from test_events import A, B, RECORDED, RULES, FakeGitHub, commit, export, pull
from test_events import status as gate_status
from test_page import Hub as PageHub
from test_status import NOW, Hub as StatusHub

PASS = f"Review record for {A[:7]} says pass (a process control, not proof)"


def check(name, conclusion="success", ident=1, done="2026-01-15T12:08:00Z", state="completed", started="2026-01-15T12:06:00Z", suite=1):
    return {"id": ident, "name": name, "check_suite": {"id": suite}, "status": state, "conclusion": conclusion if state == "completed" else None, "started_at": started,
            "completed_at": done if state == "completed" else None, "html_url": f"https://github.test/runs/{ident}"}


def tests_of(found):
    return [(e["time"], e["change"]["commit"][:1], e["station"], e["outcome"], e["data"]["factory"]["checks"]["failed"]) for e in found if events.is_checks(e)]


def hub(checks, cls=FakeGitHub, **kw):
    gh = cls([pull(**kw)])
    gh.checks = checks
    return gh


class Record(unittest.TestCase):
    def test_every_required_check_passed(self):
        found = export(hub({A: [check("tests"), check("lint", ident=2, done="2026-01-15T12:09:00Z"), check("extra", "failure", ident=3)]}), numbers=[12])
        self.assertEqual(tests_of(found), [("2026-01-15T12:09:00Z", "a", "testing", "pass", [])])
        e, = [e for e in found if events.is_checks(e)]
        self.assertEqual((e["reason"]["code"], e["evidence"], e["data"]["factory"]["checks"]["passed"]), ("checks.pass", "https://github.test/runs/1", ["tests", "lint"]))
        self.assertEqual(events.check_lines([json.dumps(x) for x in found])[1], [])

    def test_one_failed_and_the_event_names_it_and_links_to_it(self):
        for bad in events.CHECKS_BAD:
            found = export(hub({A: [check("tests"), check("lint", bad, ident=2)]}), numbers=[12])
            e, = [e for e in found if events.is_checks(e)]
            self.assertEqual((e["outcome"], e["reason"]["code"], e["reason"]["text"], e["evidence"]),
                             ("failed", "checks.failed", "Required checks failed: lint", "https://github.test/runs/2"), bad)

    def test_nothing_is_said_until_every_required_check_has_a_result(self):
        for runs in ([], [check("tests")], [check("tests"), check("lint", state="in_progress", ident=2)], [check("tests"), check("lint", "cancelled", ident=2)],
                     [check("tests", "failure"), check("lint", state="queued", ident=2)]):
            self.assertEqual(tests_of(export(hub({A: runs}), numbers=[12])), [], runs)

    def test_run_again_in_the_same_suite_the_newest_run_is_the_one_read(self):
        old, new = check("tests", "failure", ident=1), check("tests", "success", ident=5, started="2026-01-15T12:20:00Z", done="2026-01-15T12:22:00Z")
        for order in ([old, new], [new, old]):
            self.assertEqual(tests_of(export(hub({A: order + [check("lint", ident=2)]}), numbers=[12])), [("2026-01-15T12:22:00Z", "a", "testing", "pass", [])])

    def test_a_name_two_workflows_report_passes_only_if_both_did(self):
        # `on: [push, pull_request]`: two runs, two suites, one name. Whichever started last, one failure is a failure.
        bad = check("tests", "failure", ident=1, suite=1, started="2026-01-15T12:06:00Z")
        good = check("tests", "success", ident=5, suite=2, started="2026-01-15T12:06:02Z")
        for order in ([bad, good], [good, bad]):
            found = export(hub({A: order + [check("lint", ident=2, suite=1)]}), numbers=[12])
            self.assertEqual(tests_of(found), [("2026-01-15T12:08:00Z", "a", "testing", "failed", ["tests"])])
            self.assertEqual([e["evidence"] for e in found if events.is_checks(e)], ["https://github.test/runs/1"])
        waiting = check("tests", state="in_progress", ident=6, suite=2)
        self.assertEqual(tests_of(export(hub({A: [check("tests", suite=1), waiting, check("lint", ident=2)]}), numbers=[12])), [])

    def test_a_status_of_the_same_name_must_pass_too(self):
        gh = hub({A: [check("tests"), check("lint", ident=2)]})
        gh.combined = {A: [{"id": 70, "context": "lint", "state": "failure", "updated_at": "2026-01-15T12:11:00Z", "target_url": "https://github.test/lint"}]}
        self.assertEqual(tests_of(export(gh, numbers=[12])), [("2026-01-15T12:11:00Z", "a", "testing", "failed", ["lint"])])

    def test_a_check_run_again_is_a_new_event_and_the_same_checks_are_the_same_event(self):
        first = export(hub({A: [check("tests", "failure"), check("lint", ident=2)]}), numbers=[12])
        same = export(hub({A: [check("lint", ident=2), check("tests", "failure")]}), numbers=[12])
        again = export(hub({A: [check("tests", ident=9, done="2026-01-15T12:30:00Z"), check("lint", ident=2)]}), numbers=[12])
        ident = lambda found: [e["id"] for e in found if events.is_checks(e)]      # noqa: E731
        self.assertEqual(ident(first), ident(same))
        self.assertNotEqual(ident(first), ident(again))

    def test_a_required_name_that_is_a_commit_status_is_read_too(self):
        gh = hub({A: [check("tests")]})
        gh.combined = {A: [{"id": 70, "context": "lint", "state": "failure", "updated_at": "2026-01-15T12:11:00Z", "target_url": "https://github.test/lint"}]}
        self.assertEqual(tests_of(export(gh, numbers=[12])), [("2026-01-15T12:11:00Z", "a", "testing", "failed", ["lint"])])
        gh.combined = {A: [{"id": 70, "context": "lint", "state": "pending", "updated_at": "2026-01-15T12:11:00Z"}]}
        self.assertEqual(tests_of(export(gh, numbers=[12])), [])

    def test_each_commit_of_the_change_has_its_own_result(self):
        gh = hub({A: [check("tests", "failure"), check("lint", ident=2)], B: [check("tests", ident=3, done="2026-01-15T12:40:00Z"), check("lint", ident=4, done="2026-01-15T12:40:00Z")]}, head=B)
        gh.commits = {12: [commit(A, "2026-01-15T12:00:00Z"), commit(B, "2026-01-15T12:30:00Z")]}
        self.assertEqual([t[1:] for t in tests_of(export(gh, numbers=[12]))], [("a", "testing", "failed", ["tests"]), ("b", "testing", "pass", [])])

    def test_a_result_from_after_the_change_ended_is_left_out(self):
        gh = hub({A: [check("tests", done="2026-01-15T14:00:00Z"), check("lint", ident=2)]}, state="closed", merged_at="2026-01-15T13:00:00Z", closed_at="2026-01-15T13:00:00Z")
        self.assertEqual(tests_of(export(gh, numbers=[12])), [])

    def test_a_token_that_cannot_read_checks_costs_only_the_test_results(self):
        gh = hub({A: httperror.HTTPError("u", 403, "x", {}, io.BytesIO(b""))})
        found = export(gh, numbers=[12])
        self.assertEqual((tests_of(found), found[0]["type"]), ([], "change.opened"))
        gh.checks = {A: httperror.HTTPError("u", 500, "x", {}, io.BytesIO(b""))}
        with self.assertRaises(urllib.error.HTTPError):
            export(gh, numbers=[12])

    def test_no_checks_station_asks_nothing(self):
        gh = hub({A: [check("tests")]})
        rules = RULES.replace("  - station: testing\n    uses: checks\n    require: [tests, lint]\n", "")
        self.assertEqual(tests_of(export(gh, rules, numbers=[12])), [])
        self.assertFalse([p for p in gh.asked if "check-runs" in p])

    def test_names_are_the_factory_files_own(self):
        cfg = config.parse(RULES.replace("require: [tests, lint]", 'require: [tests, tests, 7, "a\\nb", ""]'))
        self.assertEqual(events.checks_stations(cfg), [("testing", ["tests"])])


class Readers(unittest.TestCase):
    FAILED = {A: [check("tests", "failure"), check("lint", ident=2)]}

    def test_the_report_says_the_tests_are_failing_and_the_review_still_decides_where_it_stands(self):
        gh = hub(self.FAILED, StatusHub)
        gh.statuses = {A: [gate_status("2026-01-15T12:05:30Z", "success", PASS)]}
        report = status.gather(gh, config.parse(RULES), 7, NOW)
        item = report["open"][0]
        self.assertEqual((item["stands"], item["tests"], item["tests_failed"], report["summary"]["test_failures"]), ("ready", "failed", ["tests"], 1))
        self.assertIn("Its tests are failing on this version (tests).", status.render(report))
        gh.checks = {A: [check("tests"), check("lint", ident=2)]}
        report = status.gather(gh, config.parse(RULES), 7, NOW)
        self.assertEqual((report["open"][0]["tests"], report["summary"]["test_failures"]), ("passed", 0))
        self.assertNotIn("tests are failing", status.render(report))

    def test_the_page_has_a_step_for_it(self):
        data, _ = page.gather(hub(self.FAILED, PageHub), config.parse(RULES), recorded=RECORDED)
        steps = data["changes"][0]["steps"]
        self.assertEqual([(s["k"], s.get("checks"), s.get("link")) for s in steps if s["k"].startswith("tests")], [("tests_failed", ["tests"], "https://github.test/runs/1")])
        text = page.render(data, {})
        for word in ("Tests failed", "tests_failed", "Tests passed"):
            self.assertIn(word, text)

    def test_a_test_result_between_two_waits_does_not_make_them_two(self):
        gh = hub({A: [check("tests"), check("lint", ident=2)]}, PageHub)
        wait = f"No independent review recorded for {A[:7]} (code change, not high risk)"
        gh.statuses = {A: [gate_status("2026-01-15T12:06:00Z", "failure", wait), gate_status("2026-01-15T12:10:00Z", "failure", wait, ident=2)]}
        data, _ = page.gather(gh, config.parse(RULES), recorded=RECORDED)
        self.assertEqual([s["k"] for s in data["changes"][0]["steps"]], ["opened", "waiting", "tests_passed"])


class Sentence(unittest.TestCase):
    """The page's one-line story of a change, run as the browser would run it (skipped where there is no node)."""

    def say(self, kinds, state="open"):
        text = page.TEMPLATE.read_text(encoding="utf-8")
        body = text[text.index("function span(a, b)"):text.index("const REL = ")]
        steps = [{"k": k, "t": f"2026-01-15T12:{i:02d}:00Z"} for i, k in enumerate(kinds)]
        script = body + "\nconsole.log(sentence(" + json.dumps({"steps": steps, "state": state}) + "));"
        return subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30).stdout.strip()

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_where_an_open_change_stands_is_the_reviews_word_with_the_tests_beside_it(self):
        self.assertEqual(self.say(["opened", "waiting", "tests_passed"]), "Still open: waiting for review.")
        self.assertEqual(self.say(["opened", "waiting", "sent_back", "tests_passed"]), "Sent back once, still open: sent back and not yet answered.")
        self.assertEqual(self.say(["opened", "waiting", "tests_failed"]), "Tests failed once, still open: waiting for review; its tests are failing on the newest version tested.")
        self.assertEqual(self.say(["opened", "tests_failed", "updated", "tests_passed", "waiting"]), "Tests failed once, still open: waiting for review.")
        self.assertEqual(self.say(["opened", "tests_passed"]), "Still open: just opened.")
        self.assertEqual(self.say(["opened", "tests_passed", "waiting", "passed", "merged"], "merged"), "Passed review, accepted after 4 min.")


if __name__ == "__main__":
    unittest.main()
