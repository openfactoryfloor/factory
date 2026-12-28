"""The starter files a new project copies: they must at least be readable, and the guide's example must be accepted."""
import pathlib
import unittest

import yaml

from factory import config, release_gate

ROOT = pathlib.Path(__file__).resolve().parents[1]


class Starters(unittest.TestCase):
    def test_every_starter_workflow_is_yaml_with_jobs(self):
        found = sorted((ROOT / "starter").glob("*.yml"))
        self.assertGreaterEqual(len(found), 6)
        for path in found:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            self.assertIsInstance(data, dict, path.name)
            if path.name != "factory.yml":
                self.assertTrue(data.get("jobs"), path.name)

    def test_the_release_starter_releases_only_on_go_and_fails_until_it_is_filled_in(self):
        jobs = yaml.safe_load((ROOT / "starter/factory-release.yml").read_text(encoding="utf-8"))["jobs"]
        self.assertEqual(jobs["production"]["if"], "needs.gate.outputs.go == 'true'")
        self.assertEqual(jobs["production"]["needs"], "gate")
        for name in ("staging", "production"):
            self.assertIn("exit 1", jobs[name]["steps"][0]["run"], name)

    def test_the_starter_scripts_do_not_answer_well_until_written(self):
        check = (ROOT / "starter/scripts/live_check.sh").read_text(encoding="utf-8")
        undo = (ROOT / "starter/scripts/undo_release.sh").read_text(encoding="utf-8")
        self.assertIn("\nexit 3\n", check)               # could not tell: never "well", never "not well"
        self.assertIn("\nexit 1\n", undo)

    def test_replacing_the_commit_placeholder_everywhere_changes_only_the_pins(self):
        # The guides say "replace COMMIT". A search and replace must change only the places that pin the version, and
        # leave the instructions in the comments as they were, and no placeholder behind.
        sha = "0123456789abcdef0123456789abcdef01234567"
        pins = ("uses: openfactoryfloor/factory/.github/workflows/", "factory_ref: ", "ref: ")
        seen = 0
        for path in sorted((ROOT / "starter").rglob("*")):
            if not path.is_file():
                continue
            before = path.read_text(encoding="utf-8")
            after = before.replace("COMMIT", sha)
            self.assertNotIn("COMMIT", after, path.name)
            for old, new in zip(before.splitlines(), after.splitlines()):
                if old == new:
                    continue
                seen += 1
                code = new.split(" #")[0].strip()
                self.assertFalse(new.lstrip().startswith("#"), f"{path.name}: a comment says COMMIT: {old.strip()}")
                self.assertTrue(code.endswith(sha) and any(p in code for p in pins), f"{path.name}: {old.strip()}")
            if path.suffix == ".yml":
                yaml.safe_load(after)
        self.assertGreaterEqual(seen, 16)          # two in each of six starters, five in the release's, one in its watch's

    def test_the_release_guides_example_line_is_accepted(self):
        doc = (ROOT / "docs/SETUP_RELEASE.md").read_text(encoding="utf-8")
        snippet = doc[doc.index("```yaml\nlines:") + 8:]
        snippet = snippet[:snippet.index("```")]
        cfg = config.parse((ROOT / "starter/factory.yml").read_text(encoding="utf-8") + "\n" + snippet)
        line, = release_gate.lines(cfg)
        self.assertEqual((line["workflow"], line["watch"], line["gate"]["unattended"]), ("release.yml", "release-watch.yml", False))


WORKFLOWS = ROOT / ".github/workflows"
PULL_REQUEST = "factory-pull-request"
# The workflows that start after the pull request workflow has finished, and the reusable ones they call.
AFTER = [ROOT / "starter" / n for n in ("factory-gate.yml", "factory-reviewer.yml", "factory-leftovers.yml")] + \
        [WORKFLOWS / n for n in ("gate.yml", "review.yml")]
CALLED = [WORKFLOWS / n for n in ("review-gate.yml", "reviewer.yml", "hopper-leftovers.yml")]
# What the old trigger listened for: the gate, the reviewer and the leftovers together.
OLD_TYPES = {"opened", "synchronize", "reopened", "ready_for_review", "edited", "closed"}


def load(path):
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["on"] = data.pop(True, data.get("on"))      # YAML 1.1 reads the key `on` as true
    return data


