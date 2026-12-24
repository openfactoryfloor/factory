"""Merging by itself (factory/merger.py, .github/workflows/merger.yml and merger-with-pass.yml, docs/MERGING.md). The
with-pass workflow and its starter are the plain ones with EXACTLY the differences below. Nothing reaches the network:
GitHub is made up, and so is what the gate decides."""
import pathlib
import unittest
from unittest import mock

import yaml

from factory import config, merger, review_gate, risk

ROOT = pathlib.Path(__file__).resolve().parent.parent
PLAIN = ROOT / ".github/workflows/merger.yml"
WITH_PASS = ROOT / ".github/workflows/merger-with-pass.yml"
STARTER = ROOT / "starter/factory-merger.yml"
STARTER_WITH_PASS = ROOT / "starter/factory-merger-with-pass.yml"

FACTORY_AT_REF = '''      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262   # v4
        with:
          repository: openfactoryfloor/factory
          ref: ${{ inputs.factory_ref }}
          path: factory
          persist-credentials: false
'''
OWN_COMMIT = '''      - name: Find this workflow's own commit
        id: own
        # Written here, in the workflow file, and run before anything of this project is checked out: GitHub's identity
        # token for this job, asked for with an audience of its own and sent nowhere, names the workflow file and its
        # commit (job_workflow_ref, job_workflow_sha). This job runs that commit's code and no other, whatever a caller
        # passes: there is no factory_ref here.
        run: |
          python3 - <<'PY'
          import base64, json, os, re, sys, urllib.parse, urllib.request
          url = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL", "")
          if not url.startswith("https://"):
              sys.exit("::error::This job needs id-token: write from its caller.")
          url += ("&" if "?" in url else "?") + urllib.parse.urlencode({"audience": "open-factory-floor-own-commit"})
          request = urllib.request.Request(url, headers={"Authorization": "Bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]})
          value = json.load(urllib.request.urlopen(request, timeout=20))["value"]
          print("::add-mask::" + value, flush=True)
          part = value.split(".")[1]
          claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
          ref, sha = claims.get("job_workflow_ref") or "", claims.get("job_workflow_sha") or ""
          if not ref.startswith("openfactoryfloor/factory/.github/workflows/merger-with-pass.yml@") or not re.fullmatch(r"[0-9a-f]{40}", sha):
              sys.exit("::error::This is not Open Factory Floor's merger-with-pass workflow, so it asks for no pass.")
          with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
              f.write(f"sha={sha}\\n")
          PY
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262   # v4
        with:
          repository: openfactoryfloor/factory
          ref: ${{ steps.own.outputs.sha }}
          path: factory
          persist-credentials: false
      - name: Get the builder's token from its token address
        id: pass
        working-directory: factory
        env:
          ADDRESS: ${{ inputs.token_address }}
        run: |
          python3 -m factory.builder_pass --address "$ADDRESS"
'''
DIFFERENCES = [
    ("name: merger\n", "name: merger-with-pass\n"),
    ("""# SAFETY. It asks with the builder's account (`builder_token`), never with the workflow's own token: a merge made with
# the workflow's token starts no workflow, so the release after a merge would not run. Nothing here checks out or runs
# a pull request. It never merges, approves or bypasses anything. Pin `uses:` and `factory_ref` to the same full commit id.
""", """# WITH A PASS: this is merger.yml with exactly these differences (tests/test_merger.py holds them). In place of a stored
# `builder_token`, the job sends its GitHub identity token to `token_address` and nowhere else, and is handed a
# short-lived token for the builder's account, masked at once (factory/builder_pass.py). It runs only this workflow's
# own commit of Open Factory Floor, found from the identity token before anything else: there is no factory_ref. No
# pass, no run. The caller grants `id-token: write`. Nothing here checks out or runs a pull request. It never merges,
# approves or bypasses anything.
"""),
    ("""      factory_ref:
        description: The version of Open Factory Floor to run. Use the same commit id as in `uses:`.
        type: string
        required: true
""", ""),
    ("""        type: boolean
        default: false
    secrets:
      builder_token:
        description: >-
          The builder's token (docs/BUILDER.md): the account whose request for auto-merge makes the merge, so that the
          workflows that follow a merge start. The job that asks alone receives it.
        required: false
""", """        type: boolean
        default: false
      token_address:
        description: >-
          The https address that hands the builder's account a short-lived token in exchange for this job's GitHub
          identity token (docs/BUILDER.md, "A token from a token address"). Write it in your workflow file.
        type: string
        required: true
"""),
    ("""      statuses: read
    steps:
""" + FACTORY_AT_REF, """      statuses: read
      id-token: write            # this job's identity token, for the token address alone (and its own commit)
    steps:
""" + OWN_COMMIT),
    ("          FACTORY_BUILDER_TOKEN: ${{ secrets.builder_token }}\n", "          FACTORY_BUILDER_TOKEN: ${{ steps.pass.outputs.token }}\n"),
]
STARTER_DIFFERENCES = [
    ("""# Starter workflow for merging by itself. Copy it to `.github/workflows/factory-merger.yml` in your repository.
""", """# Starter workflow for merging by itself WITH A PASS: in place of a stored FACTORY_BUILDER_TOKEN, a token address that
# someone hosts for you hands the builder's account a short-lived token each run. Copy it to
# `.github/workflows/factory-merger.yml` in your repository, in place of starter/factory-merger.yml.
"""),
    ("""# Replace the placeholder after `@` and after `factory_ref:` (the same value, in BOTH places) with the full
# 40-character commit id of the Open Factory Floor version you are adopting (v0.120.0 or later). It also needs:
""", """# Replace the placeholder after `@` with the full 40-character commit id of the Open Factory Floor version you are
# adopting (v0.120.0 or later), and HOST/PATH with your token address. It also needs:
"""),
    ("""#   3. A repository secret FACTORY_BUILDER_TOKEN, the builder's account (docs/BUILDER.md): it asks for each merge.
""", """#   3. No FACTORY_BUILDER_TOKEN: the token address hands the builder's account a token for each run.
"""),
    ("""      statuses: read
    uses: openfactoryfloor/factory/.github/workflows/merger.yml@COMMIT
    with:
      factory_ref: COMMIT
""", """      statuses: read
      id-token: write            # GitHub's identity token, for the token address alone
    uses: openfactoryfloor/factory/.github/workflows/merger-with-pass.yml@COMMIT
    with:
      token_address: https://HOST/PATH     # written here, never taken from a run's inputs
"""),
    ("""    secrets:
      builder_token: ${{ secrets.FACTORY_BUILDER_TOKEN }}
""", ""),
]


