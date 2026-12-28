import pathlib
import contextlib
import io
import json
import os
import tempfile
import unittest
import urllib.error

from factory import release, release_gate as rg
import made_up_http as httperror

LAST, HEAD, OTHER = "a" * 40, "b" * 40, "c" * 40
WORKFLOW = ".github/workflows/deploy.yml"
RULES = """
spec: factory/0.1
branch: main
intake:
  - station: qa
    uses: independent-review
    standard: docs/REVIEW_STANDARD.md
    skip_when_only: ["**/*.md"]
risk:
  - area: payments
    why: moves money
    paths: [api/billing/**]
lines:
  - id: api
    feeds: [api/**]
    stations:
      - gate:
          unattended: true
          hold_when:
            - risk: high
            - changed: [migrations/**]
            - open_action: release-failed
people:
  action_needed: [octocat, "not a login"]
"""


def http(code):
    return httperror.HTTPError("u", code, "x", {}, io.BytesIO(b""))


def run_of(sha=LAST, ident=77, when="2026-01-01T00:00:00Z", **over):
    return {"id": ident, "run_number": ident, "repository": {"full_name": "example/shop"}, "path": WORKFLOW, "head_branch": "main", "event": "push", "head_sha": sha,
            "status": "completed", "conclusion": "success", "run_started_at": when, **over}


GO = [{"name": "gate / " + release.GATE_JOB, "conclusion": "success"}, {"name": "gate / " + release.go_job("api"), "conclusion": "success"},
      {"name": "production", "conclusion": "success"}]
HELD = [{"name": "gate / " + release.GATE_JOB, "conclusion": "success"}, {"name": "gate / " + release.go_job("api"), "conclusion": "skipped"},
        {"name": "production", "conclusion": "skipped"}]


class Hub:
    repo = "example/shop"

    def __init__(self, rules=RULES, runs=None, jobs=None, files=(), status="ahead", issues=()):
        keep = lambda v: v if isinstance(v, Exception) else list(v)      # noqa: E731
        self.rules, self.runs = rules, [run_of()] if runs is None else runs
        self.jobs = {77: GO} if jobs is None else jobs
        self.files, self.status, self.issues, self.sent, self.asked = keep(files), status, keep(issues), [], []
        self.this_number, self.without_this_run = None, False

    def raw_file(self, path, ref):
        assert (path, ref) == ("factory.yml", HEAD), (path, ref)
        return self.rules

    def get(self, path):
        self.asked.append(path)
        if path.startswith("actions/workflows/"):
            assert path.startswith("actions/workflows/deploy.yml/runs?per_page="), path
            if isinstance(self.runs, Exception):
                raise self.runs
            # The run now going is in the list too, as GitHub has it. Its number follows the newest unless a test says.
            newest = max([r["run_number"] for r in self.runs if r["id"] != 88] or [0])
            now = [] if any(r["id"] == 88 for r in self.runs) or self.without_this_run else \
                [{"id": 88, "run_number": self.this_number or newest + 1, "status": "in_progress", "conclusion": None, "head_branch": "main"}]
            return {"workflow_runs": now + self.runs}
        if path.startswith("actions/runs/"):
            ident = int(path.split("/")[2])
            return {"jobs": self.jobs.get(ident, [])}
        if path.startswith("compare/"):
            assert path == f"compare/{LAST}...{HEAD}", path
            if isinstance(self.files, Exception):
                raise self.files
            return {"status": self.status, "files": self.files}
        raise AssertionError(path)

    def pages(self, path, limit):
        assert path == "issues?state=open", path
        if isinstance(self.issues, Exception):
            raise self.issues
        return self.issues

    def _request(self, method, path, body=None, accept=None):
        self.sent.append((method, path, body))
        if (method, path) == ("POST", "issues"):
            if getattr(self, "refuse_labels", False) and "labels" in body:
                raise http(422)
            issue = {"number": 100 + len(self.issues), "body": body["body"], "title": body["title"], "state": "open",
                     "user": {"login": "github-actions[bot]", "type": "Bot"}}
            self.issues.append(issue)
            return json.dumps(issue).encode()
        return b"{}"


BOT = {"login": "github-actions[bot]", "type": "Bot"}


def changed(name, **more):
    return {"filename": name, "status": "modified", **more}


def env_for(folder, **over):
    return {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t0ken", "GITHUB_SHA": HEAD, "GITHUB_REF": "refs/heads/main", "EVENT": "push", "TYPED": "",
            "GITHUB_RUN_ID": "88", "GITHUB_ACTOR": "octocat", "GITHUB_WORKFLOW_REF": "example/shop/" + WORKFLOW + "@refs/heads/main", "GITHUB_OUTPUT": os.path.join(folder, "out"), "GITHUB_STEP_SUMMARY": os.path.join(folder, "summary"), **over}


