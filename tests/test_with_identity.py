"""No stored credential (docs/AUTOMATIC_REVIEWER.md and docs/BUILDER.md, "No stored credential"): the third way for the
factory to reach its model. The claude program trades the job's GitHub identity token for access through a Claude
Console federation rule, so no credential is stored anywhere.

Each workflow that asks the model has a -with-identity version: the same file with EXACTLY the differences below (its
name, a line saying what it is, and `id-token: write` for the one job that asks the model), so that the two cannot
drift and a caller that grants no `id-token` keeps working exactly as before. The Claude Console values are plain
inputs in both, identifiers and not secrets. Nothing here reaches the network: the identity token comes from a
made-up opener and the model's program is a made-up `run`."""
import contextlib
import io
import json
import os
import pathlib
import re
import stat
import subprocess
import unittest

import yaml

from factory import builder, reviewer, reviewer_health

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github/workflows"

# The Claude Console values, in every workflow that asks the model (the plain ones too: harmless without id-token).
CONSOLE_IN = '''      claude_organization_id:
        description: >-
          With no stored credential: the Claude Console organisation id (docs/AUTOMATIC_REVIEWER.md, "No stored
          credential"). An identifier, not a secret. It needs this workflow's -with-identity version.
        type: string
        default: ""
      claude_service_account_id:
        description: With no stored credential, the Claude Console service account id (svac_…). An identifier.
        type: string
        default: ""
      claude_federation_rule_id:
        description: With no stored credential, the Claude Console federation rule id. An identifier.
        type: string
        default: ""
      claude_workspace_id:
        description: With no stored credential, the Claude Console workspace id (wrkspc_…), when the rule covers several. An identifier.
        type: string
        default: ""
'''
ENV_AFTER = "          CLAUDE_CODE_OAUTH_TOKEN: ${{ secrets.claude_code_oauth_token }}\n"
ENV_IN = '''          ANTHROPIC_ORGANIZATION_ID: ${{ inputs.claude_organization_id }}
          ANTHROPIC_SERVICE_ACCOUNT_ID: ${{ inputs.claude_service_account_id }}
          ANTHROPIC_FEDERATION_RULE_ID: ${{ inputs.claude_federation_rule_id }}
          ANTHROPIC_WORKSPACE_ID: ${{ inputs.claude_workspace_id }}
'''

# Each workflow that asks the model, and its one job that does.
MODEL_JOBS = {"reviewer": "review", "reviewer-health": "check", "hopper-review": "review", "builder": "build"}
ID_LINE = "      id-token: write            # with no stored credential: this job's GitHub identity, for the claude program alone\n"


def intro(name: str) -> str:
    return (f"# WITH IDENTITY (\"No stored credential\" in the guide): this is {name}.yml with exactly these differences, held by\n"
            f"# tests/test_with_identity.py: its name, this note, and `id-token: write` for the job `{MODEL_JOBS[name]}`, which asks the model.\n"
            "# With the Claude Console values given and no stored credential, the claude program trades that job's GitHub\n"
            "# identity token for access. The caller grants `id-token: write`; a stored credential, when given, still comes first.\n")


def made_from_plain(name: str, text: str) -> str:
    first = f"name: {name}\n"
    assert text.startswith(first) and text.count("\non:\n") == 1
    text = f"name: {name}-with-identity\n" + text[len(first):]
    text = text.replace("\non:\n", "\n" + intro(name) + "\non:\n")
    job = re.search(rf"\n  {re.escape(MODEL_JOBS[name])}:\n", text)
    perms = text.index("\n    permissions:\n", job.end() - 1) + len("\n    permissions:\n")
    block = re.match(r"(?:      [^\n]*\n)+", text[perms:])
    at = perms + block.end()
    return text[:at] + ID_LINE + text[at:]


