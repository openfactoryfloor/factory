import contextlib
import datetime
import io
import unittest
import urllib.error

from factory import config, events, release, release_gate, status, watch
import made_up_http as httperror

A, B, C, D = "a" * 40, "b" * 40, "c" * 40, "d" * 40
RECORDED = "2026-02-01T00:00:00Z"
RULES = """
spec: factory/0.1
factory: example
building: example/shop
branch: main
intake:
  - station: qa
    uses: independent-review
    standard: docs/REVIEW_STANDARD.md
lines:
  - id: api
    feeds: [api/**]
    workflow: release.yml
    stations:
      - gate:
          unattended: true
"""
def gate(n):
    return {"name": "gate / " + release.GATE_JOB, "conclusion": "success", "completed_at": f"2026-01-15T12:{n:02d}:10Z", "id": 1}


def go(n, conclusion="success"):
    return {"name": "gate / " + (release.go_job("api") if conclusion == "success" else release.GO_JOB + " (${{ inputs.line }})"),
            "conclusion": conclusion, "completed_at": f"2026-01-15T12:{n:02d}:20Z", "id": 2}


def run(number, sha, conclusion="success", event="push", **over):
    return {"id": 1000 + number, "run_number": number, "status": "completed", "conclusion": conclusion, "head_branch": "main", "event": event,
            "head_sha": sha, "html_url": f"https://github.test/runs/{number}", "updated_at": f"2026-01-15T12:{number:02d}:40Z",
            "triggering_actor": {"login": "bob"}, **over}


class Hub:
    repo = "example/shop"

    def __init__(self, runs, jobs, notes=None, commits=None):
        self.runs, self.jobs, self.notes, self.commits, self.asked = runs, jobs, notes or {}, commits or {}, []

    def get(self, path):
        self.asked.append(path)
        if path.startswith("actions/workflows/"):
            assert path.startswith("actions/workflows/release.yml/runs?branch=main&per_page="), path
            return {"workflow_runs": self.runs}
        if path.startswith("actions/runs/"):
            return {"jobs": self.jobs[int(path.split("/")[2]) - 1000]}
        if path.startswith("check-runs/"):
            return self.notes.get(int(path.split("/")[1]), [])
        if path.startswith("compare/") or path.startswith("commits/"):
            found = self.commits.get(path)
            if found is None:
                raise httperror.HTTPError("u", 404, "x", {}, io.BytesIO(b""))
            return found
        if path.startswith("pulls?"):
            return []
        raise AssertionError(path)

    def pages(self, path, limit):
        return []


def message(text):
    return {"commit": {"message": text}}


def told(found):
    return [(e["type"], e.get("shipment"), (e.get("reason") or {}).get("code"), e.get("outcome")) for e in found]


def export(gh, rules=RULES):
    return events.export_releases(gh, config.parse(rules), recorded=RECORDED)