class Command(unittest.TestCase):
    def go(self, gh, command="decide", argv=(), **over):
        from unittest import mock
        with tempfile.TemporaryDirectory() as folder:
            env = env_for(folder, **over)
            out, err = io.StringIO(), io.StringIO()
            with mock.patch("factory.review_gate.GitHub", return_value=gh), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = release.main([command, "--line", "api", *argv], env)
            written = pathlib.Path(env["GITHUB_OUTPUT"]).read_text() if os.path.exists(env["GITHUB_OUTPUT"]) else ""
        last = dict(line.split("=", 1) for line in written.splitlines()[-2:]) if written else {}
        self.assertNotIn("t0ken", out.getvalue() + err.getvalue())
        return code, last, out.getvalue() + err.getvalue()


class Decide(Command):
    def test_ordinary_code_since_a_genuine_last_release_goes(self):
        gh = Hub(files=[changed("api/orders.py")])
        code, said, text = self.go(gh)
        self.assertEqual((code, said), (0, {"go": "true", "outcome": "release"}))
        self.assertIn("RELEASE", text)
        self.assertEqual(gh.sent, [])

    def test_a_hold_says_no_and_opens_one_issue_for_the_people_named(self):
        gh = Hub(files=[changed("api/billing/charge.py"), changed("migrations/1.sql")])
        code, said, text = self.go(gh)
        self.assertEqual((code, said), (0, {"go": "false", "outcome": "hold"}))
        (method, path, body), = gh.sent
        self.assertEqual((method, path, body["assignees"], body["labels"]), ("POST", "issues", ["octocat"], [release.HOLD_LABEL]))
        for part in ("**What is stopped:**", "**If you do nothing:**", "**What to do:**", "high risk: payments", "`api/billing/charge.py`", "`migrations/1.sql`",
                     f"type `{release.TYPED}`", WORKFLOW, release.hold_mark("api")):
            self.assertIn(part, body["body"])
        # The next held merge brings the same issue up to date and says so; it does not open a second.
        code, said, _ = self.go(gh)
        self.assertEqual(said["go"], "false")
        self.assertEqual([(m, p) for m, p, _ in gh.sent[1:]], [("PATCH", "issues/100"), ("POST", "issues/100/comments")])

    def test_a_label_github_will_not_take_does_not_cost_the_issue(self):
        gh = Hub(files=[changed("migrations/1.sql")])
        gh.refuse_labels = True
        self.assertEqual(self.go(gh)[1]["go"], "false")
        self.assertEqual([("labels" in b) for _, p, b in gh.sent if p == "issues"], [True, False])

    def test_an_issue_that_cannot_be_written_still_holds_and_fails_the_step(self):
        gh = Hub(files=[changed("migrations/1.sql")])
        gh._request = lambda *a, **k: (_ for _ in ()).throw(http(500))
        code, said, text = self.go(gh)
        self.assertEqual((code, said["go"]), (1, "false"))
        self.assertIn("hold stands", text)

    def test_nothing_on_the_line_is_not_a_release_and_asks_nobody(self):
        gh = Hub(files=[changed("README.md")])
        self.assertEqual(self.go(gh)[1], {"go": "false", "outcome": "nothing"})
        self.assertEqual(gh.sent, [])

    def test_a_persons_typed_start_on_the_branch_goes_without_being_judged(self):
        gh = Hub(runs=http(500), files=http(500), issues=http(500))
        self.assertEqual(self.go(gh, EVENT="workflow_dispatch", TYPED="release")[1], {"go": "true", "outcome": "release"})
        for over in ({"EVENT": "workflow_dispatch", "TYPED": "Release"}, {"EVENT": "workflow_dispatch", "TYPED": ""},
                     {"EVENT": "workflow_dispatch", "TYPED": "release", "GITHUB_REF": "refs/heads/mine"}, {"EVENT": "push", "GITHUB_REF": "refs/heads/mine"},
                     {"EVENT": "schedule"}, {"EVENT": "pull_request_target", "TYPED": "release"}):
            self.assertEqual(self.go(Hub(files=[changed("api/x.py")]), **over)[1]["go"], "false", over)

    def test_the_switch(self):
        for value, go in (("", "true"), ("on", "true"), ("TRUE", "true"), ("off", "false"), ("Off ", "false"), ("0", "false"), ("maybe", "false")):
            self.assertEqual(self.go(Hub(files=[changed("api/x.py")]), FACTORY_UNATTENDED_RELEASES=value)[1]["go"], go, value)

    def test_the_last_release_is_the_newest_run_github_says_was_one(self):
        f = [changed("api/x.py")]
        why = "no record of the last release"
        for case, hub in (("no runs", Hub(files=f, runs=[])),
                          ("the gate held in it", Hub(files=f, jobs={77: HELD})),
                          ("the go job is another line's", Hub(files=f, jobs={77: [{"name": "gate / " + release.go_job("site"), "conclusion": "success"}]})),
                          ("a job only named alike", Hub(files=f, jobs={77: [{"name": "my-" + release.go_job("api"), "conclusion": "success"}]})),
                          ("the run did not succeed", Hub(files=f, runs=[run_of(conclusion="failure")])),
                          ("the run is still going", Hub(files=f, runs=[run_of(status="in_progress", conclusion=None)])),
                          ("another workflow's run", Hub(files=f, runs=[run_of(path=".github/workflows/mine.yml")])),
                          ("another branch's run", Hub(files=f, runs=[run_of(head_branch="mine")])),
                          ("another repository's run", Hub(files=f, runs=[run_of(repository={"full_name": "evil/shop"})])),
                          ("a pull request's run", Hub(files=f, runs=[run_of(event="pull_request_target")])),
                          ("this very run", Hub(files=f, runs=[run_of(ident=88)], jobs={88: GO})),
                          ("a held run whose go job GitHub lists with its name not worked out",
                           Hub(files=f, jobs={77: [GO[0], {"name": "gate / factory-release-gate-go (${{ inputs.line }})", "conclusion": "skipped"}]})),
                          ("a second gate job in the run without its own go job", Hub(files=f, jobs={77: GO + [{"name": "x / " + release.GATE_JOB, "conclusion": "success"}]})),
                          ("no commit on it", Hub(files=f, runs=[run_of(sha="short")]))):
            code, said, text = self.go(hub)
            self.assertEqual((said["go"], said["outcome"]), ("false", "hold"), case)
            self.assertIn(why, text, case)
        self.assertEqual(self.go(Hub(files=f))[1]["go"], "true")
        for case, jobs in (("the go job alone, with no gate job beside it", [GO[1]]), ("a bare go job, not inside a called workflow", [{"name": release.go_job("api"), "conclusion": "success"}]),
                           ("two jobs of that name", [GO[0], GO[1], GO[1]]), ("the gate job of another caller", [{"name": "other / " + release.GATE_JOB, "conclusion": "success"}, GO[1]]),
                           ("the gate job failed", [{**GO[0], "conclusion": "failure"}, GO[1]])):
            self.assertIn(why, self.go(Hub(files=f, jobs={77: jobs}))[2], case)
        self.assertEqual(self.go(Hub(files=f, runs=[run_of(event="workflow_dispatch")]))[1]["go"], "true")
        for ref in ("", "example/shop/scripts/x.yml@refs/heads/main", "evil/shop/" + WORKFLOW + "@refs/heads/main", "example/shop/.github/workflows/../x.yml@r"):
            self.assertIn(why, self.go(Hub(files=f), GITHUB_WORKFLOW_REF=ref)[2], ref)
        self.assertIn(why, self.go(Hub(files=f), GITHUB_RUN_ID="")[2])

    def test_held_and_failed_runs_since_are_passed_over_for_the_last_real_release(self):
        runs = [run_of(sha=OTHER, ident=79, when="2026-03-01T00:00:00Z"), run_of(sha=OTHER, ident=78, when="2026-02-01T00:00:00Z", conclusion="failure"),
                run_of()]
        gh = Hub(files=[changed("api/x.py")], runs=runs, jobs={79: HELD, 78: GO, 77: GO})
        self.assertEqual(self.go(gh)[1]["go"], "true")           # compared against LAST: the fake refuses any other comparison
        self.assertEqual(release.last_release(gh, "api", "main", WORKFLOW, "88"), LAST)
        # ...and the newest that was a release wins, by when it started.
        newer = Hub(runs=[run_of(), run_of(sha=OTHER, ident=78, when="2026-03-01T00:00:00Z")], jobs={78: GO, 77: GO})
        self.assertEqual(release.last_release(newer, "api", "main", WORKFLOW, "88"), OTHER)
        # An old release run that was run again is the most recently started: that old commit is what is out now.
        again = Hub(runs=[run_of(when="2026-04-01T00:00:00Z"), run_of(sha=OTHER, ident=78, when="2026-03-01T00:00:00Z")], jobs={78: GO, 77: GO})
        self.assertEqual(release.last_release(again, "api", "main", WORKFLOW, "88"), LAST)

    def test_a_deleted_run_between_this_one_and_the_last_release_makes_it_not_known(self):
        f = [changed("api/x.py")]
        # 77 released, 78 released (by hand, say) and was then deleted: 77 must not be taken for the last release.
        gh = Hub(files=f)
        gh.this_number = 79
        code, said, text = self.go(gh)
        self.assertEqual(said["go"], "false")
        self.assertIn("run 78 of the release workflow is missing", text)
        # A gap below the release it rests on changes nothing.
        below = Hub(files=f, runs=[run_of(), run_of(sha=OTHER, ident=70, when="2025-12-01T00:00:00Z")], jobs={77: GO, 70: GO})
        self.assertEqual(self.go(below)[1]["go"], "true")
        absent = Hub(files=f)
        absent.without_this_run = True
        self.assertIn("this run is not in GitHub's list", self.go(absent)[2])

    def test_an_earlier_run_deciding_after_a_later_one_has_released_holds(self):
        # Two merges close together: this run (number 78) reaches the gate after run 79, at a later commit, released.
        later = run_of(sha=OTHER, ident=79, when="2026-03-01T00:00:00Z")
        gh = Hub(files=[changed("api/x.py")], runs=[later, run_of()], jobs={79: GO, 77: GO})
        gh.this_number = 78
        self.assertEqual(release.last_release(gh, "api", "main", WORKFLOW, "88"), OTHER)
        behind = Hub(runs=[later, run_of()], jobs={79: GO, 77: GO})
        behind.this_number = 78
        behind.get = lambda path, h=behind: {"status": "behind", "files": []} if path.startswith("compare/") else Hub.get(h, path)
        code, said, text = self.go(behind)
        self.assertEqual(said["go"], "false")
        self.assertIn("not in the history", text)

    def test_a_later_attempt_in_which_the_gate_held_does_not_undo_the_release(self):
        first = [{**j, "run_attempt": 1} for j in GO]
        second = [{**j, "run_attempt": 2} for j in HELD]
        self.assertEqual(self.go(Hub(files=[changed("api/x.py")], jobs={77: first + second}))[1]["go"], "true")
        self.assertEqual(self.go(Hub(files=[changed("api/x.py")], jobs={77: [{**j, "run_attempt": 1} for j in HELD] + second}))[1]["go"], "false")
        # Production failed in the first attempt; the run was run again, the gate held (the went-wrong issue was open by
        # then), and so the run as a whole shows success. Nothing was released.
        broke = [{**GO[0], "run_attempt": 1}, {**GO[1], "run_attempt": 1}, {"name": "production", "conclusion": "failure", "run_attempt": 1}]
        self.assertEqual(self.go(Hub(files=[changed("api/x.py")], jobs={77: broke + second}))[1]["go"], "false")
        cancelled = [{**GO[0], "run_attempt": 1}, {**GO[1], "run_attempt": 1}, {"name": "production", "conclusion": "cancelled", "run_attempt": 1}]
        self.assertEqual(self.go(Hub(files=[changed("api/x.py")], jobs={77: cancelled + second}))[1]["go"], "false")
        mixed = [{**GO[0], "run_attempt": 1}, {**GO[1], "run_attempt": 2}]                    # the two names in different attempts are not a release
        self.assertEqual(self.go(Hub(files=[changed("api/x.py")], jobs={77: mixed}))[1]["go"], "false")

    def test_a_closing_job_allowed_to_fail_does_not_unmake_the_release(self):
        closing = {"name": "tidy", "conclusion": "failure"}
        def last(jobs, attempt=1):
            hub = Hub(files=[changed("api/x.py")], jobs={77: jobs})
            for r in hub.runs:
                if r["id"] == 77:
                    r["run_attempt"] = attempt
            return self.go(hub)[1]["go"]
        self.assertEqual(last([{**j, "run_attempt": 1} for j in [*GO, closing]]), "true")           # the run succeeded: the job was allowed to fail
        self.assertEqual(last([{**j, "run_attempt": 1} for j in [*GO, {**closing, "conclusion": "cancelled"}]]), "false")
        # Not in an earlier attempt: there a failed job is a failed release, as before.
        self.assertEqual(last([{**j, "run_attempt": 1} for j in [*GO, closing]] + [{**j, "run_attempt": 2} for j in HELD], attempt=2), "false")
        self.assertEqual(last([*GO, closing]), "false")                                                # jobs that name no attempt are not the newest

    def test_a_job_that_timed_out_or_was_cancelled_still_unmakes_the_release_whichever_job_it_was(self):
        # GitHub's account of a job does not say which job releases, nor whether it was allowed to fail: a closing job
        # that hit its time limit looks the same as a production job cancelled half way. Neither is counted.
        def last(jobs, attempt=1, **run):
            hub = Hub(files=[changed("api/x.py")], jobs={77: jobs})
            for r in hub.runs:
                if r["id"] == 77:
                    r.update(run_attempt=attempt, **run)
            return self.go(hub)[1]["go"]
        for name in ("tidy", "production"):
            for ended in ("timed_out", "cancelled", "startup_failure", "action_required", "stale", "neutral", None, "odd"):
                self.assertEqual(last([{**j, "run_attempt": 1} for j in [*GO, {"name": name, "conclusion": ended}]]), "false", (name, ended))
                # ... nor beside a job that was allowed to fail, nor in a later attempt after a clean one's gate held
                self.assertEqual(last([{**j, "run_attempt": 1} for j in [*GO, {"name": "tidy", "conclusion": "failure"}, {"name": name, "conclusion": ended}]]), "false", (name, ended))
                self.assertEqual(last([{**j, "run_attempt": 1} for j in HELD] + [{**j, "run_attempt": 2} for j in [*GO, {"name": name, "conclusion": ended}]], attempt=2), "false", (name, ended))
        # The go job or the gate's own job ending any way but success is no release, allowed to fail or not.
        for ended in ("failure", "timed_out", "cancelled", "skipped"):
            self.assertEqual(last([{**GO[0], "run_attempt": 1}, {**GO[1], "run_attempt": 1, "conclusion": ended}]), "false", ended)
            self.assertEqual(last([{**GO[0], "run_attempt": 1, "conclusion": ended}, {**GO[1], "run_attempt": 1}]), "false", ended)
        # And a run GitHub did not conclude a success is none, whatever its jobs say.
        for concluded in ("failure", "cancelled", "timed_out", "neutral"):
            self.assertEqual(last([{**j, "run_attempt": 1} for j in [*GO, {"name": "tidy", "conclusion": "failure"}]], conclusion=concluded), "false", concluded)
        self.assertEqual(last([{**j, "run_attempt": 1} for j in [*GO, {"name": "tidy", "conclusion": "failure"}]]), "true")      # the one case that is counted, as before

    def test_a_change_to_the_release_workflow_itself_always_holds(self):
        bare = RULES.split("          hold_when:")[0] + "\npeople:\n  action_needed: [octocat]\n"
        code, said, text = self.go(Hub(rules=bare, files=[changed("api/x.py"), changed(WORKFLOW)]))
        self.assertEqual(said["go"], "false")
        self.assertIn("a workflow (the release's own, or one it could call) was changed", text)
        for other in (".github/workflows/other.yml", ".github/workflows/sub/called.yml", ".github/actions/setup/action.yml"):
            self.assertEqual(self.go(Hub(rules=bare, files=[changed("api/x.py"), changed(other)]))[1]["go"], "false", other)
        self.assertEqual(self.go(Hub(rules=bare, files=[changed("api/x.py"), changed(".github/CODEOWNERS")]))[1]["go"], "true")
        renamed = changed(".github/workflows/old.yml", status="renamed", previous_filename=WORKFLOW)
        self.assertEqual(self.go(Hub(rules=bare, files=[changed("api/x.py"), renamed]))[1]["go"], "false")

    def test_nothing_in_the_factory_file_says_which_runs_count(self):
        # The settings a merge can edit have no say in what was a release: a line's gate has no key for it, and a
        # run in which the gate held stays held whatever the factory file at the head says.
        loosened = RULES + "\n# a merged edit\n"
        self.assertEqual(self.go(Hub(rules=loosened, files=[changed("api/x.py")], jobs={77: HELD}))[1]["go"], "false")
        with self.assertRaises(rg.GateError):
            rg.lines(__import__("factory.config", fromlist=["x"]).parse(RULES.replace("unattended: true", "unattended: true\n          released_by: {workflow: w, job: j}")))

    def test_a_start_by_a_machine_is_not_a_persons(self):
        self.assertEqual(self.go(Hub(runs=[]), EVENT="workflow_dispatch", TYPED="release", GITHUB_ACTOR="jane_corp")[1]["go"], "true")       # a managed account
        for actor in ("github-actions[bot]", "dependabot[bot]", "", "some app"):
            gh = Hub(runs=[], files=[changed("migrations/1.sql")])
            code, said, text = self.go(gh, EVENT="workflow_dispatch", TYPED="release", GITHUB_ACTOR=actor)
            self.assertEqual(said["go"], "false", actor)
            self.assertEqual(gh.sent, [], actor)                # and nobody's waiting issue is written over
        self.assertEqual(self.go(Hub(runs=[]), EVENT="workflow_dispatch", TYPED="release", GITHUB_ACTOR="bot", GITHUB_TRIGGERING_ACTOR="octocat")[1]["go"], "true")

    def test_the_judge_is_read_from_the_commit_being_released(self):
        from unittest import mock
        judged = RULES.replace("    skip_when_only:", "    judge: {run: ci/judge.py}\n    skip_when_only:")
        seen = {}
        with mock.patch("factory.judge.classify", lambda gh, span, files, cfg, **kw: seen.update(ref=span["base"]["repo"]["default_branch"]) or {"review": "code", "reasons": []}):
            self.go(Hub(rules=judged, files=[changed("api/x.py")]))
        self.assertEqual(seen, {"ref": HEAD})

    def test_what_cannot_be_read_holds(self):
        f = [changed("api/x.py")]
        for why, hub, said in (("the comparison fails", Hub(files=http(502)), "could not be read (502)"),
                               ("the list is at GitHub's limit", Hub(files=[changed(f"api/{i}.py") for i in range(300)]), "could not be worked out"),
                               ("history has diverged", Hub(files=f, status="diverged"), "not in the history"),
                               ("an unknown comparison", Hub(files=f, status="sideways"), "not in the history"),
                               ("the issues fail", Hub(files=f, issues=http(500)), "open actions could not be read"),
                               ("too many issues to be sure", Hub(files=f, issues=[{"number": i, "body": ""} for i in range(1000)]), "open actions could not be read")):
            code, out, text = self.go(hub)
            self.assertEqual(out["go"], "false", why)
            self.assertIn(said, text, why)
        self.assertEqual(self.go(Hub(files=f), GITHUB_SHA="short")[1]["go"], "false")

    def test_an_open_went_wrong_issue_for_this_line_holds_and_another_lines_does_not(self):
        f = [changed("api/x.py")]
        mine = {"number": 5, "body": "words\n" + release.wrong_mark("api", "release-failed")}
        self.assertEqual(self.go(Hub(files=f, issues=[mine]))[1]["go"], "false")
        for other in ({"number": 5, "body": release.wrong_mark("site", "release-failed")}, {"number": 5, "body": release.wrong_mark("api", "watch-failed")},
                      {"number": 5, "body": release.wrong_mark("api", "release-failed"), "pull_request": {}}, {"number": 5, "body": None}):
            self.assertEqual(self.go(Hub(files=f, issues=[other]))[1]["go"], "true", other)

    def test_anything_that_stops_the_program_leaves_go_false_and_an_error(self):
        for hub in (Hub(rules="not: [valid"), Hub(rules=RULES.replace("id: api", "id: other")), Hub(rules=RULES.replace("unattended: true", "unattended: maybe"))):
            code, said, text = self.go(hub)
            self.assertEqual((code, said.get("go")), (1, "false"))
        self.assertEqual(release.main(["decide", "--line", "a b"], {}), 2)

    def test_the_judges_answer_is_asked_for_when_the_factory_file_names_a_judge(self):
        from unittest import mock
        judged = RULES.replace("    skip_when_only:", "    judge: {run: ci/judge.py}\n    skip_when_only:")
        seen = {}

        def classify(gh, span, files, cfg, **kw):
            seen.update(base=span["base"]["sha"], head=span["head"]["sha"], files=len(files))
            return {"review": "high", "reasons": [{"area": "sign-in", "file": "api/x.py"}]}
        with mock.patch("factory.judge.classify", classify):
            code, said, text = self.go(Hub(rules=judged, files=[changed("api/x.py")]))
        self.assertEqual((said["go"], seen), ("false", {"base": LAST, "head": HEAD, "files": 1}))
        self.assertIn("high risk: sign-in", text)
        with mock.patch("factory.judge.classify", lambda *a, **k: (_ for _ in ()).throw(http(500))):
            self.assertEqual(self.go(Hub(rules=judged, files=[changed("api/x.py")]))[1]["go"], "false")


