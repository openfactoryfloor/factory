import contextlib
import io
import json
import os
import tempfile
import unittest
import urllib.error

from factory import release, release_gate as rg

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
          released_by: {workflow: .github/workflows/deploy.yml, job: production}
people:
  action_needed: [octocat, "not a login"]
"""


def http(code):
    return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(b""))


def record(sha=LAST, ident=1, run=77, when="2026-01-01T00:00:00Z", env="factory-api"):
    return {"id": ident, "sha": sha, "environment": env, "created_at": when, "payload": {"run_id": str(run)}}


def run_of(sha=LAST, **over):
    # Started by hand unless a test says otherwise: a record with none before it is believed only from such a run.
    return {"repository": {"full_name": "example/shop"}, "path": WORKFLOW, "head_branch": "main", "event": "workflow_dispatch", "head_sha": sha,
            "triggering_actor": {"login": "octocat", "type": "User"}, **over}


class Hub:
    repo = "example/shop"

    def __init__(self, rules=RULES, records=None, runs=None, jobs=None, files=(), status="ahead", issues=(), successes=None, rules_at=None):
        self.rules, self.records = rules, [record()] if records is None else records
        self.rules_at, self.read = rules_at or {}, []
        self.runs = {"77": run_of()} if runs is None else runs
        self.jobs = {"77": [{"name": "production", "conclusion": "success"}]} if jobs is None else jobs
        keep = lambda v: v if isinstance(v, Exception) else list(v)      # noqa: E731
        self.files, self.status, self.issues, self.sent = keep(files), status, keep(issues), []
        self.successes = successes

    def raw_file(self, path, ref):
        self.read.append((path, ref))
        assert path == "factory.yml", path
        found = self.rules_at.get(ref, self.rules)
        if found is None:
            raise http(404)
        return found

    def get(self, path):
        if path.startswith("deployments?"):
            return self.records
        if path.startswith("deployments/"):
            ident = int(path.split("/")[1])
            return [{"state": "success"}] if self.successes is None or ident in self.successes else [{"state": "failure"}]
        if path.startswith("actions/runs/"):
            ident = path.split("/")[2].split("?")[0]
            if ident not in self.runs:
                raise http(404)
            if isinstance(self.runs[ident], Exception):
                raise self.runs[ident]
            return {"jobs": self.jobs.get(ident, [])} if "/jobs" in path else self.runs[ident]
        if path.startswith("compare/"):
            assert path == f"compare/{LAST}...{HEAD}", path
            if isinstance(self.files, Exception):
                raise self.files
            return {"status": self.status, "files": self.files}
        raise AssertionError(path)

    def pages(self, path, limit):
        if path.startswith("deployments?"):
            return self.records[:limit]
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
        if (method, path) == ("POST", "deployments"):
            return b'{"id": 9}'
        return b"{}"


BOT = {"login": "github-actions[bot]", "type": "Bot"}


def changed(name, **more):
    return {"filename": name, "status": "modified", **more}


def env_for(folder, **over):
    return {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t0ken", "GITHUB_SHA": HEAD, "GITHUB_REF": "refs/heads/main", "EVENT": "push", "TYPED": "",
            "GITHUB_RUN_ID": "88", "GITHUB_ACTOR": "octocat", "GITHUB_OUTPUT": os.path.join(folder, "out"), "GITHUB_STEP_SUMMARY": os.path.join(folder, "summary"), **over}


class Command(unittest.TestCase):
    def go(self, gh, command="decide", argv=(), **over):
        from unittest import mock
        with tempfile.TemporaryDirectory() as folder:
            env = env_for(folder, **over)
            out, err = io.StringIO(), io.StringIO()
            with mock.patch("factory.review_gate.GitHub", return_value=gh), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = release.main([command, "--line", "api", *argv], env)
            written = open(env["GITHUB_OUTPUT"]).read() if os.path.exists(env["GITHUB_OUTPUT"]) else ""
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
        gh = Hub(records=[], files=http(500), issues=http(500))
        self.assertEqual(self.go(gh, EVENT="workflow_dispatch", TYPED="release")[1], {"go": "true", "outcome": "release"})
        for over in ({"EVENT": "workflow_dispatch", "TYPED": "Release"}, {"EVENT": "workflow_dispatch", "TYPED": ""},
                     {"EVENT": "workflow_dispatch", "TYPED": "release", "GITHUB_REF": "refs/heads/mine"}, {"EVENT": "push", "GITHUB_REF": "refs/heads/mine"},
                     {"EVENT": "schedule"}, {"EVENT": "pull_request_target", "TYPED": "release"}):
            self.assertEqual(self.go(Hub(files=[changed("api/x.py")]), **over)[1]["go"], "false", over)

    def test_the_switch(self):
        for value, go in (("", "true"), ("on", "true"), ("TRUE", "true"), ("off", "false"), ("Off ", "false"), ("0", "false"), ("maybe", "false")):
            self.assertEqual(self.go(Hub(files=[changed("api/x.py")]), FACTORY_UNATTENDED_RELEASES=value)[1]["go"], go, value)

    def test_a_record_of_the_last_release_is_believed_only_from_the_real_releasing_run(self):
        f = [changed("api/x.py")]
        for why, hub in (("no record", Hub(files=f, records=[])),
                         ("another environment", Hub(files=f, records=[record(env="production")])),
                         ("not a success", Hub(files=f, successes=[])),
                         ("no such run", Hub(files=f, runs={})),
                         ("another workflow", Hub(files=f, runs={"77": run_of(path=".github/workflows/mine.yml")})),
                         ("another branch", Hub(files=f, runs={"77": run_of(head_branch="mine")})),
                         ("another repository", Hub(files=f, runs={"77": run_of(repository={"full_name": "evil/shop"})})),
                         ("another commit", Hub(files=f, runs={"77": run_of(sha=OTHER)})),
                         ("a pull request's run", Hub(files=f, runs={"77": run_of(event="pull_request")})),
                         ("the job was skipped", Hub(files=f, jobs={"77": [{"name": "production", "conclusion": "skipped"}]})),
                         ("another job succeeded", Hub(files=f, jobs={"77": [{"name": "staging", "conclusion": "success"}]})),
                         ("no run named", Hub(files=f, records=[{**record(), "payload": {}}])),
                         ("a run id that is not a number", Hub(files=f, records=[{**record(), "payload": {"run_id": "77/../1"}}])),
                         ("the run could not be read", Hub(files=f, runs={"77": http(500)})),
                         ("released_by not set", Hub(files=f, rules=RULES.replace("          released_by: {workflow: .github/workflows/deploy.yml, job: production}\n", "")))):
            code, said, text = self.go(hub)
            self.assertEqual((said["go"], said["outcome"]), ("false", "hold"), why)
            self.assertIn("no record of the last release", text, why)

    def test_a_record_is_checked_against_the_settings_at_the_release_before_it(self):
        # The attack: a merged commit C renames the releasing job to one that succeeds in every run, a held run
        # included; a forged record at C then names C's own held run. Checked against the commit now being released
        # it would pass, and hide C. Checked against the release before it (LAST, where the job is `production`) it
        # does not.
        loosened = RULES.replace("job: production", "job: staging")
        forged = record(sha=OTHER, ident=2, run=99, when="2026-02-01T00:00:00Z")
        held_run = {"99": [{"name": "staging", "conclusion": "success"}, {"name": "production", "conclusion": "skipped"}]}
        gh = Hub(rules=loosened, rules_at={LAST: RULES, OTHER: loosened}, files=[changed("factory.yml"), changed("migrations/9.sql")],
                 records=[forged, record()], runs={"77": run_of(), "99": run_of(sha=OTHER, event="push")},
                 jobs={"77": [{"name": "production", "conclusion": "success"}], **held_run})
        code, said, text = self.go(gh)                       # the fake refuses any comparison but LAST...HEAD
        self.assertEqual(said["go"], "false")
        self.assertIn("the rules that judge changes were themselves changed", text)
        # Once a release made under the old settings has carried the change out, the new settings are what the next
        # record is checked against.
        carried = record(sha=OTHER, ident=2, run=99, when="2026-02-01T00:00:00Z")
        later = record(sha=HEAD, ident=3, run=55, when="2026-03-01T00:00:00Z")
        gh = Hub(rules=loosened, rules_at={LAST: RULES, OTHER: loosened}, records=[later, carried, record()],
                 runs={"77": run_of(), "99": run_of(sha=OTHER), "55": run_of(sha=HEAD, event="push")},
                 jobs={"77": [{"name": "production", "conclusion": "success"}], "99": [{"name": "production", "conclusion": "success"}],
                       "55": [{"name": "staging", "conclusion": "success"}]})
        line = rg.lines(__import__("factory.config", fromlist=["x"]).parse(loosened))[0]
        self.assertEqual(release.last_release(gh, line, "main"), HEAD)

    def test_the_first_record_believed_must_be_a_persons_own_start(self):
        f = [changed("api/x.py")]
        self.assertEqual(self.go(Hub(files=f, runs={"77": run_of(event="push")}))[1]["go"], "false")       # nothing before it, and a merge's run
        self.assertEqual(self.go(Hub(files=f))[1]["go"], "true")                                              # started by hand
        for who in ({"login": "github-actions[bot]", "type": "Bot"}, {"login": "octocat", "type": "Bot"}, {"login": "an app", "type": "User"}, None):
            self.assertEqual(self.go(Hub(files=f, runs={"77": run_of(triggering_actor=who, actor=who)}))[1]["go"], "false", who)   # by hand, not by a person
        self.assertEqual(self.go(Hub(files=f, runs={"77": run_of(triggering_actor=None, actor={"login": "octocat", "type": "User"})}))[1]["go"], "true")
        # With as many records as are ever read, older ones may be out of sight: not known.
        many = [record(ident=i, when=f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z") for i in range(1, release.MAX_RECORDS + 1)]
        self.assertEqual(self.go(Hub(files=f, records=many))[1]["go"], "false")
        self.assertEqual(self.go(Hub(files=f, records=many[:5]))[1]["go"], "true")
        gone = Hub(files=f, rules_at={LAST: None})                                                            # no factory file at that commit
        self.assertEqual(self.go(gone)[1]["go"], "false")
        unreadable = Hub(files=f, rules_at={LAST: "not: [valid"})
        self.assertEqual(self.go(unreadable)[1]["go"], "false")

    def test_a_start_by_a_machine_is_not_a_persons(self):
        for actor in ("github-actions[bot]", "dependabot[bot]", "", "some app"):
            gh = Hub(records=[], files=[changed("migrations/1.sql")])
            code, said, text = self.go(gh, EVENT="workflow_dispatch", TYPED="release", GITHUB_ACTOR=actor)
            self.assertEqual(said["go"], "false", actor)
            self.assertEqual(gh.sent, [], actor)                # and nobody's waiting issue is written over
        self.assertEqual(self.go(Hub(records=[]), EVENT="workflow_dispatch", TYPED="release", GITHUB_ACTOR="bot", GITHUB_TRIGGERING_ACTOR="octocat")[1]["go"], "true")

    def test_the_judge_is_read_from_the_commit_being_released(self):
        from unittest import mock
        judged = RULES.replace("    skip_when_only:", "    judge: {run: ci/judge.py}\n    skip_when_only:")
        seen = {}
        with mock.patch("factory.judge.classify", lambda gh, span, files, cfg, **kw: seen.update(ref=span["base"]["repo"]["default_branch"]) or {"review": "code", "reasons": []}):
            self.go(Hub(rules=judged, files=[changed("api/x.py")]))
        self.assertEqual(seen, {"ref": HEAD})

    def test_a_false_newer_record_is_passed_over_for_the_genuine_older_one(self):
        gh = Hub(files=[changed("api/x.py")], records=[record(sha=OTHER, ident=2, run=99, when="2026-02-01T00:00:00Z"), record()],
                 runs={"77": run_of(), "99": run_of(sha=OTHER, path=".github/workflows/mine.yml")})
        self.assertEqual(self.go(gh)[1]["go"], "true")       # compared against LAST: the fake refuses any other comparison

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
    def test_released_writes_the_record_naming_this_run_and_closes_the_hold(self):
        title = release.hold_title("api")
        gh = Hub(issues=[{"number": 3, "title": title, "body": release.hold_mark("api"), "user": {"login": "mallory", "type": "User"}},
                         {"number": 2, "title": "Form submission", "body": "a visitor wrote:\n" + release.hold_mark("api"), "user": BOT},
                         {"number": 4, "title": title, "body": release.hold_mark("api"), "user": BOT},
                         {"number": 6, "title": release.hold_title("site"), "body": release.hold_mark("site"), "user": BOT}])
        code, _, text = self.go(gh, "released")
        self.assertEqual(code, 0)
        made = gh.sent[0]
        self.assertEqual((made[0], made[1], made[2]["ref"], made[2]["environment"], made[2]["payload"], made[2]["required_contexts"], made[2]["auto_merge"]),
                         ("POST", "deployments", HEAD, "factory-api", {"run_id": "88"}, [], False))
        self.assertEqual((gh.sent[1][1], gh.sent[1][2]["state"]), ("deployments/9/statuses", "success"))
        self.assertEqual([(m, p) for m, p, _ in gh.sent[2:]], [("POST", "issues/4/comments"), ("PATCH", "issues/4")])
        self.assertEqual(self.go(Hub(), "released", GITHUB_RUN_ID="")[0], 1)

    def test_a_record_it_wrote_is_one_it_would_believe(self):
        gh = Hub()
        self.go(gh, "released")
        body = gh.sent[0][2]
        written = {"id": 9, "sha": body["ref"], "environment": body["environment"], "created_at": "2026-03-01T00:00:00Z", "payload": body["payload"]}
        after = Hub(records=[written], runs={"88": run_of(sha=HEAD)}, jobs={"88": [{"name": "production", "conclusion": "success"}]})
        cfg, line = __import__("factory.config", fromlist=["x"]).parse(RULES), None
        line = rg.lines(cfg)[0]
        self.assertEqual(release.last_release(after, line, "main"), HEAD)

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


if __name__ == "__main__":
    unittest.main()