STARTER = ROOT / "starter/factory-reviewer.yml"
STARTER_WITH = ROOT / "starter/factory-reviewer-with-identity.yml"
STARTER_DIFFERENCES = [
    ("""# Starter workflow for the automatic reviewer. Copy it to `.github/workflows/factory-reviewer.yml` in your repository.
""", """# Starter workflow for the automatic reviewer WITH NO STORED CREDENTIAL: its model is reached through a Claude Console
# organisation (docs/AUTOMATIC_REVIEWER.md, "No stored credential"). Copy it to `.github/workflows/factory-reviewer.yml`
# in your repository, in place of starter/factory-reviewer.yml.
"""),
    ("""# 40-character commit id of the Open Factory Floor version you are adopting: one later than v0.76.0, to be started as below.
""", """# 40-character commit id of the Open Factory Floor version you are adopting: v0.119.0 or later.
"""),
    ("""#   3. One repository secret for the model: CLAUDE_CODE_OAUTH_TOKEN (a Claude subscription, from
#      `claude setup-token`) or ANTHROPIC_API_KEY. Keep the line below that matches and delete the other.
""", """#   3. In place of a secret for the model, four repository VARIABLES (Settings, Secrets and variables, Actions,
#      Variables): ANTHROPIC_ORGANIZATION_ID, ANTHROPIC_SERVICE_ACCOUNT_ID, ANTHROPIC_FEDERATION_RULE_ID and, when
#      the rule covers several workspaces, ANTHROPIC_WORKSPACE_ID. Your Claude Console administrator makes them.
#      Leave CLAUDE_CODE_OAUTH_TOKEN and ANTHROPIC_API_KEY unset: either one, when set, comes first.
"""),
    ("""      checks: read
    uses: openfactoryfloor/factory/.github/workflows/reviewer.yml@COMMIT
""", """      checks: read
      id-token: write            # this job's GitHub identity, traded for the model's access by the claude program alone
    uses: openfactoryfloor/factory/.github/workflows/reviewer-with-identity.yml@COMMIT
"""),
    ("""      force: ${{ inputs.force || false }}
""", """      force: ${{ inputs.force || false }}
      claude_organization_id: ${{ vars.ANTHROPIC_ORGANIZATION_ID }}
      claude_service_account_id: ${{ vars.ANTHROPIC_SERVICE_ACCOUNT_ID }}
      claude_federation_rule_id: ${{ vars.ANTHROPIC_FEDERATION_RULE_ID }}
      claude_workspace_id: ${{ vars.ANTHROPIC_WORKSPACE_ID }}
"""),
]


def starter_from_plain(text: str) -> str:
    for old, new in STARTER_DIFFERENCES:
        assert text.count(old) == 1, old[:80]
        text = text.replace(old, new)
    return text


class Files(unittest.TestCase):
    def test_each_with_identity_workflow_is_its_plain_one_with_exactly_these_differences(self):
        for name in MODEL_JOBS:
            with self.subTest(name):
                plain = (WORKFLOWS / f"{name}.yml").read_text()
                self.assertEqual((WORKFLOWS / f"{name}-with-identity.yml").read_text(), made_from_plain(name, plain))

    def test_only_the_model_job_is_given_the_identity_and_the_plain_files_ask_for_nothing_new(self):
        for name, job in MODEL_JOBS.items():
            plain = yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text())
            self.assertFalse([j for j, v in plain["jobs"].items() if "id-token" in v.get("permissions", {})], name)
            flow = yaml.safe_load((WORKFLOWS / f"{name}-with-identity.yml").read_text())
            self.assertEqual([j for j, v in flow["jobs"].items() if "id-token" in v.get("permissions", {})], [job], name)
            self.assertEqual(flow["jobs"][job]["permissions"]["id-token"], "write")

    def test_the_console_values_are_plain_inputs_into_the_model_step_alone(self):
        for name, job in MODEL_JOBS.items():
            text = (WORKFLOWS / f"{name}.yml").read_text()
            flow = yaml.safe_load(text)
            called = flow[True]["workflow_call"]
            for value in ("claude_organization_id", "claude_service_account_id", "claude_federation_rule_id", "claude_workspace_id"):
                self.assertEqual(called["inputs"][value]["type"], "string")
                self.assertNotIn(value, called.get("secrets") or {})
            given = [s for j in flow["jobs"].values() for s in j["steps"] if "ANTHROPIC_FEDERATION_RULE_ID" in (s.get("env") or {})]
            self.assertEqual(len(given), 1, name)
            self.assertIn(given[0], flow["jobs"][job]["steps"])
            self.assertIn("CLAUDE_CODE_OAUTH_TOKEN", given[0]["env"])          # the stored credential, when given, still

    def test_only_the_model_step_keeps_the_identity_request(self):
        # Every other step that runs something in the model's job unsets the two variables first, so that only our own
        # fetch, in the model step, can ask GitHub for an identity token. The checkout steps are pinned actions.
        unset = "unset ACTIONS_ID_TOKEN_REQUEST_URL ACTIONS_ID_TOKEN_REQUEST_TOKEN"
        for name, job in MODEL_JOBS.items():
            steps = yaml.safe_load((WORKFLOWS / f"{name}-with-identity.yml").read_text())["jobs"][job]["steps"]
            model = [s for s in steps if "ANTHROPIC_FEDERATION_RULE_ID" in (s.get("env") or {})]
            for step in steps:
                if "run" in step and step not in model:
                    self.assertTrue(step["run"].startswith(unset), (name, step.get("name")))
                elif "run" not in step:
                    self.assertRegex(step["uses"], r"^actions/checkout@[0-9a-f]{40}$")

    def test_the_builder_with_a_pass_offers_no_identity_to_its_model(self):
        text = (WORKFLOWS / "builder-with-pass.yml").read_text()
        self.assertNotIn("claude_organization_id", text)
        self.assertNotIn("id-token", yaml.safe_load(text)["jobs"]["build"]["permissions"])

    def test_the_starter_with_identity_is_the_starter_with_exactly_these_differences(self):
        self.assertEqual(STARTER_WITH.read_text(), starter_from_plain(STARTER.read_text()))
        job = yaml.safe_load(STARTER_WITH.read_text())["jobs"]["review"]
        self.assertEqual(job["permissions"]["id-token"], "write")
        self.assertTrue(all(v.startswith("${{ vars.ANTHROPIC_") for k, v in job["with"].items() if k.startswith("claude_")))
        self.assertNotIn("id-token", STARTER.read_text())                                   # the plain starter: untouched