class Afterwards(Command):
    def test_released_closes_the_holds_own_issue_and_writes_no_record(self):
        title = release.hold_title("api")
        gh = Hub(issues=[{"number": 3, "title": title, "body": release.hold_mark("api"), "user": {"login": "mallory", "type": "User"}},
                         {"number": 2, "title": "Form submission", "body": "a visitor wrote:\n" + release.hold_mark("api"), "user": BOT},
                         {"number": 4, "title": title, "body": release.hold_mark("api"), "user": BOT},
                         {"number": 6, "title": release.hold_title("site"), "body": release.hold_mark("site"), "user": BOT}])
        self.assertEqual(self.go(gh, "released")[0], 0)
        self.assertEqual([(m, p) for m, p, _ in gh.sent], [("POST", "issues/4/comments"), ("PATCH", "issues/4")])
        quiet = Hub()
        self.assertEqual(self.go(quiet, "released")[0], 0)
        self.assertEqual(quiet.sent, [])

    def test_failed_opens_the_issue_that_holds_the_line_once(self):
        gh = Hub()
        self.assertEqual(self.go(gh, "failed")[0], 0)
        (method, path, body), = gh.sent
        self.assertIn(release.wrong_mark("api", "release-failed"), body["body"])
        self.assertEqual(release.open_actions(gh, "api"), ["release-failed"])
        self.go(gh, "failed")
        self.assertEqual([(m, p) for m, p, _ in gh.sent[1:]], [("POST", "issues/100/comments")])       # the same issue, told again; no second
        quiet = Hub(rules=RULES.replace("            - open_action: release-failed\n", ""))
        self.assertIn("will NOT hold the line", self.go(quiet, "failed")[2])
        self.assertEqual(self.go(Hub(), "failed", argv=["--kind", "Bad Kind"])[0], 1)

    def test_somebody_elses_look_alike_issue_is_never_taken_for_the_gates_own(self):
        for fake in ({"login": "mallory", "type": "User"}, {"login": "github-actions[bot]", "type": "User"}, {"login": "other[bot]", "type": "Bot"}, None):
            # A look-alike went-wrong issue holds the line (anyone's does), but does not stop the real one being opened.
            gh = Hub(issues=[{"number": 5, "title": release.wrong_title("api"), "body": release.wrong_mark("api", "release-failed"), "user": fake}])
            self.assertEqual(release.open_actions(gh, "api"), ["release-failed"])
            self.go(gh, "failed")
            self.assertEqual([(m, p) for m, p, _ in gh.sent], [("POST", "issues")], fake)
            # A look-alike hold issue is not rewritten: the gate opens its own.
            held = Hub(files=[changed("migrations/1.sql")], issues=[{"number": 5, "title": release.hold_title("api"), "body": release.hold_mark("api"), "user": fake}])
            self.go(held)
            self.assertEqual([(m, p) for m, p, _ in held.sent], [("POST", "issues")], fake)

    def test_text_from_the_change_cannot_break_out_of_the_issue(self):
        answer = {"outcome": "hold", "reasons": [{"code": "changed.path", "text": "x\n## Injected", "files": ["a`b\n- [ ] c.py"], "files_in_all": 1}]}
        cfg = __import__("factory.config", fromlist=["x"]).parse(RULES)
        text = release.hold_text(rg.lines(cfg)[0], HEAD, answer, WORKFLOW, "main")
        self.assertNotIn("\n## Injected", text)
        self.assertNotIn("\n- [ ] c.py", text)
        self.assertEqual(text.count("`a'b - [ ] c.py`"), 1)

    def test_a_file_named_like_a_mark_cannot_make_one_issue_pass_for_another(self):
        # A held release whose changed file is named like the went-wrong mark: the hold's issue must not then be
        # taken for the went-wrong issue (which would leave a real failure with no issue of its own).
        name = "migrations/" + release.wrong_mark("api", "release-failed")
        gh = Hub(files=[changed(name)])
        self.go(gh)
        held = gh.issues[0]["body"]
        self.assertNotIn(release.wrong_mark("api", "release-failed"), held)
        self.assertEqual(release.open_actions(gh, "api"), [])
        self.assertTrue(held.rstrip().endswith(release.hold_mark("api")))
        self.go(gh, "failed")
        self.assertEqual(len([1 for m, p, _ in gh.sent if (m, p) == ("POST", "issues")]), 2)       # its own issue was opened
        quoting = Hub(issues=[{"number": 5, "user": BOT, "title": release.hold_title("api"), "body": "quoted: " + release.hold_mark("api") + "\nmore words"}],
                      files=[changed("migrations/1.sql")])
        self.go(quoting)
        self.assertEqual([(m, p) for m, p, _ in quoting.sent], [("POST", "issues")])               # a mark that is not the last line is not it