class Releases(unittest.TestCase):
    def test_a_hold_then_a_release_by_hand_then_one_by_itself(self):
        gh = Hub([run(3, C), run(1, A), run(2, A, event="workflow_dispatch")], {1: [gate(1), go(1, "skipped")], 2: [gate(2), go(2)], 3: [gate(3), go(3)]},
                 commits={f"commits/{A}": message("Merge pull request #7 from x/y\n\nwords"), f"compare/{A}...{C}": {"commits": [message("Fix a thing (#9)"), message("no number")]}})
        found = export(gh)
        self.assertEqual(told(found), [("shipment.held", None, "gate.hold", None), ("shipment.started", "api-2", None, None), ("shipment.landed", "api-2", None, None),
                                       ("shipment.started", "api-3", None, None), ("shipment.landed", "api-3", None, None)])
        self.assertEqual([e.get("carries") for e in found], [[7], [7], None, [9], None])
        self.assertEqual([(e.get("actor") or {}) for e in found if e["type"] == "shipment.started"], [{"kind": "person", "id": "bob"}, {"kind": "system"}])
        self.assertEqual({e["line"] for e in found}, {"api"})
        self.assertEqual([p for e in found for p in events.problems(e)], [])
        self.assertEqual(found[0]["evidence"], "https://github.test/runs/1")

    def test_the_same_history_gives_the_same_ids(self):
        make = lambda: Hub([run(1, A)], {1: [gate(1), go(1)]})      # noqa: E731
        self.assertEqual([e["id"] for e in export(make())], [e["id"] for e in export(make())])
        self.assertEqual(len({e["id"] for e in export(make())}), 2)

    def test_a_run_the_gate_never_answered_in_is_nothing(self):
        gh = Hub([run(1, A, "cancelled"), run(2, B, status="in_progress"), run(3, C, head_branch="side"), run(4, D, event="schedule")],
                 {1: [{"name": "staging", "conclusion": "cancelled"}], 2: [gate(2)], 3: [gate(3), go(3)], 4: [gate(4), go(4)]})
        self.assertEqual(export(gh), [])

    def test_a_run_that_failed_before_the_gate_names_the_station_that_stopped_it(self):
        gh = Hub([run(1, A, "failure")], {1: [{"name": "release / staging", "conclusion": "failure"}, {"name": "build", "conclusion": "success"}]},
                 commits={f"commits/{A}": message("Fix a thing (#9)")})
        found = export(gh)
        self.assertEqual([(e["type"], e["station"], e["outcome"], e["reason"]["code"], e["carries"]) for e in found],
                         [("station.finished", "staging", "failed", "release.before-gate", [9])])
        self.assertEqual([p for e in found for p in events.problems(e)], [])
        # Two failed jobs, or a name that is not plain: nothing is guessed, and nothing is said.
        for jobs in ([{"name": "staging", "conclusion": "failure"}, {"name": "lint", "conclusion": "failure"}], [{"name": "<b>x</b>", "conclusion": "failure"}]):
            self.assertEqual(export(Hub([run(1, A, "failure")], {1: jobs})), [])

    def test_a_release_that_failed_part_way_names_the_job_that_failed(self):
        found = export(Hub([run(1, A, "failure")], {1: [gate(1), go(1), {"name": "release / shipping", "conclusion": "failure", "id": 5}]}))
        self.assertEqual((found[-1]["station"], found[-1]["outcome"], found[-1]["reason"]["code"]), ("shipping", "failed", "release.failed"))
        self.assertEqual(events.problems(found[-1]), [])

    def test_a_release_the_watch_undid(self):
        watching = {"name": "watch", "conclusion": "failure", "id": 77}
        note = [{"title": "other", "message": "line=api outcome=undone"}, {"title": watch.NOTICE, "message": "line=web outcome=undone"},
                {"title": watch.NOTICE, "message": "line=api outcome=undone"}]
        found = export(Hub([run(1, A, "failure")], {1: [gate(1), go(1), watching]}, notes={77: note}))
        self.assertEqual(told(found), [("shipment.started", "api-1", None, None), ("shipment.rolled_back", "api-1", "watch.undone", None)])
        self.assertEqual([p for e in found for p in events.problems(e)], [])

    def test_the_other_ways_a_released_run_can_fail(self):
        watching = {"name": "watch", "conclusion": "failure", "id": 77}
        for said, station, outcome, code in (("undo-failed", "watch", "failed", "watch.undo_failed"), ("not-undone", "watch", "failed", "watch.not_undone"),
                                             ("lost", "watch", "error", "watch.lost"), (None, "release", "failed", "release.failed"),
                                             ("something-new", "release", "failed", "release.failed")):
            notes = {77: [{"title": watch.NOTICE, "message": f"line=api outcome={said}"}]} if said else {}
            found = export(Hub([run(1, A, "failure")], {1: [gate(1), go(1), watching]}, notes=notes))
            last = found[-1]
            self.assertEqual((last["type"], last["station"], last["outcome"], last["reason"]["code"]), ("station.finished", station, outcome, code), said)
            self.assertEqual(events.problems(last), [])

    def test_what_a_later_release_carries_is_counted_from_the_last_that_landed(self):
        watching = {"name": "watch", "conclusion": "failure", "id": 77}
        gh = Hub([run(1, A), run(2, B, "failure"), run(3, C)], {1: [gate(1), go(1)], 2: [gate(2), go(2), watching], 3: [gate(3), go(3)]},
                 commits={f"compare/{A}...{B}": {"commits": [message("Break it (#4)")]}, f"compare/{A}...{C}": {"commits": [message("Break it (#4)"), message("Mend it (#5)")]}})
        found = export(gh)
        self.assertEqual([e["carries"] for e in found if e["type"] == "shipment.started"], [[], [4], [4, 5]])

    def test_nothing_to_release_is_not_a_release_but_is_counted_from(self):
        nothing = {**go(2), "steps": [{"name": "Run echo", "conclusion": "success"}, {"name": release.NOTHING_STEP, "conclusion": "success"}]}
        released = {**go(3), "steps": [{"name": "Run echo", "conclusion": "success"}, {"name": release.NOTHING_STEP, "conclusion": "skipped"}]}
        gh = Hub([run(1, A), run(2, B), run(3, C)], {1: [gate(1), go(1)], 2: [gate(2), nothing], 3: [gate(3), released]},
                 commits={f"compare/{B}...{C}": {"commits": [message("Real change (#6)")]}})
        found = export(gh)
        self.assertEqual([e.get("shipment") for e in found], ["api-1", "api-1", "api-3", "api-3"])
        self.assertEqual(found[2]["carries"], [6])                 # counted from the run that released nothing, as the gate counts

    def test_a_line_that_names_no_workflow_and_a_lines_section_that_cannot_be_read_give_nothing(self):
        gh = Hub([run(1, A)], {1: [gate(1), go(1)]})
        self.assertEqual(export(gh, RULES.replace("    workflow: release.yml\n", "")), [])
        self.assertEqual(export(gh, RULES.replace("unattended: true", "unattended: perhaps")), [])
        self.assertEqual(gh.asked, [])

    def test_the_workflow_is_a_file_name_and_nothing_else(self):
        for bad in ("../x.yml", ".github/workflows/release.yml", "release", "release.yml?x=1", 7):
            with self.assertRaises(release_gate.GateError):
                release_gate.lines(config.parse(RULES.replace("workflow: release.yml", f"workflow: {bad}")))
        self.assertEqual(release_gate.lines(config.parse(RULES))[0]["workflow"], "release.yml")

    def test_nothing_from_the_last_minute(self):
        gh = Hub([run(1, A, updated_at="2026-01-31T23:59:30Z")], {1: [gate(1), go(1)]})
        self.assertEqual(told(export(gh)), [("shipment.started", "api-1", None, None)])


