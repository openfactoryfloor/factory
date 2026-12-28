"""The merger run exactly as its workflows run it (v0.120.3; docs/MERGING.md, "Who judges the review"): each step's
commands and environment are read from .github/workflows/merger.yml and merger-with-pass.yml, the secrets and inputs
from the starter caller files, so a test can never give the merger something the real workflow does not. Against a
made-up GitHub serving the real shape met on 24 December 2026: one changed file (a code change, not high risk), the automatic reviewer's signed passing
record, the gate green. Nothing leaves the machine."""
import contextlib
import io
import os
import pathlib
import re
import shlex
import tempfile
import unittest
import urllib.error
from unittest import mock

import yaml

from factory import config, merger, review_gate
import made_up_http as httperror

ROOT = pathlib.Path(__file__).resolve().parent.parent
REPO, NUMBER, HEAD = "example-org/shop", 2, "9" * 40
KEY = "k" * 64                                             # a made-up FACTORY_REVIEWER_KEY
BOT = "github-actions[bot]"
RULES = ("spec: factory/0.1\nintake:\n  - station: qa\n    uses: independent-review\n    automatic: {account: 'github-actions[bot]'}\n"
         "merge_by_itself: everything\n")


def signed(verdict="pass", sha=HEAD, key=KEY):
    return f"<!-- independent-review sha={sha} verdict={verdict} -->\n{review_gate.proof_line(key, REPO, NUMBER, sha, verdict)}\nAutomatic review"


class GitHub:
    """GitHub, made up, as the merger and the gate's own evaluate_one read it, for one pull request."""

    def __init__(self, comments, shared=None):
        self.state = shared or {"pr": {"number": NUMBER, "state": "open", "draft": False, "node_id": "PR_2", "auto_merge": None,
                                       "user": {"login": "owner-person"}, "mergeable_state": "blocked",
                                       "base": {"ref": "main", "sha": "1" * 40, "repo": {"id": 1, "default_branch": "main"}},
                                       "head": {"sha": HEAD, "repo": {"id": 1}}},
                                "comments": comments, "armed": [], "merged": [],
                                # the default branch's rules: our own ruleset, which the builder's account cannot bypass
                                "rules": [{"type": "pull_request", "ruleset_id": 9}, {"type": "required_status_checks", "ruleset_id": 9}],
                                "rulesets": {9: {"enforcement": "active", "current_user_can_bypass": "never"}},
                                # (as real GitHub reads a branch held by rulesets alone, 24 December 2026: "protected": true, its classic
                                # protection not enabled, and its protection read "404 Branch not protected")
                                "classic": False,
                                # the gate's own status on the head, set by GitHub Actions
                                "statuses": [{"context": "independent-review", "state": "success", "creator": {"login": BOT}}]}
        self.repo = REPO
        self.remaining = 950                     # (as GitHub's x-ratelimit-remaining says, of the workflow token's 1,000 an hour)

    def builder(self):
        return GitHub(None, shared=self.state)

    def get(self, path):
        if path.startswith("collaborators/"):
            if path.startswith("collaborators/owner-person/"):
                return {"permission": "admin"}
            raise httperror.HTTPError(path, 404, "Not Found", None, None)     # (as GitHub: the workflow's bot is no collaborator)
        if path == f"pulls/{NUMBER}":
            return dict(self.state["pr"])
        if path.startswith("commits/") and path.endswith("/statuses"):
            return list(self.state["statuses"])
        if path.startswith("commits/"):
            return {"commit": {"committer": {"date": "2026-12-24T09:00:00Z"}}}
        if path == "rules/branches/main":
            return list(self.state["rules"])[:30]                                # (as GitHub: one page, thirty, when read as one)
        if path == "branches/main":
            if self.state.get("shown"):                                         # (v0.120.6: the branch's own answer, as given)
                return self.state["shown"]
            return {"name": "main", "protected": True, "protection": {"enabled": self.state["classic"], "required_status_checks": {
                "checks": [], "contexts": [], "enforcement_level": "non_admins" if self.state["classic"] else "off"}}}
        if path.startswith("rulesets/"):
            found = self.state["rulesets"].get(int(path.split("/")[1]))
            if found is None:
                raise httperror.HTTPError(path, 404, "Not Found", None, None)
            return dict(found)
        if path == "branches/main/protection":
            if not self.state["classic"]:
                raise httperror.HTTPError(path, 404, "Not Found", None, io.BytesIO(b'{"message": "Branch not protected"}'))
            raise httperror.HTTPError(path, 403, "Forbidden", None, None)       # (classic protection: shown to administrators alone)
        raise AssertionError(path)

    def pages(self, path, limit):
        if path == f"pulls/{NUMBER}/files":
            return [{"filename": "src/app.py", "status": "added", "sha": "2" * 40}]
        if path == f"issues/{NUMBER}/comments":
            return [{"id": i, "user": {"login": BOT, "type": "Bot"}, "author_association": "NONE", "created_at": "2026-12-24T09:05:00Z",
                     "body": body} for i, body in enumerate(self.state["comments"])]
        if path.startswith("pulls?state=open"):
            return [dict(self.state["pr"])]
        if path == "rules/branches/main":                                       # (as GitHub: a hundred a page, every page read)
            return list(self.state["rules"])[:limit]
        raise AssertionError(path)

    def request_once(self, method, path, body):
        """The REST merge, as GitHub answers it: merged only when clean and at exactly the head given."""
        import json
        pr = self.state["pr"]
        if method != "PUT" or path != f"pulls/{NUMBER}/merge":
            raise AssertionError((method, path))
        if pr.get("mergeable_state") != "clean" or body.get("sha") != pr["head"]["sha"]:
            raise httperror.HTTPError(path, 405, "Method Not Allowed", None, io.BytesIO(json.dumps({"message": "Pull Request is not mergeable"}).encode()))
        self.state["merged"].append(dict(body))
        pr.update(state="closed", merged=True)
        return json.dumps({"merged": True, "message": "Pull Request successfully merged", "sha": "5" * 40}).encode()

    def _request(self, method, path, body):
        self.state["comments"].append(body["body"])

    def graphql(self, query, variables):
        if "enablePullRequestAutoMerge" in query:
            if self.state["pr"].get("mergeable_state") == "clean":       # (as GitHub: nothing to wait for, so no auto-merge)
                return {"errors": [{"type": "UNPROCESSABLE", "message": "Pull request Pull request is in clean status"}]}
            self.state["pr"]["auto_merge"] = {"enabled_by": {"login": "builder"}}
            self.state["armed"].append(variables)
            return {"data": {"enablePullRequestAutoMerge": {"pullRequest": {"number": NUMBER}}}}
        return {"data": {"disablePullRequestAutoMerge": {"pullRequest": {"number": NUMBER}}}}