def made(text: str, differences) -> str:
    for old, new in differences:
        assert text.count(old) == 1, old[:80]
        text = text.replace(old, new)
    return text


class TheFiles(unittest.TestCase):
    def test_with_pass_is_merger_with_exactly_these_differences(self):
        self.assertEqual(WITH_PASS.read_text(), made(PLAIN.read_text(), DIFFERENCES))
        self.assertEqual(STARTER_WITH_PASS.read_text(), made(STARTER.read_text(), STARTER_DIFFERENCES))

    def test_the_plain_one_asks_for_no_identity_and_holds_only_the_builder_token(self):
        flow = yaml.safe_load(PLAIN.read_text())
        self.assertNotIn("id-token", flow["jobs"]["merge"]["permissions"])
        self.assertNotIn("contents: write", PLAIN.read_text())
        env = flow["jobs"]["merge"]["steps"][-1]["env"]
        self.assertEqual(env["FACTORY_BUILDER_TOKEN"], "${{ secrets.builder_token }}")
        self.assertEqual(env["GITHUB_TOKEN"], "${{ github.token }}")

    def test_the_pass_one_runs_its_own_commit_only(self):
        flow = yaml.safe_load(WITH_PASS.read_text())
        steps = flow["jobs"]["merge"]["steps"]
        self.assertEqual(steps[0]["id"], "own")
        self.assertEqual(steps[1]["with"]["ref"], "${{ steps.own.outputs.sha }}")
        self.assertNotIn("inputs.factory_ref", WITH_PASS.read_text())                 # (named only in its note: none here)
        self.assertEqual(flow["jobs"]["merge"]["permissions"]["id-token"], "write")


# THE SETTING