class WatchNotice(unittest.TestCase):
    def test_the_watch_leaves_the_line_the_record_reads(self):
        from tests.test_watch import Clock, looks, W, N, U, RULES as WATCH_RULES
        from tests.test_release import Hub as ReleaseHub, HEAD
        for look, more, said in ((looks(W), [], "well"), (looks(N, N, W, W), ["--undo", "u"], "undone"), (looks(N, N, N, N), ["--undo", "u"], "undo-failed"),
                                 (looks(N), [], "not-undone"), (looks(U), [], "lost")):
            clock, out = Clock(), io.StringIO()
            env = {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t", "GITHUB_SHA": HEAD, "GITHUB_RUN_ID": "88"}
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                watch.main(["--line", "api", "--check", "c", *more], env, look, clock, clock.sleep, ReleaseHub(rules=WATCH_RULES))
            # (v0.124.0: an undo is also said to be starting, in a notice of its own title, before it starts)
            line = [x for x in out.getvalue().split("\n") if x.startswith(f"::notice title={watch.NOTICE}::")]
            self.assertEqual(line, [f"::notice title={watch.NOTICE}::line=api outcome={said}"])
            self.assertTrue(events.WATCH_SAID.match(line[0].split("::", 2)[2]))
            undoing = [x for x in out.getvalue().split("\n") if x.startswith(f"::notice title={watch.UNDOING}::")]
            self.assertEqual(undoing, [f"::notice title={watch.UNDOING}::line=api outcome=undoing"] if "--undo" in more and said != "not-undone" else [])
            self.assertTrue(all(events.WATCH_SAID.match(x.split("::", 2)[2]) for x in undoing))


class InTheReport(unittest.TestCase):
    NOW = datetime.datetime(2026, 1, 15, 14, 0, tzinfo=datetime.timezone.utc)

    def report(self, gh, rules=RULES):
        return status.gather(gh, config.parse(rules), now=self.NOW)

    def test_a_line_stopped_by_an_open_went_wrong_issue_says_so(self):
        gh = Hub([run(1, A)], {1: [gate(1), go(1)]})
        mark = release.wrong_mark("api", "watch-failed")
        gh.pages = lambda path, limit: [{"number": 17, "body": "x\n" + mark}, {"number": 18, "body": release.wrong_mark("other", "watch-failed")},
                                        {"number": 19, "body": mark, "pull_request": {}}] if path.startswith("issues?") else []
        report = self.report(gh)
        self.assertEqual(report["lines"][0]["stopped_by"], [{"number": 17, "kind": "watch-failed"}])
        self.assertIn("STOPPED NOW: nothing is released without a person while issue #17 (watch-failed) is open.", " ".join(status.render(report).split()))
        clear = self.report(Hub([run(1, A)], {1: [gate(1), go(1)]}))
        self.assertEqual(clear["lines"][0]["stopped_by"], [])
        self.assertNotIn("STOPPED NOW", status.render(clear))

    def test_where_the_line_stands_and_what_happened(self):
        gh = Hub([run(1, A), run(2, B)], {1: [gate(1), go(1)], 2: [gate(2), go(2, "skipped")]}, commits={f"compare/{A}...{B}": {"commits": [message("Risky (#8)")]}})
        report = self.report(gh)
        (line,) = report["lines"]
        self.assertEqual((line["line"], line["now"]["what"], line["released"], line["held"]), ("api", "held", 1, 1))
        text = status.render(report)
        self.assertIn("Releases on line api", text)
        self.assertIn("WAITING FOR A PERSON", text)
        self.assertIn("the release of #8 was held by the gate", text)
        self.assertIn("In the last 7 days: 1 released, 1 held.", text)

    def test_an_undone_release_is_said_first(self):
        watching = {"name": "watch", "conclusion": "failure", "id": 77}
        gh = Hub([run(1, A), run(2, B, "failure")], {1: [gate(1), go(1)], 2: [gate(2), go(2), watching]}, notes={77: [{"title": watch.NOTICE, "message": "line=api outcome=undone"}]},
                 commits={f"compare/{A}...{B}": {"commits": [message("Break it (#4)")]}})
        text = status.render(self.report(gh))
        self.assertIn("ago (#4): The watch found the live system unwell", " ".join(text.split()))
        self.assertIn("UNDONE", text)
        self.assertEqual(self.report(gh)["lines"][0]["now"]["carries"], self.report(gh)["lines"][0]["recent"][-1]["carries"])
        self.assertIn("The branch still holds that change", text)
        self.assertIn("Last released", text)

    def test_a_hold_is_not_hidden_by_an_earlier_run_that_ended_later(self):
        # Run 1 is let go and watched for a long while; run 2 is held meanwhile; run 1 then ends.
        gh = Hub([run(1, A, updated_at="2026-01-15T13:30:00Z"), run(2, B)], {1: [gate(1), go(1)], 2: [gate(2), go(2, "skipped")]})
        report = self.report(gh)
        self.assertEqual(report["lines"][0]["now"]["what"], "held")
        self.assertIn("WAITING FOR A PERSON", status.render(report))

    def test_a_line_with_no_release_yet_is_still_shown_and_not_called_unnamed(self):
        text = status.render(self.report(Hub([], {})))
        self.assertIn("Releases on line api", text)
        self.assertIn("No release is in the runs that were read.", text)
        self.assertNotIn("names its", text)

    def test_no_line_names_a_workflow(self):
        report = self.report(Hub([], {}), RULES.replace("    workflow: release.yml\n", ""))
        self.assertEqual(report["lines"], [])
        self.assertIn("and releases (no line", " ".join(status.render(report).split()))

    def test_releases_that_cannot_be_read_do_not_cost_the_report(self):
        class Broken(Hub):
            def get(self, path):
                if path.startswith("actions/"):
                    raise urllib.error.URLError("down")
                return super().get(path)
        report = self.report(Broken([], {}))
        self.assertIsNone(report["lines"])
        self.assertIn("The releases could not be read this time.", status.render(report))
        self.assertNotIn("names its", status.render(report))


class OnThePage(unittest.TestCase):
    def test_the_lines_news_newest_first_and_only_the_factorys_own_words(self):
        from factory import page
        watching = {"name": "watch", "conclusion": "failure", "id": 77}
        gh = Hub([run(1, A, event="workflow_dispatch"), run(2, B, "failure", html_url="javascript:alert(1)")], {1: [gate(1), go(1)], 2: [gate(2), go(2), watching]},
                 notes={77: [{"title": watch.NOTICE, "message": "line=api outcome=undone"}]}, commits={f"compare/{A}...{B}": {"commits": [message("Break it (#4)")]}})
        (line,) = page.releases(gh, config.parse(RULES))
        self.assertEqual([(i["k"], i["carries"], i["hand"], i["link"]) for i in line["items"]],
                         [("undone", [4], False, ""), ("released", [], True, "https://github.test/runs/1")])
        self.assertEqual(set(line["items"][0]), {"k", "t", "carries", "hand", "link"})

    def test_no_line_named_gives_none_listed_and_a_failed_read_gives_none(self):
        from factory import page
        self.assertEqual(page.releases(Hub([], {}), config.parse(RULES.replace("    workflow: release.yml\n", ""))), [])

        class Broken(Hub):
            def get(self, path):
                raise urllib.error.URLError("down")
        self.assertIsNone(page.releases(Broken([], {}), config.parse(RULES)))

    def test_the_page_carries_them(self):
        from factory import page
        text = page.render({"slug": "x", "repo": "example/shop", "note": "n", "recorded": "", "changes": [],
                            "lines": [{"line": "api", "items": [{"k": "held", "t": "2026-01-15T12:00:00Z", "carries": [4], "hand": False, "link": ""}]}]}, {})
        self.assertIn('"lines":[{"line":"api"', text)
        self.assertIn('id="rel"', text)


if __name__ == "__main__":
    unittest.main()