def steps(workflow: str) -> list:
    """The workflow's steps that run the merger: (env, the run script)."""
    flow = yaml.safe_load((ROOT / ".github" / "workflows" / workflow).read_text())
    return [(step.get("env") or {}, step["run"]) for step in flow["jobs"]["merge"]["steps"] if "factory.merger" in (step.get("run") or "")]


def caller_secrets(starter: str) -> dict:
    flow = yaml.safe_load((ROOT / "starter" / starter).read_text())
    return next(iter(flow["jobs"].values())).get("secrets") or {}


def resolve(value: str, *, secrets: dict, repo_secrets: dict, inputs: dict, builder: str) -> str:
    """One `${{ … }}` value, as GitHub would fill it for this made-up run."""
    found = re.fullmatch(r"\$\{\{\s*(.*?)\s*\}\}", str(value))
    if not found:
        return str(value)
    expr = found.group(1)
    if expr == "github.token":
        return "made-up-workflow-token"
    if expr in ("steps.pass.outputs.token", "secrets.builder_token"):
        return builder
    if expr.startswith("secrets."):
        passed = secrets.get(expr.split(".", 1)[1])
        inner = re.fullmatch(r"\$\{\{\s*secrets\.(\w+)\s*\}\}", str(passed or ""))
        return repo_secrets.get(inner.group(1), "") if inner else ""
    if expr == "inputs.pr":
        return inputs.get("pr", "")
    if expr == "inputs.sweep && '1' || ''":
        return "1" if inputs.get("sweep") else ""
    raise AssertionError(expr)


def run_workflow(workflow: str, starter: str, gh: GitHub, *, repo_secrets: dict, inputs: dict, event: str = "workflow_dispatch",
                 real_hold: bool = False) -> str:
    """Every merger command of the workflow, in order, each with its own step's environment and nothing else. -> what
    they printed."""
    secrets = caller_secrets(starter)
    out = io.StringIO()
    with tempfile.TemporaryDirectory() as temp, mock.patch.object(review_gate, "load_config", lambda g, b: config.parse(RULES)), \
            mock.patch.object(merger, "held_for_review", merger.held_for_review if real_hold else lambda g, b, a=None: (True, "")), \
            contextlib.redirect_stdout(out):
        for env, script in steps(workflow):
            filled = {k: resolve(v, secrets=secrets, repo_secrets=repo_secrets, inputs=inputs, builder="made-up-builder-token") for k, v in env.items()}
            # (what the runner itself gives every step: the repository, its temporary folder, and the event that started the run)
            filled = {**filled, "GITHUB_REPOSITORY": REPO, "RUNNER_TEMP": temp, "GITHUB_EVENT_NAME": "workflow_run" if event.startswith("workflow_run") else event,
                      "GITHUB_EVENT_PATH": event_file(temp, event), "FACTORY_SWEEP_HOUR": "7"}
            for argv in commands(script, filled):
                merger.main(argv, env=filled, gh=gh, asker=gh.builder() if filled.get("FACTORY_BUILDER_TOKEN") else None)
    return out.getvalue()


