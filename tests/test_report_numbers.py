"""The status report's numbers per merged change (0.132.0; docs/STATUS.md, "The numbers"): each a figure worked
out from what the report already reads (and one list of runs), or plainly "not recorded here", never a zero
that only means nothing was written down."""
import io
import json
import subprocess
import unittest

from factory import config, events, status
import made_up_http as httperror
from test_events import A, B, RULES, pull
from test_status import NOW, Hub
from test_transit import NODE, constant, function

BOT_AUTHOR = {"login": "github-actions[bot]", "type": "Bot"}
PERSON = {"login": "alice", "type": "User"}


def merged(n, opened="2026-01-15T10:00:00Z", at="2026-01-15T12:00:00Z", item=None, body=""):
    pr = {**pull(n, state="closed", merged_at=at, closed_at=at), "created_at": opened, "body": body}
    if item is not None:
        pr["head"] = {"sha": A, "ref": f"factory/item-{item}", "repo": {"full_name": "example/shop"}}
    return pr


def written(sha, author):
    return {"sha": sha, "author": author, "commit": {"committer": {"date": "2026-01-15T11:00:00Z"}}}


def run(ident, number, started, ended, **more):
    return {"id": ident, "status": "completed", "path": ".github/workflows/ci.yml", "event": "pull_request", "pull_requests": [{"number": number}] if number else [],
            "run_started_at": started, "created_at": started, "updated_at": ended, **more}


def report(gh, rules=RULES, days=7, remembered=None):
    return status.gather(gh, config.parse(rules), days, NOW, **({"keep_events": True, "remembered": remembered} if remembered is not None else {}))