class TheSetting(unittest.TestCase):
    BASE = "spec: factory/0.1\nintake: []\n"

    def test_three_values_and_nothing_by_default(self):
        self.assertEqual(config.merge_by_itself(config.parse(self.BASE)), "nothing")
        self.assertNotIn("merge_by_itself", config.parse(self.BASE))                 # a file without it reads as before
        for value in config.MERGE_BY_ITSELF:
            self.assertEqual(config.merge_by_itself(config.parse(self.BASE + f"merge_by_itself: {value}\n")), value)
        for bad in ("always", "true", "[everything]"):
            with self.assertRaises(config.ConfigError):
                config.parse(self.BASE + f"merge_by_itself: {bad}\n")

    def test_the_factory_file_is_high_risk_so_raising_it_is_reviewed_as_such(self):
        cfg = config.parse(self.BASE + "merge_by_itself: everything\n")
        tier = risk.classify([{"filename": config.FILE, "status": "modified"}], cfg)
        self.assertEqual(tier["review"], risk.HIGH)                      # under [code] a person's review; under [code, high] the AI's


# ONE PULL REQUEST

SHA, NEW = "a" * 40, "b" * 40
BUILDER = "builder-account"
OURS = {"enabled_by": {"login": BUILDER}}


class GitHub:
    """GitHub, made up: one pull request, its comments, and the GraphQL calls (as the builder's account)."""
    def __init__(self, pr=None, comments=(), login=BUILDER):
        self.pr = {"number": 7, "state": "open", "draft": False, "node_id": "PR_7", "auto_merge": None, "user": {"login": "writer"},
                   "base": {"ref": "main", "repo": {"id": 1, "default_branch": "main"}}, "head": {"sha": SHA, "repo": {"id": 1}}, **(pr or {})}
        self.comments, self.posted, self.asked, self.login = list(comments), [], [], login
        self.disable_answer, self.enable_answer, self.enable_raises, self.post_fails, self.stays_armed = None, None, False, False, False

    def get(self, path):
        if path.startswith("collaborators/"):
            return {"permission": "write" if path.startswith("collaborators/writer/") else "read"}
        assert path == "pulls/7", path
        return dict(self.pr)

    def pages(self, path, limit):
        return [{"user": {"login": "github-actions[bot]", "type": "Bot"}, "body": b} for b in self.comments]

    def _request(self, method, path, body):
        if self.post_fails:
            raise OSError("made up")
        self.posted.append((method, path, body))
        self.comments.append(body["body"])

    def graphql(self, query, variables):
        self.asked.append((query, variables))
        if "viewer" in query:
            return {"data": {"viewer": {"login": self.login}}} if self.login else {"errors": ["no"]}
        if "disablePullRequestAutoMerge" in query:
            if self.disable_answer is not None:
                return self.disable_answer
            if not self.stays_armed:
                self.pr["auto_merge"] = None
            return {"data": {"disablePullRequestAutoMerge": {"pullRequest": {"number": 7}}}}
        if self.enable_raises:
            self.pr["auto_merge"] = dict(OURS)
            raise OSError("made up")
        if self.enable_answer is not None:
            return self.enable_answer
        self.pr["auto_merge"] = dict(OURS)
        return {"data": {"enablePullRequestAutoMerge": {"pullRequest": {"number": 7}}}}

    def did(self, word):
        return [q for q, _ in self.asked if word in q]


PASSED = {"head_sha": SHA, "state": "success", "tier": {"review": risk.CODE, "areas": []}}


def run(setting="everything", decided=None, required=True, gh=None, merge=None):
    gh = gh or GitHub()
    text = "spec: factory/0.1\nintake: []\n" + (f"merge_by_itself: {setting}\n" if setting else "") + (f"merge: {merge}\n" if merge else "")
    decided = decided if decided is not None else {**PASSED, "head_sha": gh.pr["head"]["sha"]}
    with mock.patch.object(review_gate, "load_config", lambda g, b: config.parse(text)), \
            mock.patch.object(merger.lesson_check, "gate_required", lambda g, b: required), \
            mock.patch.object(review_gate, "evaluate_one", lambda g, pr, cfg: decided):
        m = merger.Merger(gh, gh)
        said = m.one(7)
    return said, gh, m