def event_file(temp: str, event: str) -> str:
    """The event's payload, as GitHub writes it for a run: for `workflow_run`, the pull request workflow that finished."""
    import json
    path = os.path.join(temp, "event.json")
    body = ({"workflow_run": {"event": "pull_request", "head_sha": HEAD, "head_branch": "feature", "display_title": "pull request opened",
                              "head_repository": {"id": 1, "owner": {"login": "example-org"}}}} if event == "workflow_run" else
            # a workflow that finished on main's push: about no pull request
            {"workflow_run": {"event": "push", "head_sha": "7" * 40, "head_branch": "main", "display_title": "Merge pull request #1",
                              "head_repository": {"id": 1, "owner": {"login": "example-org"}}}} if event == "workflow_run_push" else {})
    with open(path, "w") as f:
        json.dump(body, f)
    return path


def commands(script: str, env: dict) -> list:
    """The merger commands a step's script runs, as the shell would choose them (its `if`/`elif`/`else` on PR and SWEEP)."""
    chosen, taken = [], False
    for line in script.splitlines():
        line = line.strip()
        found = re.match(r"(if|elif) \[ -n \"\$(\w+)\" \]; then (.*)", line)
        if found:
            found = (found.group(1), found.group(2), re.sub(r"\$(\w+)", lambda m: env.get(m.group(1), ""), found.group(3)))
        else:
            line = re.sub(r"\$(\w+)", lambda m: env.get(m.group(1), ""), line)     # (each variable, as the shell fills it)
        if found:
            if not taken and env.get(found[1]):
                chosen.append(found[2]); taken = True
            continue
        found = re.match(r"else (.*?); fi$", line)
        if found:
            if not taken:
                chosen.append(found.group(1))
            taken = False
            continue
        if line.startswith("python3 -m factory.merger"):
            chosen.append(line)
    return [shlex.split(one)[3:] for one in chosen]