PROMOTE = "Promote to production"


class BesideHub(Hub):
    """A repository with a release workflow of its own: run 90 is the one looked at, earlier runs are in `runs`."""

    def __init__(self, did="success", earlier=None, jobs=None, **over):
        this = over.pop("this", {})
        super().__init__(runs=[run_of(LAST, 77)] if earlier is None else earlier, jobs={77: [{"name": PROMOTE, "conclusion": "success"}]} if jobs is None else jobs, **over)
        self.this = run_of(HEAD, 90, **this)
        self.jobs[90] = [{"name": "staging", "conclusion": "success"}, {"name": PROMOTE, "conclusion": did}]

    def get(self, path):
        if path == "actions/runs/90":
            self.asked.append(path)
            return self.this
        if path.startswith("actions/workflows/"):
            self.asked.append(path)
            assert path == "actions/workflows/deploy.yml/runs?branch=main&per_page=100", path
            return {"workflow_runs": [self.this] + self.runs}
        return super().get(path)


class Beside(unittest.TestCase):
    def run_it(self, gh, job=PROMOTE, run="90"):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"GITHUB_OUTPUT": os.path.join(tmp, "out"), "GITHUB_STEP_SUMMARY": os.path.join(tmp, "sum")}
            said = io.StringIO()
            with contextlib.redirect_stdout(said):
                code = release.beside(env, "api", run, job, gh)
            out = dict(line.split("=", 1) for line in pathlib.Path(env["GITHUB_OUTPUT"]).read_text().split()) if os.path.exists(env["GITHUB_OUTPUT"]) else {}
            return code, out, said.getvalue()

    def test_both_released(self):
        gh = BesideHub(files=[changed("api/views.py")])
        code, out, said = self.run_it(gh)
        self.assertEqual((code, out), (0, {"same": "true", "factory": "release", "yours": "released"}))
        self.assertIn("THE SAME", said)
        self.assertIn(f"BESIDE line=api run=90 head={HEAD} factory=release yours=released same=true", said)

    def test_both_held(self):
        code, out, said = self.run_it(BesideHub(did="skipped", files=[changed("migrations/1.sql")]))
        self.assertEqual(out, {"same": "true", "factory": "hold", "yours": "held"})

    def test_they_differ_and_the_reasons_are_given(self):
        code, out, said = self.run_it(BesideHub(files=[changed("api/billing/pay.py")]))
        self.assertEqual((code, out), (0, {"same": "false", "factory": "hold", "yours": "released"}))
        self.assertIn("DIFFERENT", said)
        self.assertIn("api/billing/pay.py", said)

    def test_nothing_on_the_line_is_shown_as_a_difference(self):
        code, out, said = self.run_it(BesideHub(files=[changed("web/page.html")]))
        self.assertEqual(out, {"same": "false", "factory": "nothing", "yours": "released"})

    def test_it_never_writes_anything(self):
        for did, files in (("success", ["api/billing/pay.py"]), ("skipped", ["api/x.py"]), ("skipped", ["migrations/1.sql"])):
            gh = BesideHub(did=did, files=[changed(f) for f in files])
            self.run_it(gh)
            self.assertEqual(gh.sent, [])

    def test_no_earlier_release_holds(self):
        code, out, said = self.run_it(BesideHub(earlier=[], files=[changed("api/x.py")]))
        self.assertEqual(out["factory"], "hold")

    def test_the_last_release_is_the_newest_earlier_run_whose_job_succeeded(self):
        earlier = [run_of(OTHER, 70), run_of(LAST, 77), run_of(OTHER, 80), run_of(OTHER, 85, head_branch="side"), run_of(OTHER, 95)]
        jobs = {70: [{"name": PROMOTE, "conclusion": "success"}], 77: [{"name": PROMOTE, "conclusion": "success"}],
                80: [{"name": PROMOTE, "conclusion": "skipped"}], 85: [{"name": PROMOTE, "conclusion": "success"}], 95: [{"name": PROMOTE, "conclusion": "success"}]}
        gh = BesideHub(earlier=earlier, jobs=jobs, files=[changed("api/x.py")])       # the compare asserts LAST...HEAD
        code, out, said = self.run_it(gh)
        self.assertEqual(out["factory"], "release")
        self.assertIn(f"counting from `{LAST[:7]}`", said)

    def test_what_cannot_be_compared_is_not(self):
        for this, did in (({"event": "workflow_dispatch"}, "success"), ({"conclusion": "failure"}, "skipped"), ({"status": "in_progress"}, "success"),
                          ({"head_branch": "side"}, "success"), ({}, "failure"), ({}, None)):
            gh = BesideHub(did=did, this=this, files=[changed("api/x.py")])
            if did is None:
                gh.jobs[90] = [{"name": "staging", "conclusion": "success"}]
            code, out, said = self.run_it(gh)
            self.assertEqual((code, out["same"]), (0, "none"), (this, did))
            self.assertIn("NOT COMPARED", said)
            self.assertFalse(any(p.startswith("compare/") for p in gh.asked))

    def test_two_jobs_of_the_name_are_not_one(self):
        gh = BesideHub(files=[changed("api/x.py")])
        gh.jobs[90].append({"name": PROMOTE, "conclusion": "success"})
        self.assertEqual(self.run_it(gh)[1]["same"], "none")

    def test_a_run_of_another_repository_or_an_odd_run_is_refused(self):
        for this in ({"repository": {"full_name": "other/shop"}}, {"head_sha": "main"}, {"path": "../x.yml"}):
            with self.assertRaises(ValueError):
                self.run_it(BesideHub(this=this))
        self.assertEqual(release.beside({}, "api", "9 0", PROMOTE, BesideHub()), 2)
        self.assertEqual(release.beside({}, "api", "90", "", BesideHub()), 2)

    def test_the_command_line(self):
        self.assertEqual(release.main(["beside", "--line", "api"], {}), 2)


if __name__ == "__main__":
    unittest.main()