def armed_for(sha=SHA, head=SHA, **pr):
    """A pull request this tool set to merge by itself for `sha`, its head now `head`."""
    return GitHub({"head": {"sha": head, "repo": {"id": 1}}, "auto_merge": dict(OURS), **pr}, comments=[f"<!-- factory-merger asked sha={sha} -->\nx"])


class Arming(unittest.TestCase):
    def test_nothing_by_default_and_with_nothing(self):
        for setting in (None, "nothing"):
            said, gh, _ = run(setting)
            self.assertIn("nothing", said)
            self.assertEqual((gh.did("enable"), gh.posted), ([], []))

    def test_asks_once_as_the_builder_for_the_judged_head(self):
        said, gh, _ = run(merge="squash")
        self.assertIn("set to merge by itself", said)
        (variables,) = [v for q, v in gh.asked if "enable" in q]
        self.assertEqual(variables, {"id": "PR_7", "method": "SQUASH", "head": SHA})
        self.assertTrue(gh.posted[0][2]["body"].startswith(f"<!-- factory-merger asked sha={SHA} by={BUILDER} -->"))     # who asked, kept
        said, gh, _ = run(gh=gh)                                          # now set, for this head: kept
        self.assertIn("kept", said)
        self.assertEqual(len(gh.did("enable")), 1)

    def test_never_where_the_rule_would_not(self):
        cases = [({"required": False}, "not a required check"), ({"decided": {**PASSED, "state": "failure"}}, "has not passed"),
                 ({"decided": {**PASSED, "head_sha": NEW}}, "has not passed")]
        for kw, word in cases:
            said, gh, _ = run(**kw)
            self.assertIn(word, said)
            self.assertEqual(gh.did("enable"), [])
        for pr in ({"draft": True}, {"head": {"sha": SHA, "repo": {"id": 2}}}, {"base": {"ref": "other", "repo": {"id": 1, "default_branch": "main"}}},
                   {"state": "closed"}, {"user": {"login": "dependabot[bot]"}}):
            said, gh, _ = run(gh=GitHub(pr))
            self.assertEqual(gh.did("enable"), [], pr)

    def test_ordinary_never_sets_a_high_risk_change_and_says_it_waits(self):
        decided = {**PASSED, "tier": {"review": risk.HIGH, "areas": ["release tooling"]}}
        said, gh, _ = run("ordinary", decided)
        self.assertIn("high-risk", said)
        self.assertEqual(gh.did("enable"), [])
        self.assertIn("release tooling", gh.posted[0][2]["body"])
        run("ordinary", decided, gh=gh)
        self.assertEqual(len(gh.posted), 1)                               # said once for this version
        said, gh, _ = run("everything", decided)
        self.assertEqual(len(gh.did("enable")), 1)

    def test_a_refusal_is_one_comment_never_a_mention_and_not_asked_again(self):
        gh = GitHub()
        gh.enable_answer = {"errors": [{"message": "Auto merge is not allowed for this repository @someone"}]}
        said, gh, _ = run(gh=gh)
        self.assertIn("a person merges it", said)
        body = gh.posted[0][2]["body"]
        self.assertTrue(body.startswith(f"<!-- factory-merger refused sha={SHA} -->"))
        self.assertNotIn("@someone", body)
        run(gh=gh)
        self.assertEqual(len(gh.did("enable")), 1)

    def test_the_builders_account_not_known_sets_nothing(self):
        said, gh, _ = run(gh=GitHub(login=None))
        self.assertIn("cannot be told", said)
        self.assertEqual(gh.did("enable"), [])

    def test_only_the_workflow_accounts_marks_count(self):
        gh = armed_for(sha=NEW)
        gh.pages = lambda path, limit: [{"user": {"login": "mallory", "type": "User"}, "body": f"<!-- factory-merger asked sha={SHA} -->"}]
        said, gh, _ = run(gh=gh)                                          # a mark from somebody else: no help
        self.assertIn("taken off", said)