class Numbers(unittest.TestCase):
    def floor(self):
        prs = [merged(1, item=5), merged(2, item=6), merged(3, body="Reverts example/shop#2\n\nIt broke checkout."),
               merged(4, opened="2025-12-01T10:00:00Z")]      # opened before the days: its minutes are not counted
        gh = Hub(prs, commits={1: [written(A, BOT_AUTHOR)], 2: [written(A, BOT_AUTHOR), written(B, PERSON)]})
        gh.runs = [run(10, 1, "2026-01-15T10:00:00Z", "2026-01-15T10:10:00Z"), run(11, 2, "2026-01-15T10:00:00Z", "2026-01-15T10:20:00Z"),
                   run(12, 4, "2026-01-15T10:00:00Z", "2026-01-15T11:00:00Z"),
                   # started after another workflow: the reviewer after #1's tests ended (tied to #1 by them), and a gate
                   # after the reviewer (tied the same way, one step on)
                   run(13, None, "2026-01-15T10:10:30Z", "2026-01-15T10:14:00Z", event="workflow_run", path=".github/workflows/factory-reviewer.yml"),
                   run(14, None, "2026-01-15T10:14:20Z", "2026-01-15T10:15:00Z", event="workflow_run", path=".github/workflows/factory-gate.yml"),
                   # the builder, started for item 6: it revised #2
                   run(15, None, "2026-01-15T11:00:00Z", "2026-01-15T11:08:00Z", event="workflow_dispatch", path=".github/workflows/factory-builder.yml",
                       display_title="build item 6", head_branch="main"),
                   # after another workflow, but two changes' runs ended just before it: tied to neither
                   run(16, 1, "2026-01-15T11:30:00Z", "2026-01-15T11:31:00Z"), run(17, 2, "2026-01-15T11:30:00Z", "2026-01-15T11:31:00Z"),
                   run(18, None, "2026-01-15T11:31:30Z", "2026-01-15T11:36:00Z", event="workflow_run", path=".github/workflows/factory-reviewer.yml")]
        return gh

    def test_each_number_from_what_the_report_reads(self):
        found = report(self.floor())["numbers"]
        self.assertEqual(found["merged"], 4)
        # #1: 10 + 4 (its reviewer) + 1 (its gate) + 1; #2: 20 + 8 (the builder's run for item 6) + 1; #3 had no run
        # tied to it, and is left out, not averaged in as nought; #4 was opened before the days.
        self.assertEqual(found["minutes"]["value"], 22.5)
        self.assertEqual((found["minutes"]["changes"], found["minutes"]["left_out"]), (2, 1))
        self.assertEqual(found["minutes"]["untied_minutes"], 5)      # the run after two changes' runs, and nothing else
        self.assertEqual(found["undone"]["undone"], [2])          # reverted by a merged change in GitHub's own words
        self.assertEqual(found["undone"]["value"], 0.25)
        self.assertEqual(found["builder_alone"], {"value": 0.5, "changes": 2, "builder_only": 1, "not_read": 0})
        self.assertEqual(found["send_backs"]["value"], 0)         # a review station records them, and none was recorded
        self.assertIsNone(found["model_calls"]["value"])
        self.assertIn("cost report", found["model_calls"]["why"])

    def test_the_report_says_them_and_says_what_is_not_recorded(self):
        text = " ".join(status.render(report(self.floor())).split())
        self.assertIn("Per merged change (4 merged)", text)
        self.assertIn("Machine minutes: at least 22.5 each, over the 2 changes opened and merged in these days (1 with no run tied to it left out). "
                      "5 minutes of runs were tied to no change, and some may be theirs.", text)
        self.assertIn("Model calls: not recorded here:", text)
        self.assertIn("Send-backs: 0 each (0 recorded send-backs). Only recorded send-backs count.", text)
        self.assertIn("Undone later: 25% (1 of 4: #2), by a merged revert.", text)
        self.assertIn("Builder's changes merged with every commit from its own account (github-actions[bot]): 50% (1 of 2).", text)

    def test_the_runs_are_one_question_a_hundred(self):
        gh = self.floor()
        report(gh)
        # (0.144.0) in two spans whose addresses stay the same, today's and the days before (status.run_spans), so that
        # GitHub can answer "not modified": one question a hundred runs in each
        self.assertEqual(len([p for p in gh.asked if p.startswith("actions/runs?")]), 2)

    def test_a_revert_of_another_project_or_unmerged_is_not_an_undo(self):
        prs = [merged(1), merged(2, body="Reverts example/other#1"), {**pull(3, state="closed", closed_at="2026-01-15T12:00:00Z"), "body": "Reverts example/shop#1"}]
        self.assertEqual(report(Hub(prs))["numbers"]["undone"]["undone"], [])

    def test_runs_github_will_not_list_are_not_recorded_here_and_the_rest_stands(self):
        gh = self.floor()
        real = gh.get

        def get(path):
            if path.startswith("actions/runs?"):
                raise httperror.HTTPError("u", 403, "no", {}, io.BytesIO(b""))
            return real(path)
        gh.get = get
        found = report(gh)["numbers"]
        self.assertIsNone(found["minutes"]["value"])
        self.assertIn("not recorded here", found["minutes"]["why"])
        self.assertEqual(found["undone"]["undone"], [2])

    def test_no_review_station_means_send_backs_are_not_recorded_here(self):
        rules = RULES.replace("  - station: qa\n    uses: independent-review\n", "  - station: qa\n    uses: checks\n    require: [other]\n")
        rules = "\n".join(line for line in rules.splitlines() if not line.startswith(("    standard:", "    skip_when_only:", "    automatic:", "      account:")))
        found = report(self.floor(), rules)["numbers"]
        self.assertIsNone(found["send_backs"]["value"])
        self.assertIn("names no review station", found["send_backs"]["why"])

    def test_nothing_merged_says_so_and_asks_for_no_runs(self):
        gh = Hub([pull(7)])
        found = report(gh)
        self.assertEqual(found["numbers"]["merged"], 0)
        self.assertNotIn("Per merged change", status.render(found))
        self.assertFalse([p for p in gh.asked if p.startswith("actions/runs?")])

    def test_only_changes_opened_before_the_days_ask_for_no_runs(self):
        gh = Hub([merged(4, opened="2025-12-01T10:00:00Z")])
        found = report(gh)["numbers"]
        self.assertIn("opened before them", found["minutes"]["why"])
        self.assertFalse([p for p in gh.asked if p.startswith("actions/runs?")])

    def test_who_wrote_the_commits_is_remembered_with_a_settled_change(self):
        long_ago = "2026-01-15T06:00:00Z"
        prs = [{**merged(1, item=5, at=long_ago), "updated_at": "u1"}]
        memory = {}
        report(Hub(prs, commits={1: [written(A, BOT_AUTHOR)]}), remembered=memory)
        self.assertEqual(memory[1][3], {"builder": 1, "others": 0, "whole": True, "pushed": False})      # (0.138.0) and whether its head carries the builder's mark, read with the gate's statuses
        again = Hub(prs, commits={1: [written(A, PERSON)]})       # not asked again: what was read stands
        found = report(again, remembered=memory)["numbers"]
        self.assertFalse([p for p in again.asked if p.startswith("pulls/1/")])
        self.assertEqual(found["builder_alone"]["builder_only"], 1)
        # What was remembered before commit authors were (three parts) is read once more.
        old = {1: memory[1][:3], "rules": memory["rules"]}
        third = Hub(prs, commits={1: [written(A, BOT_AUTHOR)]})
        report(third, remembered=old)
        self.assertTrue([p for p in third.asked if p.startswith("pulls/1/")])


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class OnTheFloor(unittest.TestCase):
    """The Merge station's window carries the same numbers, from the reading the page already has."""

    def rows(self, numbers):
        script = constant("plural") + "\n" + function("numberRows") + "\nlet state = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n" \
            + "process.stdout.write(JSON.stringify(numberRows()));"
        done = subprocess.run([NODE, "-e", script], input=json.dumps({"numbers": numbers}), capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        return dict(json.loads(done.stdout))

    def test_figures_and_the_reasons_they_are_not_recorded(self):
        found = report(Numbers.floor(None))["numbers"]
        rows = self.rows(found)
        self.assertEqual(rows["Merged in these days"], "4 changes")
        self.assertEqual(rows["Machine minutes each"], "at least 22.5, over the 2 changes opened and merged in these days (1 with no run tied to it left out); "
                                                       "5 minutes of runs were tied to no change, and some may be theirs")
        self.assertTrue(rows["Model calls each"].startswith("not recorded here"))
        self.assertEqual(rows["Undone later"], "25% (1 of 4)")
        self.assertEqual(rows["Builder's changes, every commit from its own account"], "50% (1 of 2)")

    def test_nothing_merged_adds_no_rows(self):
        self.assertEqual(self.rows({"merged": 0}), {})


class FollowersInDoubt(unittest.TestCase):
    """#211's second look: any run that ended just before a run started after another workflow, tied or not, is a
    reason for doubt: it may be the one that started it."""

    def test_an_untied_run_in_the_window_leaves_it_untied(self):
        from factory import cost
        tied_one = run(1, 7, "2026-01-15T10:00:00Z", "2026-01-15T10:10:00Z")
        schedule = {**run(2, None, "2026-01-15T10:00:00Z", "2026-01-15T10:10:10Z"), "event": "schedule"}
        after = run(3, None, "2026-01-15T10:10:20Z", "2026-01-15T10:12:00Z", event="workflow_run")
        found = [[tied_one, 7], [schedule, None], [after, None]]
        cost.follow(found)
        self.assertIsNone(found[2][1])
        alone = [[tied_one, 7], [after, None]]
        cost.follow(alone)
        self.assertEqual(alone[1][1], 7)


class CommitAuthors(unittest.TestCase):
    def test_only_the_workflow_account_by_login_and_type_is_the_builder(self):
        said = events.commit_authors([written(A, BOT_AUTHOR), written(B, PERSON), written(B, None), written(B, {"login": "github-actions[bot]", "type": "User"})])
        self.assertEqual(said, {"builder": 1, "others": 3, "whole": True})
        self.assertFalse(events.commit_authors([written(A, BOT_AUTHOR)] * events.MAX_COMMITS)["whole"])


if __name__ == "__main__":
    unittest.main()