class TheRealShape(unittest.TestCase):
    """The run met for real: an automatic reviewer's signed pass, the gate green, merging by itself chosen."""

    def test_the_automatic_reviewers_pass_counts_and_it_is_set_with_the_key_given(self):
        for workflow, starter in (("merger-with-pass.yml", "factory-merger-with-pass.yml"), ("merger.yml", "factory-merger.yml")):
            gh = GitHub([signed()])
            said = run_workflow(workflow, starter, gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY}, inputs={"pr": str(NUMBER)})
            with self.subTest(workflow=workflow):
                self.assertEqual(len(gh.state["armed"]), 1, said)
                self.assertEqual(gh.state["armed"][0]["head"], HEAD)

    def test_every_way_a_run_starts_sets_it_on_both_workflows(self):
        """By hand (a pull request number), on the schedule (the sweep) and when a workflow finishes (the event)."""
        for workflow, starter in (("merger-with-pass.yml", "factory-merger-with-pass.yml"), ("merger.yml", "factory-merger.yml")):
            for inputs, event in (({"pr": str(NUMBER)}, "workflow_dispatch"), ({"sweep": True}, "schedule"), ({}, "workflow_run")):
                gh = GitHub([signed()])
                said = run_workflow(workflow, starter, gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY}, inputs=inputs, event=event)
                with self.subTest(workflow=workflow, event=event):
                    self.assertEqual(len(gh.state["armed"]), 1, said)
                    self.assertNotIn("its review was not judged in this run", said)

    def test_the_judging_step_never_says_nothing_is_set(self):
        gh = GitHub([signed()])
        said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY}, inputs={"sweep": True},
                            event="schedule")
        self.assertNotIn("No builder token or pass", said)

    def test_no_record_at_all_is_said_so_not_a_missing_key(self):
        gh = GitHub([])
        said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={}, inputs={"pr": str(NUMBER)})
        self.assertIn("there is no review record for this version", said)
        self.assertNotIn("reviewer key was not given", said)

    def test_both_steps_keep_to_the_judging_steps_hour(self):
        gh = GitHub([signed()])
        with tempfile.TemporaryDirectory() as temp:
            judged = os.path.join(temp, "judged.json")
            env = {"GITHUB_REPOSITORY": REPO, "GITHUB_TOKEN": "t", "FACTORY_REVIEWER_KEY": KEY, "FACTORY_SWEEP_HOUR": "7"}
            with mock.patch.object(review_gate, "load_config", lambda g, b: config.parse(RULES)), \
                    mock.patch.object(merger, "held_for_review", lambda g, b, a=None: (True, "")), contextlib.redirect_stdout(io.StringIO()):
                merger.main(["--sweep", "--judge-only", "--judge-into", judged], env=env, gh=gh)
                hours = []
                real = merger.sweep
                with mock.patch.object(merger, "sweep", lambda *a, **k: (hours.append(a[4] if len(a) > 4 else k.get("hour")), real(*a, **k))[1]):
                    merger.main(["--sweep", "--judged", judged], env={**env, "FACTORY_SWEEP_HOUR": "8", "FACTORY_BUILDER_TOKEN": "b"}, gh=gh, asker=gh.builder())
            self.assertEqual(hours, [7])                                           # the next hour's clock never changes what was judged

    def test_without_the_key_it_is_not_set_and_says_why_in_plain_words(self):
        gh = GitHub([signed()])
        said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={}, inputs={"pr": str(NUMBER)})
        self.assertEqual(gh.state["armed"], [])
        self.assertIn("the automatic reviewer's proof could not be checked: the reviewer key was not given to the merger", said)

    def test_the_key_is_given_only_to_the_step_that_holds_no_builders_token(self):
        for workflow in ("merger-with-pass.yml", "merger.yml"):
            for env, _ in steps(workflow):
                with self.subTest(workflow=workflow, env=sorted(env)):
                    self.assertFalse("FACTORY_REVIEWER_KEY" in env and "FACTORY_BUILDER_TOKEN" in env)
            self.assertTrue(any("FACTORY_REVIEWER_KEY" in env for env, _ in steps(workflow)))
        for starter in ("factory-merger-with-pass.yml", "factory-merger.yml"):
            self.assertEqual(caller_secrets(starter).get("reviewer_key"), "${{ secrets.FACTORY_REVIEWER_KEY }}")

    def test_a_persons_record_counts_with_no_key(self):
        person = f"<!-- independent-review sha={HEAD} verdict=pass by=person -->\nReviewed"
        gh = GitHub([])
        real = gh.pages

        def pages(path, limit):
            found = real(path, limit)
            if path == f"issues/{NUMBER}/comments":
                found = found + [{"id": 9, "user": {"login": "owner-person", "type": "User"}, "author_association": "OWNER",
                                  "created_at": "2026-12-24T09:06:00Z", "body": person}]
            return found
        gh.pages = pages
        said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={}, inputs={"pr": str(NUMBER)})
        self.assertEqual(len(gh.state["armed"]), 1, said)

    def test_the_reasons_in_plain_words(self):
        why = merger.Merger.why_not_reviewed
        self.assertEqual(why({"state": "failure", "description": f"No independent review recorded for {HEAD[:7]}"}),
                         "there is no review record for this version")
        self.assertEqual(why({"state": "failure", "description": f"Review is for 1234567, head is {HEAD[:7]}: review again"}),
                         "its review record is for another version")
        self.assertEqual(why({"state": "failure", "description": f"{review_gate.OTHER_DIFFERENCE} {HEAD[:7]} was made for another difference"}),
                         "the change differs from what was reviewed")
        self.assertEqual(why({"state": "failure", "description": "x", "no_key": True}),
                         "the automatic reviewer's proof could not be checked: the reviewer key was not given to the merger")

    def test_the_step_that_sets_judges_nothing_itself_and_holds_to_the_head_judged(self):
        gh = GitHub([signed()])
        with tempfile.TemporaryDirectory() as temp:
            judged = os.path.join(temp, "judged.json")
            with open(judged, "w") as f:
                f.write('{"2": {"head_sha": "%s", "state": "success", "tier": {"review": "code", "areas": []}}}' % ("8" * 40))
            out = io.StringIO()
            with mock.patch.object(review_gate, "load_config", lambda g, b: config.parse(RULES)), \
                    mock.patch.object(merger, "held_for_review", lambda g, b, a=None: (True, "")), \
                    mock.patch.object(review_gate, "evaluate_one", lambda *a, **k: self.fail("judged here")), contextlib.redirect_stdout(out):
                merger.main(["--pr", str(NUMBER), "--judged", judged], env={"GITHUB_REPOSITORY": REPO, "GITHUB_TOKEN": "t", "FACTORY_BUILDER_TOKEN": "b"},
                            gh=gh, asker=gh.builder())
        self.assertEqual(gh.state["armed"], [])
        self.assertIn("its review was not judged in this run at this version", out.getvalue())