class NeverLeftSetWhenItWouldNotBeSetNow(unittest.TestCase):
    """The rule: a pull request this tool set never stays set unless the setting and the gate would set it now."""
    def off(self, said, gh):
        self.assertIn("taken off auto-merge", said)
        self.assertIsNone(gh.pr["auto_merge"])
        self.assertTrue(gh.posted[-1][2]["body"].startswith(f"<!-- factory-merger unset sha={gh.pr['head']['sha']} -->"))

    def test_a_new_version_either_setting(self):
        for setting in ("everything", "ordinary"):
            gh = armed_for(head=NEW)
            said, gh, _ = run(setting, {**PASSED, "head_sha": NEW, "state": "pending"}, gh=gh)
            self.off(said, gh)

    def test_a_new_version_that_passed_is_set_again_by_the_next_run(self):
        gh = armed_for(head=NEW)
        said, gh, _ = run("everything", {**PASSED, "head_sha": NEW}, gh=gh)    # set for SHA, head NEW: off first
        self.off(said, gh)
        said, gh, _ = run("everything", {**PASSED, "head_sha": NEW}, gh=gh)    # then set for NEW
        self.assertIn("set to merge by itself", said)

    def test_the_setting_lowered_to_nothing(self):
        said, gh, _ = run("nothing", gh=armed_for())
        self.off(said, gh)

    def test_ordinary_and_now_high_risk(self):
        said, gh, _ = run("ordinary", {**PASSED, "tier": {"review": risk.HIGH, "areas": ["x"]}}, gh=armed_for())
        self.off(said, gh)

    def test_a_finding_recorded(self):
        said, gh, _ = run(decided={**PASSED, "state": "failure"}, gh=armed_for())
        self.off(said, gh)

    def test_the_gate_no_longer_required(self):
        said, gh, _ = run(required=False, gh=armed_for())
        self.off(said, gh)

    def test_set_by_the_builder_with_no_mark_of_this_tools(self):
        gh = GitHub({"auto_merge": dict(OURS)})                           # (its mark was never written)
        said, gh, _ = run(gh=gh)
        self.off(said, gh)

    def test_a_persons_own_auto_merge_is_theirs(self):
        # this tool asked once, then took it off; a person then switched it on themselves: theirs
        gh = GitHub({"auto_merge": {"enabled_by": {"login": "writer"}}, "head": {"sha": NEW, "repo": {"id": 1}}},
                    comments=[f"<!-- factory-merger asked sha={SHA} by={BUILDER} -->\nx", f"<!-- factory-merger unset sha={SHA} -->\nx"])
        said, gh, _ = run("nothing", gh=gh)
        self.assertIn("not by this tool", said)
        self.assertEqual(gh.did("disable"), [])

    def test_ours_by_the_account_it_asked_with_even_when_the_builders_account_has_changed(self):
        gh = GitHub({"auto_merge": {"enabled_by": {"login": "old-builder"}}, "head": {"sha": NEW, "repo": {"id": 1}}},
                    comments=[f"<!-- factory-merger asked sha={SHA} by=old-builder -->\nx", f"<!-- factory-merger unset sha={SHA} -->\nx"])
        said, gh, _ = run("nothing", gh=gh)
        self.off(said, gh)

    def test_ours_by_an_outstanding_ask_whatever_github_says_of_who_enabled_it(self):
        for enabled in ({}, {"enabled_by": None}, {"enabled_by": {"login": "somebody-else"}}):
            gh = GitHub({"auto_merge": enabled, "head": {"sha": NEW, "repo": {"id": 1}}}, comments=[f"<!-- factory-merger asked sha={SHA} -->\nx"])
            said, gh, _ = run("everything", gh=gh)
            self.off(said, gh)

    def test_account_not_known_and_this_tool_asked_here_counts_as_ours(self):
        gh = armed_for()
        gh.login = None
        said, gh, _ = run("nothing", gh=gh)
        self.off(said, gh)


