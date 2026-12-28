"""What each release carries, when earlier runs of its line did not release (0.104.1).

A run carries the pull requests merged since the last release that landed, and also every one that the runs before
it on the same line carried and did not release: held by the gate, stopped before it, or a release that did not end
well. Before 0.104.1, on a line with no release yet, a hold then a release by hand credited the release with its own
commit's pull request alone, and the earlier one was shown held for ever. Everything here is made up, and nothing
is asked of the network: GitHub is the stand-in below."""
import datetime
import io
import unittest
import urllib.error

from factory import config, events, page, release, status
import made_up_http as httperror

A, B, C, D, E = ("a" * 40, "b" * 40, "c" * 40, "d" * 40, "e" * 40)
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
          unattended: false
  - id: web
    feeds: [web/**]
    workflow: web.yml
    stations:
      - gate:
          unattended: false
"""


def gate(n):
    return {"name": "gate / " + release.GATE_JOB, "conclusion": "success", "completed_at": f"2026-01-15T12:{n:02d}:10Z", "id": 1}


def go(line, n, conclusion="success", nothing=False):
    job = {"name": "gate / " + (release.go_job(line) if conclusion == "success" else release.GO_JOB + " (${{ inputs.line }})"),
           "conclusion": conclusion, "completed_at": f"2026-01-15T12:{n:02d}:20Z", "id": 2}
    if nothing:
        job["steps"] = [{"name": release.NOTHING_STEP, "conclusion": "success"}]
    return job


def held(line, n):
    return [gate(n), go(line, n, "skipped")]


def released(line, n):
    return [gate(n), go(line, n)]


def run(number, sha, conclusion="success", event="push"):
    return {"id": 1000 + number, "run_number": number, "status": "completed", "conclusion": conclusion, "head_branch": "main", "event": event,
            "head_sha": sha, "html_url": f"https://github.test/runs/{number}", "updated_at": f"2026-01-15T12:{number:02d}:40Z",
            "triggering_actor": {"login": "someone"}}


def merge(number):
    return {"commit": {"message": f"Merge pull request #{number} from example/branch-{number}\n\nwords"}}


class Hub:
    """GitHub, made up: each line's runs, each run's jobs, and the commits a comparison or a commit read finds."""
    repo = "example/shop"

    def __init__(self, runs, jobs, commits):
        self.runs, self.jobs, self.commits, self.asked = runs, jobs, commits, []

    def get(self, path):
        self.asked.append(path)
        if path.startswith("actions/workflows/"):
            workflow = path.split("/")[2]
            return {"workflow_runs": self.runs.get(workflow, [])}
        if path.startswith("actions/runs/"):
            return {"jobs": self.jobs[int(path.split("/")[2]) - 1000]}
        if path.startswith("check-runs/"):
            return []                                                  # no notice from a watch
        if path.startswith("compare/") or path.startswith("commits/"):
            found = self.commits.get(path)
            if found is None:
                raise httperror.HTTPError("u", 404, "x", {}, io.BytesIO(b""))
            return found
        raise AssertionError(path)

    def pages(self, path, limit):
        return []


def export(gh):
    return events.export_releases(gh, config.parse(RULES), recorded=RECORDED)


def said(found, line="api"):
    return [(e["type"], e.get("carries")) for e in found if e["line"] == line]


class Carried(unittest.TestCase):
    def test_a_new_line_held_twice_then_released_by_hand_credits_both(self):
        # A line with no release before it: a merge held, a second merge held, then a person releases the second commit.
        gh = Hub({"release.yml": [run(3, B, event="workflow_dispatch"), run(2, B), run(1, A)]},
                 {1: held("api", 1), 2: held("api", 2), 3: released("api", 3)},
                 {f"commits/{A}": {"commit": {"message": "Merge pull request #5 from example/x"}}, f"commits/{B}": merge(7)})
        found = export(gh)
        self.assertEqual(said(found), [("shipment.held", [5]), ("shipment.held", [5, 7]), ("shipment.started", [5, 7]), ("shipment.landed", None)])
        self.assertEqual([p for e in found for p in events.problems(e)], [])
        # And the reading made from it: the line stands released, with both; nothing is held.
        cfg = config.parse(RULES)
        lines = status.release_lines(gh, cfg, "2026-01-01T00:00:00Z", RECORDED, datetime.datetime(2026, 2, 1, tzinfo=datetime.timezone.utc), batch=False)
        api = next(ln for ln in lines if ln["line"] == "api")
        self.assertEqual((api["now"]["what"], api["now"]["carries"], api["last_released"]["carries"]), ("released", [5, 7], [5, 7]))
        self.assertTrue(api["now"]["by_hand"])

    def test_no_request_is_added(self):
        gh = Hub({"release.yml": [run(3, B, event="workflow_dispatch"), run(2, B), run(1, A)]},
                 {1: held("api", 1), 2: held("api", 2), 3: released("api", 3)}, {f"commits/{A}": merge(5), f"commits/{B}": merge(7)})
        export(gh)
        self.assertEqual(sorted(p for p in gh.asked if p.startswith(("compare/", "commits/"))), [f"commits/{A}", f"commits/{B}"])

    def test_a_hold_then_a_release_by_push(self):
        gh = Hub({"release.yml": [run(2, B), run(1, A)]}, {1: held("api", 1), 2: released("api", 2)}, {f"commits/{A}": merge(5), f"commits/{B}": merge(7)})
        self.assertEqual(said(export(gh)), [("shipment.held", [5]), ("shipment.started", [5, 7]), ("shipment.landed", None)])

    def test_a_release_that_failed_after_the_gate_is_carried_by_the_next(self):
        failed = [gate(1), go("api", 1), {"name": "release / production", "conclusion": "failure", "id": 5}]
        gh = Hub({"release.yml": [run(2, B), run(1, A, "failure")]}, {1: failed, 2: released("api", 2)}, {f"commits/{A}": merge(5), f"commits/{B}": merge(7)})
        self.assertEqual(said(export(gh)), [("shipment.started", [5]), ("station.finished", None), ("shipment.started", [5, 7]), ("shipment.landed", None)])

    def test_a_run_stopped_before_the_gate_is_carried_by_the_next(self):
        stopped = [{"name": "release / staging", "conclusion": "failure"}]
        gh = Hub({"release.yml": [run(2, B), run(1, A, "failure")]}, {1: stopped, 2: released("api", 2)}, {f"commits/{A}": merge(5), f"commits/{B}": merge(7)})
        self.assertEqual(said(export(gh)), [("station.finished", [5]), ("shipment.started", [5, 7]), ("shipment.landed", None)])

    def test_two_lines_do_not_lend_each_other_their_holds(self):
        gh = Hub({"release.yml": [run(2, B), run(1, A)], "web.yml": [run(12, D), run(11, C)]},
                 {1: held("api", 1), 2: released("api", 2), 11: held("web", 11), 12: released("web", 12)},
                 {f"commits/{A}": merge(5), f"commits/{B}": merge(7), f"commits/{C}": merge(20), f"commits/{D}": merge(21)})
        found = export(gh)
        self.assertEqual(said(found, "api"), [("shipment.held", [5]), ("shipment.started", [5, 7]), ("shipment.landed", None)])
        self.assertEqual(said(found, "web"), [("shipment.held", [20]), ("shipment.started", [20, 21]), ("shipment.landed", None)])

    def test_a_run_with_nothing_to_release_empties_what_is_carried(self):
        # The gate counts from a run that found nothing to release, as it always has: what was held before it is not carried on.
        gh = Hub({"release.yml": [run(3, C), run(2, B), run(1, A)]},
                 {1: held("api", 1), 2: [gate(2), go("api", 2, nothing=True)], 3: released("api", 3)},
                 {f"commits/{A}": merge(5), f"commits/{B}": merge(6), f"compare/{B}...{C}": {"commits": [merge(7)]}})
        self.assertEqual(said(export(gh)), [("shipment.held", [5]), ("shipment.started", [7]), ("shipment.landed", None)])

    def test_after_a_release_nothing_changes_and_nothing_is_counted_twice(self):
        # A release that landed, then a hold, then a release: the comparison with the last release already holds the
        # held pull request; it is carried once, in order, as before 0.104.1.
        gh = Hub({"release.yml": [run(4, D), run(3, C), run(2, B), run(1, A)]},
                 {1: released("api", 1), 2: held("api", 2), 3: held("api", 3), 4: released("api", 4)},
                 {f"commits/{A}": merge(3), f"compare/{A}...{B}": {"commits": [merge(5)]},
                  f"compare/{A}...{C}": {"commits": [merge(5), merge(6)]}, f"compare/{A}...{D}": {"commits": [merge(5), merge(6), merge(4), merge(8)]}})
        self.assertEqual(said(export(gh)), [("shipment.started", [3]), ("shipment.landed", None), ("shipment.held", [5]), ("shipment.held", [5, 6]),
                                            ("shipment.started", [4, 5, 6, 8]), ("shipment.landed", None)])


class RecordPage(unittest.TestCase):
    def test_the_record_page_reads_the_release_with_both(self):
        gh = Hub({"release.yml": [run(3, B, event="workflow_dispatch"), run(2, B), run(1, A)]},
                 {1: held("api", 1), 2: held("api", 2), 3: released("api", 3)}, {f"commits/{A}": merge(5), f"commits/{B}": merge(7)})
        api = next(ln for ln in page.releases(gh, config.parse(RULES)) if ln["line"] == "api")
        self.assertEqual([(i["k"], i["carries"], i["hand"]) for i in api["items"]], [("released", [5, 7], True), ("held", [5, 7], False), ("held", [5], False)])


if __name__ == "__main__":
    unittest.main()