class BoundToTheBase(unittest.TestCase):
    """The scan of 0.120.3: a judgment is for one head AND one base. By the gate's own rule a review is for a head commit
    (with the difference it was made for, where the gate checks it), so a base that moved after the review leaves it
    standing; but a base that moved, or a retarget, between this run's judging and setting is judged again next run."""

    def armed_after(self, change):
        gh = GitHub([signed()])
        with tempfile.TemporaryDirectory() as temp:
            judged = os.path.join(temp, "judged.json")
            env = {"GITHUB_REPOSITORY": REPO, "GITHUB_TOKEN": "t", "FACTORY_REVIEWER_KEY": KEY}
            out = io.StringIO()
            with mock.patch.object(review_gate, "load_config", lambda g, b: config.parse(RULES)), \
                    mock.patch.object(merger, "held_for_review", lambda g, b, a=None: (True, "")), contextlib.redirect_stdout(out):
                merger.main(["--pr", str(NUMBER), "--judge-only", "--judge-into", judged], env=env, gh=gh)
                change(gh)
                merger.main(["--pr", str(NUMBER), "--judged", judged], env={**env, "FACTORY_BUILDER_TOKEN": "b"}, gh=gh, asker=gh.builder())
        return gh.state["armed"], out.getvalue()

    def test_the_same_base_is_set(self):
        self.assertEqual(len(self.armed_after(lambda gh: None)[0]), 1)

    def test_a_base_moved_or_retargeted_since_it_was_judged_is_not(self):
        def moved(gh):
            gh.state["pr"]["base"] = {**gh.state["pr"]["base"], "sha": "3" * 40}

        def retargeted(gh):
            gh.state["pr"]["base"] = {**gh.state["pr"]["base"], "ref": "release"}
        for change in (moved, retargeted):
            armed, said = self.armed_after(change)
            with self.subTest(change=change.__name__):
                self.assertEqual(armed, [])

    def test_a_base_that_moved_after_the_review_leaves_it_standing_as_the_gate_says(self):
        gh = GitHub([signed()])
        gh.state["pr"]["base"] = {**gh.state["pr"]["base"], "sha": "4" * 40}       # main moved since the review: the record is for the head
        said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY},
                            inputs={"pr": str(NUMBER)})
        self.assertEqual(len(gh.state["armed"]), 1, said)


class AlreadyClean(unittest.TestCase):
    """v0.120.4: GitHub refuses auto-merge on a pull request with nothing outstanding ("Pull request Pull request is in
    clean status", met for real on 24 December 2026): it is merged at once, at exactly its head, with the builder's account."""

    def clean(self):
        gh = GitHub([signed()])
        gh.state["pr"]["mergeable_state"] = "clean"
        return gh

    def test_clean_is_merged_directly_and_something_outstanding_is_set_on_both_workflows_every_way(self):
        for workflow, starter in (("merger-with-pass.yml", "factory-merger-with-pass.yml"), ("merger.yml", "factory-merger.yml")):
            for inputs, event in (({"pr": str(NUMBER)}, "workflow_dispatch"), ({"sweep": True}, "schedule"), ({}, "workflow_run")):
                gh = self.clean()
                said = run_workflow(workflow, starter, gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY}, inputs=inputs, event=event)
                with self.subTest(workflow=workflow, event=event, state="clean"):
                    self.assertEqual(gh.state["merged"], [{"sha": HEAD, "merge_method": "merge"}], said)
                    self.assertEqual(gh.state["armed"], [])
                    self.assertTrue(any(f"factory-merger merged sha={HEAD}" in one for one in gh.state["comments"]))
                gh = GitHub([signed()])                                               # blocked: something outstanding
                run_workflow(workflow, starter, gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY}, inputs=inputs, event=event)
                with self.subTest(workflow=workflow, event=event, state="blocked"):
                    self.assertEqual((len(gh.state["armed"]), gh.state["merged"]), (1, []))

    def test_github_saying_clean_only_in_its_refusal_is_merged_too(self):
        gh = self.clean()
        real = gh.get

        def stale_state(path):                                                    # GitHub's state not yet worked out when read
            found = real(path)
            return {**found, "mergeable_state": "unknown"} if path == f"pulls/{NUMBER}" else found
        gh.get = stale_state
        said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY},
                            inputs={"pr": str(NUMBER)})
        self.assertEqual(len(gh.state["merged"]), 1, said)

    def test_a_refused_merge_is_said_plainly_and_left_for_the_next_run(self):
        gh = self.clean()
        tries = []

        def refuse(self, method, path, body):                                    # (the builder's client: the same made-up GitHub)
            tries.append(path)
            raise httperror.HTTPError(path, 405, "no", None, io.BytesIO(b'{"message": "Required status check \\"tests\\" is expected."}'))
        with mock.patch.object(GitHub, "request_once", refuse):
            said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY},
                                inputs={"pr": str(NUMBER)})
        self.assertEqual(len(tries), 1)                                           # never asked again in the run
        self.assertIn('GitHub would not merge it now (Required status check "tests" is expected.): left for the next run', said)
        self.assertFalse(any("factory-merger refused" in one for one in gh.state["comments"]))     # the next run may try again
        run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY}, inputs={"pr": str(NUMBER)})
        self.assertEqual(len(gh.state["merged"]), 1)

    def test_never_at_another_head(self):
        gh = self.clean()
        gh.state["pr"]["head"] = {**gh.state["pr"]["head"], "sha": "6" * 40}       # a new version, not reviewed
        run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY}, inputs={"pr": str(NUMBER)})
        self.assertEqual(gh.state["merged"], [])