class EveryFailureFailsTowardsNotSet(unittest.TestCase):
    def test_a_disarm_github_does_not_confirm_fails_the_run_and_leaves_no_mark(self):
        for how in ("errors", "stays"):
            gh = armed_for(head=NEW)
            if how == "errors":
                gh.disable_answer = {"errors": [{"message": "no"}]}
            else:
                gh.stays_armed = True
            said, gh, m = run(gh=gh, decided={**PASSED, "head_sha": NEW, "state": "pending"})
            self.assertIn("COULD NOT", said, how)
            self.assertTrue(m.failed)
            self.assertEqual(gh.posted, [], how)

    def test_an_enable_whose_outcome_is_unknown_is_taken_off(self):
        gh = GitHub()
        gh.enable_raises = True
        said, gh, _ = run(gh=gh)
        self.assertIn("taken off", said)
        self.assertIsNone(gh.pr["auto_merge"])

    def test_set_but_its_mark_cannot_be_written_is_taken_off(self):
        gh = GitHub()
        gh.post_fails = True
        said, gh, m = run(gh=gh)
        self.assertIsNone(gh.pr["auto_merge"])
        self.assertTrue(m.failed or "taken off" in said)

    def test_a_disarm_never_waits_for_the_gate(self):
        gh = armed_for(head=NEW)
        def broken(g, pr, cfg):
            raise RuntimeError("the gate could not be read")
        with mock.patch.object(review_gate, "load_config", lambda g, b: config.parse("spec: factory/0.1\nintake: []\nmerge_by_itself: everything\n")), \
                mock.patch.object(merger.lesson_check, "gate_required", lambda g, b: True), mock.patch.object(review_gate, "evaluate_one", broken):
            said = merger.Merger(gh, gh).one(7)
        self.assertIn("taken off", said)                                  # off at once: another version than it was set for

    def test_a_gate_that_cannot_be_read_takes_off_one_set_for_this_version(self):
        gh = armed_for()
        def broken(g, pr, cfg):
            raise RuntimeError("the gate could not be read")
        with mock.patch.object(review_gate, "load_config", lambda g, b: config.parse("spec: factory/0.1\nintake: []\nmerge_by_itself: everything\n")), \
                mock.patch.object(merger.lesson_check, "gate_required", lambda g, b: True), mock.patch.object(review_gate, "evaluate_one", broken):
            said = merger.Merger(gh, gh).one(7)
        self.assertIn("taken off", said)
        self.assertIn("could not be read", gh.posted[-1][2]["body"])

    def test_one_pull_request_failing_never_stops_the_sweep(self):
        class Two(GitHub):
            def get(self, path):
                if path == "pulls/8":
                    raise OSError("made up")
                return super().get(path)

            def pages(self, path, limit):
                return [{"number": 8}, {"number": 7}] if path.startswith("pulls?") else super().pages(path, limit)
        gh = Two({"head": {"sha": NEW, "repo": {"id": 1}}, "auto_merge": dict(OURS)}, comments=[f"<!-- factory-merger asked sha={SHA} -->\nx"])
        out = []
        with mock.patch.object(review_gate, "load_config", lambda g, b: config.parse("spec: factory/0.1\nintake: []\nmerge_by_itself: everything\n")), \
                mock.patch.object(merger.lesson_check, "gate_required", lambda g, b: True), \
                mock.patch.object(review_gate, "evaluate_one", lambda g, pr, cfg: {**PASSED, "head_sha": NEW, "state": "pending"}), \
                mock.patch("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a)))):
            code = merger.main(["--sweep"], env={"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t"}, gh=gh, asker=gh)
        self.assertEqual(code, 1)
        self.assertIn("#8: could not be looked at", out[0])
        self.assertIn("#7: taken off", out[1])                            # the next one looked at all the same

    def test_the_run_fails_when_a_disarm_did(self):
        gh = armed_for(head=NEW)
        gh.disable_answer = {"errors": [{"message": "no"}]}
        out = []
        with mock.patch.object(review_gate, "load_config", lambda g, b: config.parse("spec: factory/0.1\nintake: []\nmerge_by_itself: everything\n")), \
                mock.patch.object(merger.lesson_check, "gate_required", lambda g, b: True), \
                mock.patch.object(review_gate, "evaluate_one", lambda g, pr, cfg: {**PASSED, "head_sha": NEW, "state": "pending"}), \
                mock.patch("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a)))):
            code = merger.main(["--pr", "7"], env={"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t"}, gh=gh, asker=gh)
        self.assertEqual(code, 1)

    def test_no_builder_token_asks_nothing(self):
        out = []
        with mock.patch("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a)))):
            code = merger.main(["--pr", "7"], env={"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t"}, gh=GitHub())
        self.assertEqual(code, 0)
        self.assertIn("never the workflow's own token", out[0])


if __name__ == "__main__":
    unittest.main()