# THE CALL

TOKEN = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJyZXBvOngveTpyZWY6cmVmcy9oZWFkcy9tYWluIn0.c2lnbmVk"
REQUEST = {"ACTIONS_ID_TOKEN_REQUEST_URL": "https://actions.example.com/idtoken?api-version=2.0",
           "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "made-up-request-token"}
CONSOLE = {"ANTHROPIC_ORGANIZATION_ID": "org-made-up", "ANTHROPIC_FEDERATION_RULE_ID": "fdrl_madeup",
           "ANTHROPIC_SERVICE_ACCOUNT_ID": "svac_madeup", "ANTHROPIC_WORKSPACE_ID": ""}
ENV = {"PATH": "/bin", "GITHUB_TOKEN": "gh-made-up-1234", "GITHUB_REPOSITORY": "example-org/example-repo",
       "GITHUB_REF": "refs/heads/main", **REQUEST, **CONSOLE}
ENVELOPE = json.dumps({"is_error": False, "result": "OK"})


class Clock:
    """A clock on which the model's program takes `took` seconds."""
    def __init__(self, took):
        self.took, self.at = took, 0.0

    def __call__(self):
        self.at, now = self.at + self.took, self.at
        return now


class Opener:
    def __init__(self, value=TOKEN):
        self.value, self.asked = value, []

    def __call__(self, request, timeout):
        self.asked.append(request)
        return contextlib.closing(io.BytesIO(json.dumps({"value": self.value}).encode()))


def call(environ=ENV, stdout=ENVELOPE, code=0, opener=None, **kw):
    seen, opener = {}, opener or Opener()

    def run(command, **given):
        path = given["env"].get("ANTHROPIC_IDENTITY_TOKEN_FILE")
        if path:
            with open(path, encoding="utf-8") as f:
                seen.update(held=f.read(), mode=stat.S_IMODE(os.stat(path).st_mode), path=path)
        seen.update(command=command, **given)
        return subprocess.CompletedProcess(command, code, stdout, "")
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        said = reviewer.call_claude("PROMPT", environ, run=run, identity=lambda e: reviewer.identity_token(e, opener), **kw)
    return said, seen, out.getvalue(), err.getvalue(), opener


class ThirdWay(unittest.TestCase):
    def test_three_states(self):
        self.assertEqual(reviewer.credential({**ENV, "CLAUDE_CODE_OAUTH_TOKEN": "tok-12345678"})["way"], reviewer.STORED)
        self.assertEqual(reviewer.credential({**ENV, "ANTHROPIC_API_KEY": "key-12345678"})["name"], "ANTHROPIC_API_KEY")
        way = reviewer.credential(ENV)
        self.assertEqual(way, {"way": reviewer.IDENTITY, "values": {k: v for k, v in CONSOLE.items() if v}})
        for gone in ("ANTHROPIC_ORGANIZATION_ID", "ANTHROPIC_FEDERATION_RULE_ID"):     # both are needed
            with self.assertRaises(reviewer.ReviewerError) as caught:
                reviewer.credential({**ENV, gone: ""})
            self.assertNotIsInstance(caught.exception, reviewer.IdentityMissing)
            self.assertIn("No model credential", str(caught.exception))
        with self.assertRaises(reviewer.IdentityMissing) as caught:                     # values, but no id-token: write
            reviewer.credential({**ENV, "ACTIONS_ID_TOKEN_REQUEST_URL": ""})
        self.assertIn("id-token: write", str(caught.exception))
        with self.assertRaises(reviewer.ReviewerError):
            reviewer.credential({**ENV, "ANTHROPIC_ORGANIZATION_ID": "org made up\n"})

    def test_the_program_is_given_the_file_and_the_values_never_the_request_or_a_stored_credential(self):
        said, seen, out, err, opener = call()
        self.assertEqual(said, "OK")
        env = seen["env"]
        self.assertEqual((seen["held"], seen["mode"]), (TOKEN, 0o600))
        self.assertEqual({k: env[k] for k in env if k.startswith("ANTHROPIC_")},
                         {"ANTHROPIC_ORGANIZATION_ID": "org-made-up", "ANTHROPIC_FEDERATION_RULE_ID": "fdrl_madeup",
                          "ANTHROPIC_SERVICE_ACCOUNT_ID": "svac_madeup", "ANTHROPIC_IDENTITY_TOKEN_FILE": seen["path"]})
        for name in (*REQUEST, "GITHUB_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"):
            self.assertNotIn(name, env)
        self.assertNotIn("--bare", seen["command"])                     # the program exchanges only when not bare
        self.assertFalse(os.path.dirname(seen["path"]).startswith(seen["cwd"]))
        self.assertFalse(os.path.exists(seen["path"]))                  # gone when the call ends
        self.assertFalse(os.path.exists(os.path.dirname(seen["path"])))
        self.assertEqual(out, "::add-mask::" + TOKEN + "\n")            # masked at once, and nothing else printed
        self.assertEqual(err.strip(), "The model is reached with no stored credential: this job's GitHub identity, "
                                      "through the Claude Console's federation rule fdrl_madeup.")
        (asked,) = opener.asked
        self.assertEqual(asked.full_url, "https://actions.example.com/idtoken?api-version=2.0&audience=https%3A%2F%2Fapi.anthropic.com")
        self.assertEqual(asked.get_header("Authorization"), "Bearer made-up-request-token")

    def test_fetched_again_for_each_call(self):
        opener = Opener()
        call(opener=opener)
        call(opener=opener)
        self.assertEqual(len(opener.asked), 2)

    def test_a_stored_credential_comes_first_and_says_so(self):
        opener = Opener()
        _, seen, out, err, _ = call({**ENV, "CLAUDE_CODE_OAUTH_TOKEN": "tok-12345678"}, opener=opener)
        self.assertEqual(opener.asked, [])
        self.assertEqual(seen["env"]["CLAUDE_CODE_OAUTH_TOKEN"], "tok-12345678")
        self.assertFalse([k for k in seen["env"] if k.startswith("ANTHROPIC_")])
        self.assertIn("stored credential CLAUDE_CODE_OAUTH_TOKEN", err)
        self.assertIn("a stored credential comes first", err)
        self.assertNotIn("tok-12345678", out + err)

    def test_the_builder_s_model_is_refused_the_token_s_directory_and_the_program_s_home(self):
        work = os.path.realpath(self.enterContext(__import__("tempfile").TemporaryDirectory()))
        _, seen, *_ = call(work=work)
        held, home = os.path.dirname(seen["path"]), seen["env"]["HOME"]
        for place in (held, home, os.path.realpath(held), os.path.realpath(home)):        # by name and by real path
            for verb in ("Read", "Edit", "Write"):
                self.assertIn(f"{verb}(/{place}/**)", seen["command"])
        self.assertNotIn(f"Read(/{work}/**)", seen["command"])
        _, plain, *_ = call()                                           # no tools at all otherwise
        self.assertEqual(plain["command"][plain["command"].index("--tools") + 1], "")

    def test_a_refusal_is_told_apart_from_a_crash_and_from_access_lapsing(self):
        refused = json.dumps({"is_error": True, "api_error_status": 401, "subtype": "error"})
        with self.assertRaises(reviewer.IdentityRefused) as caught:                    # at once: the rule does not match
            call(stdout=refused, code=1, clock=Clock(5))
        line = str(caught.exception)
        self.assertIn("status 401", line)
        self.assertIn("repo:example-org/example-repo:ref:refs/heads/main", line)
        self.assertIn("will not help", line)
        self.assertNotIn("\n", line)
        self.assertIsInstance(caught.exception, reviewer.CredentialRefused)            # not worth asking again
        with self.assertRaises(reviewer.ReviewerError) as caught:                      # partway through a long call: run again
            call(stdout=refused, code=1, clock=Clock(1500))
        self.assertNotIsInstance(caught.exception, reviewer.CredentialRefused)
        self.assertIn("ended partway", str(caught.exception))
        self.assertIn("run it again", str(caught.exception))
        self.assertNotIn("rule matches", str(caught.exception))
        with self.assertRaises(reviewer.ReviewerError) as caught:                      # a crash: run again, never "the rule"
            call(stdout="", code=1)
        self.assertNotIsInstance(caught.exception, reviewer.CredentialRefused)
        self.assertIn("run it again", str(caught.exception))
        self.assertNotIn("rule", str(caught.exception))
        with self.assertRaises(reviewer.ReviewerError) as caught:                      # a stored credential: as before
            call({**ENV, "ANTHROPIC_API_KEY": "key-12345678"}, stdout="")
        self.assertNotIsInstance(caught.exception, reviewer.IdentityRefused)

    def test_no_identity_token_is_said_plainly(self):
        for value in ("", "not-a-token"):
            with self.assertRaises(reviewer.NotAsked):
                call(opener=Opener(value))
        with self.assertRaises(reviewer.IdentityMissing):
            reviewer.identity_token({**ENV, "ACTIONS_ID_TOKEN_REQUEST_URL": "http://actions.example.com/x"}, Opener())

    def test_an_answer_carrying_the_identity_token_or_the_request_token_is_thrown_away(self):
        for held in (TOKEN, REQUEST["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]):
            with self.assertRaises(reviewer.ReviewerError) as caught:
                call(stdout=json.dumps({"is_error": False, "result": "here " + held}))
            self.assertIn("thrown away", str(caught.exception))

    def test_git_in_the_builder_s_directory_is_given_no_identity_request(self):
        seen = {}
        old = dict(os.environ)
        os.environ.update(REQUEST)
        try:
            builder.git("/nowhere", "status", run=lambda c, **kw: seen.update(kw) or subprocess.CompletedProcess(c, 0, "", ""))
        finally:
            os.environ.clear()
            os.environ.update(old)
        self.assertFalse(set(REQUEST) & set(seen["env"]))


class OnThePullRequest(unittest.TestCase):
    def test_no_identity_and_a_refused_one_are_notices_never_a_review(self):
        from test_reviewer import FakeGitHub
        out = reviewer.review(FakeGitHub(), 7, dict(CONSOLE), ask=lambda *a: self.fail("asked"), wait=lambda *a: self.fail("waited"))
        self.assertEqual((out["action"], out["notice"], out["warn"]), ("skip", "identity-missing", True))

        def refused(prompt, environ, model):
            raise reviewer.IdentityRefused("With no stored credential, the Claude Console did not accept this job's GitHub identity")
        out = reviewer.review(FakeGitHub(), 7, ENV, ask=refused, wait=lambda *a: "passed")
        self.assertEqual((out["action"], out["notice"], out["warn"]), ("skip", "identity-refused", True))
        gh = FakeGitHub()
        reviewer.record(gh, 7, json.loads(json.dumps(out)), run_gate=lambda: self.fail("gate ran"))
        (_, path, body), = gh.posted
        self.assertTrue(body["body"].startswith("**Automatic review: not done.** The automatic reviewer has no stored credential"))


class Said(unittest.TestCase):
    def test_the_notices_on_a_pull_request(self):
        self.assertIn("no way to reach its model", reviewer.NOTICES["credential-missing"])
        self.assertIn("Claude Console values", reviewer.NOTICES["credential-missing"])
        self.assertIn("id-token: write", reviewer.NOTICES["identity-missing"])
        self.assertIn("federation rule", reviewer.NOTICES["identity-refused"])

    def test_the_health_check_s_issues_fit_the_way(self):
        found = reviewer_health.check_result({"state": reviewer_health.REFUSED, "renewed": None, "read": True, "identity": True})
        self.assertTrue(found["identity"])
        self.assertNotIn("identity", reviewer_health.check_result({"state": reviewer_health.REFUSED, "renewed": None, "read": True}))
        self.assertIn("Claude Console", reviewer_health.BY_IDENTITY[reviewer_health.REFUSED][0])
        self.assertIn("id-token: write", reviewer_health.BY_IDENTITY[reviewer_health.MISSING][1])


if __name__ == "__main__":
    unittest.main()