class EveryRuleBeforeAMergeAtOnce(unittest.TestCase):
    """The scan of 0.120.4: a merge at once is checked by GitHub against every rule for the merging account, so that
    account must be unable to bypass any rule on the default branch; and the pull request is read fresh just before."""

    def run_clean(self, change):
        gh = AlreadyClean.clean(None)
        change(gh)
        said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY}, inputs={"pr": str(NUMBER)})
        return gh, said

    def test_another_ruleset_the_account_may_bypass_or_one_unread_stops_it(self):
        def bypassable(gh):
            gh.state["rules"].append({"type": "required_status_checks", "ruleset_id": 10})
            gh.state["rulesets"][10] = {"enforcement": "active", "current_user_can_bypass": "always"}

        def unread(gh):
            gh.state["rules"].append({"type": "required_status_checks", "ruleset_id": 11})

        def not_given(gh):
            gh.state["rulesets"][9] = {"enforcement": "active"}

        def protected(gh):
            gh.state["classic"] = True                                           # classic protection, not readable as enforced for administrators

        def no_ruleset(gh):
            gh.state["rules"].append({"type": "required_status_checks"})        # (say, one GitHub lists with no ruleset id)

        def beyond_the_first_page(gh):                                           # a bypassable ruleset on the second page of rules
            gh.state["rules"] += [{"type": "required_status_checks", "ruleset_id": 9}] * 120 + [{"type": "deletion", "ruleset_id": 12}]
            gh.state["rulesets"][12] = {"enforcement": "active", "current_user_can_bypass": "always"}

        def too_many_to_read(gh):
            gh.state["rules"] += [{"type": "required_status_checks", "ruleset_id": 9}] * merger.RULES_MOST

        def not_a_rule(gh):
            gh.state["rules"].append("rubbish")
        for change in (bypassable, unread, not_given, protected, beyond_the_first_page, too_many_to_read, not_a_rule, no_ruleset):
            gh, said = self.run_clean(change)
            with self.subTest(change=change.__name__):
                self.assertEqual(gh.state["merged"], [])
                self.assertIn("ready to merge, but it is not merged directly", said)
                self.assertIn("a person merges it", said)

    def test_read_fresh_just_before_the_merge_whichever_way_it_was_reached(self):
        gh = AlreadyClean.clean(None)
        real = GitHub.get
        reads = []

        def moving(self, path):
            found = real(self, path)
            if path == f"pulls/{NUMBER}":
                reads.append(path)
                if len(reads) >= 4:                                               # a new version arrives just before the merge
                    found = {**found, "head": {**found["head"], "sha": "6" * 40}}
            return found
        with mock.patch.object(GitHub, "get", moving):
            said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY},
                                inputs={"pr": str(NUMBER)})
        self.assertEqual(gh.state["merged"], [], said)


class TheFreshReadComesLast(unittest.TestCase):
    def test_a_base_that_moves_while_the_rules_are_read_stops_the_merge(self):
        gh = AlreadyClean.clean(None)
        real = GitHub.get

        def moving(self, path):
            import traceback
            if path.startswith("rulesets/") and any(f.name == "bound_by_every_rule" for f in traceback.extract_stack()):
                self.state["pr"]["base"] = {**self.state["pr"]["base"], "sha": "3" * 40}     # main moves while every rule is read for the merge
            return real(self, path)
        with mock.patch.object(GitHub, "get", moving):
            said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY},
                                inputs={"pr": str(NUMBER)})
        self.assertEqual(gh.state["merged"], [], said)
        self.assertIn("its base moved while it was looked at", said)