def strings(node, where=()):
    """Every string in a parsed workflow, with the keys that lead to it."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield from strings(v, where + (k,))
    elif isinstance(node, list):
        for v in node:
            yield from strings(v, where)
    elif isinstance(node, str):
        yield where, node


class PullRequestWorkflow(unittest.TestCase):
    """The first of the two workflows. On a fork's pull request it is the fork's own copy that runs, so what keeps it
    harmless is that it can do nothing: no secret, no token that can write, no checkout, no action, one step."""

    COPIES = (ROOT / "starter/factory-pull-request.yml", WORKFLOWS / "factory-pull-request.yml")

    def test_it_starts_on_pull_request_for_everything_the_old_trigger_listened_for(self):
        for path in self.COPIES:
            data = load(path)
            self.assertEqual(data["name"], PULL_REQUEST, path)
            self.assertEqual(list(data["on"]), ["pull_request"], path)
            self.assertEqual(set(data["on"]["pull_request"]["types"]), OLD_TYPES, path)

    def test_it_has_no_secret_no_write_token_no_checkout_and_one_step(self):
        for path in self.COPIES:
            data = load(path)
            text = str(data)                              # what GitHub reads, without the comments
            self.assertEqual(data["permissions"], {}, path)
            self.assertNotIn("secrets", text, path)
            self.assertNotIn("uses:", text, path)
            self.assertNotIn("checkout", text.lower(), path)
            (job,) = data["jobs"].values()
            self.assertNotIn("permissions", job, path)
            (step,) = job["steps"]
            self.assertEqual(set(step), {"run"}, path)
            self.assertNotIn("${{", step["run"], path)
            # The one expression is GitHub's word for what happened, in the run's name.
            self.assertEqual([s for _, s in strings(data) if "${{" in s], ["pull request ${{ github.event.action }}"], path)

    def test_this_repositorys_copy_is_the_starter(self):
        self.assertEqual(*(load(p) for p in self.COPIES))


class AfterThePullRequestWorkflow(unittest.TestCase):
    def test_each_starts_when_the_pull_request_workflow_completes(self):
        for path in AFTER:
            on = load(path)["on"]
            self.assertEqual(on["workflow_run"], {"workflows": [PULL_REQUEST], "types": ["completed"]}, path.name)

    def test_the_starters_no_longer_use_pull_request_target(self):
        for path in AFTER[:3]:
            self.assertNotIn("pull_request_target", load(path)["on"], path.name)

    def test_nothing_from_the_finished_run_reaches_a_command_an_input_or_an_environment(self):
        # What a workflow_run event says may be a fork's to choose (its branch, its title). It may be compared in an
        # `if:` or group runs in `concurrency`, which evaluate nothing it says; it is never put where it is run, passed
        # on, or handed to a program. The programs read the event from the runner's file and check it themselves.
        allowed = {"if": ("github.event.workflow_run.display_title == 'pull request closed'",
                          "github.event_name == 'workflow_run'", "github.event_name != 'workflow_run'"),
                   "group": ("github.event.workflow_run.head_sha",)}
        allowed["if"] += ("github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'",
                          # v0.122.0: the run's title compared, as a hint, to skip a run that cannot change anything
                          "github.event.workflow_run.display_title != 'pull request closed'",
                          "github.event.workflow_run.display_title != 'pull request edited'")
        for path in AFTER + CALLED:
            for where, text in strings(load(path)):
                if "workflow_run" not in text or where[-1] in ("workflows", "description"):
                    continue
                with self.subTest(path=path.name, where=where):
                    self.assertIn(where[-1], allowed, text)
                    rest = text
                    for ok in allowed[where[-1]]:
                        rest = rest.replace(ok, "")
                    self.assertNotIn("workflow_run", rest)

    def test_no_command_line_holds_an_expression_and_no_pull_requests_code_is_checked_out(self):
        for path in AFTER + CALLED:
            data = load(path)
            self.assertNotIn("pull_request.head", str(data), path.name)
            for where, value in strings(data):
                if where[-1] == "run":
                    self.assertNotIn("${{", value, (path.name, value))
            for job in (data.get("jobs") or {}).values():
                for step in job.get("steps") or []:
                    if str(step.get("uses", "")).startswith("actions/checkout@"):
                        self.assertEqual((step["with"]["repository"], step["with"]["persist-credentials"]),
                                         ("openfactoryfloor/factory", False), path.name)

    def test_the_pull_request_is_found_through_the_api_when_started_by_workflow_run(self):
        gate = load(WORKFLOWS / "review-gate.yml")["jobs"]["gate"]
        new = [s for s in gate["steps"] if s.get("if") == "github.event_name == 'workflow_run'"]
        self.assertEqual([s["run"] for s in new], ['python3 -m factory.review_gate --from-event --context "$CONTEXT"'])
        self.assertNotIn("PR_NUMBER", new[0]["env"])
        reviewer = load(WORKFLOWS / "reviewer.yml")["jobs"]
        self.assertEqual(reviewer["find"]["steps"][-1]["run"], "python3 -m factory.from_run --state open --skip edited,closed")
        self.assertEqual(reviewer["find"]["permissions"], {"contents": "read", "pull-requests": "read"})
        self.assertNotIn("secrets", str(reviewer["find"]))
        leftovers = load(WORKFLOWS / "hopper-leftovers.yml")["jobs"]["leftovers"]["steps"]
        self.assertEqual(leftovers[-1]["run"], "python3 -m factory.leftovers --from-event")

    def test_a_caller_started_the_old_way_is_served_as_before(self):
        gate = load(WORKFLOWS / "review-gate.yml")
        self.assertIn("github.event_name == 'pull_request_target'", gate["jobs"]["gate"]["if"])
        old = [s for s in gate["jobs"]["gate"]["steps"]
               if s.get("if") == "github.event_name == 'pull_request_target' || github.event_name == 'issue_comment'"]
        self.assertEqual([s["run"] for s in old], ['python3 -m factory.review_gate --pr "$PR_NUMBER" --context "$CONTEXT"'])
        self.assertEqual(set(gate["on"]["workflow_call"]["inputs"]), {"context", "factory_ref", "sweep_limit"})
        self.assertNotIn("required", str(gate["on"]["workflow_call"]["inputs"]))
        reviewer = load(WORKFLOWS / "reviewer.yml")
        console = {"claude_organization_id", "claude_service_account_id", "claude_federation_rule_id", "claude_workspace_id"}
        self.assertEqual(set(reviewer["on"]["workflow_call"]["inputs"]), {"factory_ref", "context", "pr", "force", "model", "wait_minutes", "builder_workflow"} | console)
        self.assertFalse([n for n in console if reviewer["on"]["workflow_call"]["inputs"][n].get("required")])     # 0.119.0, optional
        self.assertIn("github.event_name != 'workflow_run'", reviewer["jobs"]["review"]["if"])
        leftovers = load(WORKFLOWS / "hopper-leftovers.yml")
        self.assertEqual(leftovers["on"]["workflow_call"]["inputs"]["pr"]["type"], "number")
        given = [s for s in leftovers["jobs"]["leftovers"]["steps"] if s.get("if") == "inputs.pr != 0"]
        self.assertEqual([s["run"] for s in given], ['python3 -m factory.leftovers --pr "$PR"'])


class Sweep(unittest.TestCase):
    def test_the_starter_sweeps_daily_this_public_repository_every_half_hour_and_both_by_hand(self):
        # v0.122.0: the starter daily, to spare a private repository's minutes (docs/COST.md#minutes); this public
        # repository's own gate, which costs nothing, keeps its half-hourly sweep
        for path, cron in ((ROOT / "starter/factory-gate.yml", "11 5 * * *"), (WORKFLOWS / "gate.yml", "11,41 * * * *")):
            on = load(path)["on"]
            self.assertEqual(on["schedule"], [{"cron": cron}], path.name)
            self.assertIn("workflow_dispatch", on, path.name)

    def test_the_reusable_gate_sweeps_only_on_a_schedule_or_by_hand_and_can_only_set_statuses(self):
        gate = load(WORKFLOWS / "review-gate.yml")
        steps = [s for s in gate["jobs"]["gate"]["steps"] if "--sweep" in s.get("run", "")]
        self.assertEqual([s["if"] for s in steps], ["github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'"])
        self.assertNotIn("PR_NUMBER", steps[0]["env"])
        self.assertEqual(gate["permissions"], {"statuses": "write", "pull-requests": "read", "contents": "read"})
        self.assertEqual(gate["on"]["workflow_call"]["inputs"]["sweep_limit"]["default"], 20)

    def test_nothing_else_starts_on_a_schedule(self):
        for path in (ROOT / "starter/factory-reviewer.yml", ROOT / "starter/factory-leftovers.yml", WORKFLOWS / "review.yml"):
            self.assertNotIn("schedule", load(path)["on"], path.name)


if __name__ == "__main__":
    unittest.main()