class TheRealBranch(unittest.TestCase):
    def test_a_branch_held_by_rulesets_alone_is_merged_directly_and_the_hold_holds(self):
        gh = AlreadyClean.clean(None)                                            # the made-up GitHub's default: rulesets alone
        said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY},
                            inputs={"pr": str(NUMBER)})
        self.assertEqual(len(gh.state["merged"]), 1, said)

    def test_the_plain_reason_for_a_rule_with_no_ruleset(self):
        gh = AlreadyClean.clean(None)
        gh.state["rules"].append({"type": "required_status_checks"})
        said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY},
                            inputs={"pr": str(NUMBER)})
        self.assertIn("a rule on the default branch names no ruleset, so who may bypass it cannot be read", said)


class TheEventSweepsCost(unittest.TestCase):
    """A run with no pull request of its own reads a gate status for at most EVENT_LOOKED candidates and judges at most
    EVENT_JUDGED already green."""

    def test_bounded_and_green_only(self):
        gh = GitHub([signed()])
        gh.state["statuses"] = [{"context": "independent-review", "state": "failure", "creator": {"login": BOT}}]
        said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY},
                            inputs={}, event="workflow_run_push")
        self.assertIn("Judged 0 pull request(s)", said)                          # not green: not judged, no reads of the gate's
        self.assertEqual(gh.state["armed"], [])
        gh.state["statuses"] = [{"context": "independent-review", "state": "success", "creator": {"login": "someone-else"}}]
        run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY}, inputs={}, event="workflow_run_push")
        self.assertEqual(gh.state["armed"], [])                                  # a status not set by GitHub Actions counts for nothing
        self.assertEqual((merger.EVENT_LOOKED, merger.EVENT_JUDGED, merger.EVENT_RESERVE), (3, 1, 600))

    def test_bounded_per_hour_by_the_tokens_own_allowance(self):
        for left in (599, None):
            real = GitHub.__init__

            def low(self, comments, shared=None, left=left):
                real(self, comments, shared)
                self.remaining = left
            with mock.patch.object(GitHub, "__init__", low):
                gh2 = GitHub([signed()])
                gh2.state["pr"]["mergeable_state"] = "clean"
                said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh2, repo_secrets={"FACTORY_REVIEWER_KEY": KEY},
                                    inputs={}, event="workflow_run_push")
            with self.subTest(left=left):
                self.assertEqual(gh2.state["merged"], [], said)
                self.assertIn("hourly allowance is low or not known", said)


class TheAllowanceRead(unittest.TestCase):
    def test_the_real_client_keeps_githubs_count_of_what_is_left(self):
        class Answer(io.BytesIO):
            headers = {"x-ratelimit-remaining": "712"}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        client = review_gate.GitHub(REPO, "made-up")
        with mock.patch("urllib.request.urlopen", lambda req, timeout=60: Answer(b"[]")):
            client.get("pulls?state=open")
        self.assertEqual(client.remaining, 712)


class ARefusalOfAutoMerge(unittest.TestCase):
    """v0.120.5, as met: v0.120.3 marked a change `refused` when GitHub said "Pull request is in clean status"; that was a
    refusal of auto-merge, never of merging, so a change ready now is merged at once; auto-merge is never asked twice."""
    REFUSED = (f"<!-- factory-merger refused sha={HEAD} -->\n**This was not set to merge by itself.** GitHub would not switch on auto-merge "
               "for it, so a person merges it. GitHub said:\n> Pull request Pull request is in clean status")

    def with_refusal(self, state):
        gh = GitHub([signed()])
        gh.state["pr"]["mergeable_state"] = state
        gh.state["comments"].append(self.REFUSED)                                # (its own mark, by the workflow's account)
        said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY},
                            inputs={"pr": str(NUMBER)})
        return gh, said

    def test_clean_now_is_merged_at_once(self):
        gh, said = self.with_refusal("clean")
        self.assertEqual(len(gh.state["merged"]), 1, said)

    def test_with_something_outstanding_auto_merge_is_not_asked_again(self):
        gh, said = self.with_refusal("blocked")
        self.assertEqual((gh.state["armed"], gh.state["merged"]), ([], []))
        self.assertIn("GitHub refused once for this version already", said)


class EventRunsRotate(unittest.TestCase):
    def test_the_hours_runs_look_at_every_candidate_by_the_minute(self):
        listed = [{"number": n, "auto_merge": None, "head": {"sha": f"{n:040x}"}} for n in range(1, 11)]

        class Statuses:
            looked = []

            def get(self, path):
                Statuses.looked.append(path.split("/")[1])
                return []
        seen = set()
        for minute in range(1, 5):
            Statuses.looked = []
            merger.green_only(Statuses(), listed, None, {"FACTORY_SWEEP_MINUTE": str(minute)})
            self.assertLessEqual(len(Statuses.looked), merger.EVENT_LOOKED)
            seen |= set(Statuses.looked)
        self.assertEqual(len(seen), 10)                                          # four runs in four minutes have looked at all ten


class DisplacedRuns(unittest.TestCase):
    """GitHub keeps one waiting run a group: a by-hand run for #2 was displaced by three runs started by workflows
    finishing on main's push, each with no pull request of its own. Each of those now looks at the candidates as a
    sweep does, so the displaced run's work is done by them."""

    def test_three_event_runs_with_no_pull_request_do_what_the_displaced_one_would_have(self):
        gh = GitHub([signed()])
        gh.state["pr"]["mergeable_state"] = "clean"
        outs = []
        for _ in range(3):
            outs.append(run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY},
                                     inputs={}, event="workflow_run_push"))
        self.assertEqual(len(gh.state["merged"]), 1, outs)                      # the first merged it; the others find it closed
        self.assertFalse(any("Judged 0" in one for one in outs[:1]))


class ClassicProtectionAsTheBranchShowsIt(unittest.TestCase):
    """v0.120.6: a real project, 26 December 2026, held by classic branch protection alone (no rulesets): required checks
    `unit-tests` and `independent-review`, both from GitHub Actions, enforced for administrators. Its administrators'
    answer (`branches/main/protection`) is refused to the workflow's token and to the builder's pass alike, so every run
    said the protection could not be read. What the branch's own answer showed them, trimmed, is served here."""

    SHOWN = {"name": "main", "protected": True, "protection": {"enabled": True, "required_status_checks": {
        "enforcement_level": "everyone", "contexts": ["unit-tests", "independent-review"],
        "checks": [{"context": "unit-tests", "app_id": 15368}, {"context": "independent-review", "app_id": 15368}]}}}

    def project(self, level="everyone", clean=True):
        gh = GitHub([signed()])
        gh.state.update(rules=[], rulesets={}, classic=True,
                        shown={**self.SHOWN, "protection": {**self.SHOWN["protection"], "required_status_checks": {
                            **self.SHOWN["protection"]["required_status_checks"], "enforcement_level": level}}})
        if clean:
            gh.state["pr"]["mergeable_state"] = "clean"
        return gh

    def test_the_real_project_merges_by_itself_on_both_workflows(self):
        for workflow, starter in (("merger-with-pass.yml", "factory-merger-with-pass.yml"), ("merger.yml", "factory-merger.yml")):
            gh = self.project()
            said = run_workflow(workflow, starter, gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY}, inputs={"pr": str(NUMBER)}, real_hold=True)
            with self.subTest(workflow=workflow, state="clean"):
                self.assertEqual(gh.state["merged"], [{"sha": HEAD, "merge_method": "merge"}], said)
                self.assertNotIn("could not be read as enforced for administrators", said)
            gh = self.project(clean=False)
            said = run_workflow(workflow, starter, gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY}, inputs={"pr": str(NUMBER)}, real_hold=True)
            with self.subTest(workflow=workflow, state="blocked"):
                self.assertEqual((len(gh.state["armed"]), gh.state["merged"]), (1, []), said)

    def test_enforced_for_non_administrators_only_sets_nothing_and_says_so(self):
        gh = self.project(level="non_admins")
        said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY},
                            inputs={"pr": str(NUMBER)}, real_hold=True)
        self.assertEqual((gh.state["armed"], gh.state["merged"]), ([], []))
        self.assertIn(merger.NOT_HELD["everyone"].format(context="independent-review", branch="main") + ": nothing asked", said)

    def test_before_a_merge_at_once_the_branch_is_read_the_same_way(self):
        """The every-rule test alone (the hold mocked as held): what the branch shows must hold there too."""
        for level, merged in (("everyone", True), ("non_admins", False)):
            gh = self.project(level=level)
            said = run_workflow("merger-with-pass.yml", "factory-merger-with-pass.yml", gh, repo_secrets={"FACTORY_REVIEWER_KEY": KEY},
                                inputs={"pr": str(NUMBER)})
            with self.subTest(level=level):
                self.assertEqual(bool(gh.state["merged"]), merged, said)
                if not merged:
                    self.assertIn("ready to merge, but it is not merged directly: " +
                                  merger.NOT_HELD["everyone"].format(context="independent-review", branch="main") + "; a person merges it", said)


if __name__ == "__main__":
    unittest.main()
