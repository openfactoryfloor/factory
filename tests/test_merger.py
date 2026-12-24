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


class GitHub:
    def __init__(self, pr=None, comments=()):
        self.pr = {"number": 7, "state": "open", "draft": False, "node_id": "PR_7", "auto_merge": None, "user": {"login": "writer"},
                   "base": {"ref": "main", "repo": {"id": 1, "default_branch": "main"}}, "head": {"sha": SHA, "repo": {"id": 1}}, **(pr or {})}
        self.comments, self.posted, self.asked = list(comments), [], []

    def get(self, path):
        if path.startswith("collaborators/"):
            return {"permission": "write" if path.startswith("collaborators/writer/") else "read"}
        assert path == "pulls/7", path
        return self.pr

    def pages(self, path, limit):
        return [{"user": {"login": "github-actions[bot]", "type": "Bot"}, "body": b} for b in self.comments]

    def _request(self, method, path, body):
        self.posted.append((method, path, body))
        self.comments.append(body["body"])

    def graphql(self, query, variables):
        self.asked.append((query, variables))
        return {"data": {"enablePullRequestAutoMerge": {"pullRequest": {"number": 7}}, "disablePullRequestAutoMerge": {"pullRequest": {"number": 7}}}}


def run(setting="everything", decided=None, required=True, gh=None, asker=None, merge=None):
    gh = gh or GitHub()
    asker = asker or gh
    text = "spec: factory/0.1\nintake: []\n" + (f"merge_by_itself: {setting}\n" if setting else "") + (f"merge: {merge}\n" if merge else "")
    decided = decided if decided is not None else {"head_sha": gh.pr["head"]["sha"], "state": "success", "tier": {"review": risk.CODE, "areas": []}}
    with mock.patch.object(review_gate, "load_config", lambda g, b: config.parse(text)), \
            mock.patch.object(merger.lesson_check, "gate_required", lambda g, b: required), \
            mock.patch.object(review_gate, "evaluate_one", lambda g, pr, cfg: decided):
        said = merger.Merger(gh, asker).one(7)
    return said, gh, asker


class OnePullRequest(unittest.TestCase):
    def test_nothing_by_default_and_with_nothing(self):
        for setting in (None, "nothing"):
            said, gh, _ = run(setting)
            self.assertIn("nothing is asked", said)
            self.assertEqual((gh.asked, gh.posted), ([], []))

    def test_asks_once_with_the_builder_account_for_the_judged_head(self):
        gh, builder = GitHub(), GitHub()
        said, gh, builder = run(gh=gh, asker=builder, merge="squash")
        self.assertIn("set to merge by itself", said)
        (query, variables), = builder.asked
        self.assertIn("enablePullRequestAutoMerge", query)
        self.assertEqual(variables, {"id": "PR_7", "method": "SQUASH", "head": SHA})
        self.assertEqual(gh.asked, [])                                   # never the workflow's own token
        (_, path, body), = gh.posted
        self.assertTrue(body["body"].startswith(f"<!-- factory-merger asked sha={SHA} -->"))
        said, _, again = run(gh=gh, asker=GitHub())                      # asked once for this version
        self.assertIn("asked once", said)
        self.assertEqual(again.asked, [])

    def test_never_where_the_gate_is_not_required(self):
        said, gh, _ = run(required=False)
        self.assertIn("not a required check", said)
        self.assertEqual(gh.asked, [])

    def test_never_before_its_review_has_passed_on_this_version(self):
        for decided in ({"head_sha": SHA, "state": "failure", "tier": {"review": risk.CODE}},
                        {"head_sha": NEW, "state": "success", "tier": {"review": risk.CODE}}):
            said, gh, _ = run(decided=decided)
            self.assertIn("has not passed", said)
            self.assertEqual(gh.asked, [])

    def test_never_a_draft_a_fork_another_branch_or_one_set_already(self):
        for pr in ({"draft": True}, {"head": {"sha": SHA, "repo": {"id": 2}}}, {"base": {"ref": "other", "repo": {"id": 1, "default_branch": "main"}}},
                   {"state": "closed"}, {"auto_merge": {"enabled_by": {"login": "someone"}}}, {"user": {"login": "dependabot[bot]"}}):
            said, gh, _ = run(gh=GitHub(pr))
            self.assertEqual(gh.asked, [], pr)

    def test_ordinary_never_asks_for_a_high_risk_change_and_says_it_waits(self):
        decided = {"head_sha": SHA, "state": "success", "tier": {"review": risk.HIGH, "areas": ["release tooling"]}}
        said, gh, _ = run("ordinary", decided)
        self.assertIn("waits for a person", said)
        self.assertEqual(gh.asked, [])
        self.assertIn("release tooling", gh.posted[0][2]["body"])
        said, gh, _ = run("ordinary", decided, gh=gh)                    # said once for this version
        self.assertEqual(len(gh.posted), 1)
        said, gh, _ = run("everything", decided)                         # everything: asked
        self.assertEqual(len(gh.asked), 1)

    def test_ordinary_takes_a_new_version_off_auto_merge(self):
        gh = GitHub({"head": {"sha": NEW, "repo": {"id": 1}}, "auto_merge": {"enabled_by": {"login": "builder"}}},
                    comments=[f"<!-- factory-merger asked sha={SHA} -->\nx"])
        said, gh, _ = run("ordinary", {"head_sha": NEW, "state": "pending", "tier": {"review": risk.HIGH}}, gh=gh)
        self.assertIn("taken off auto-merge", said)
        (query, _), = gh.asked
        self.assertIn("disablePullRequestAutoMerge", query)
        self.assertTrue(gh.posted[0][2]["body"].startswith(f"<!-- factory-merger unset sha={NEW} -->"))

    def test_everything_leaves_a_new_version_to_the_gate(self):
        gh = GitHub({"head": {"sha": NEW, "repo": {"id": 1}}, "auto_merge": {"enabled_by": {"login": "builder"}}},
                    comments=[f"<!-- factory-merger asked sha={SHA} -->\nx"])
        said, gh, _ = run("everything", gh=gh)
        self.assertIn("already", said)
        self.assertEqual(gh.asked, [])

    def test_a_refusal_is_one_comment_and_a_person_merges(self):
        class Refusing(GitHub):
            def graphql(self, query, variables):
                self.asked.append((query, variables))
                return {"errors": [{"message": "Auto merge is not allowed for this repository @someone"}]}
        gh, builder = GitHub(), Refusing()
        said, gh, builder = run(gh=gh, asker=builder)
        self.assertIn("a person merges it", said)
        body = gh.posted[0][2]["body"]
        self.assertTrue(body.startswith(f"<!-- factory-merger refused sha={SHA} -->"))
        self.assertIn("Auto merge is not allowed", body)
        self.assertNotIn("@someone", body)                               # never a mention
        said, gh, builder = run(gh=gh, asker=builder)
        self.assertEqual(len(builder.asked), 1)                          # asked once for this version

    def test_only_the_workflow_accounts_marks_count(self):
        gh = GitHub(comments=[])
        gh.pages = lambda path, limit: [{"user": {"login": "mallory", "type": "User"}, "body": f"<!-- factory-merger asked sha={SHA} -->"}]
        said, gh, _ = run(gh=gh)
        self.assertEqual(len(gh.asked), 1)

    def test_no_builder_token_asks_nothing(self):
        out = []
        with mock.patch("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a)))):
            code = merger.main(["--pr", "7"], env={"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t"}, gh=GitHub())
        self.assertEqual(code, 0)
        self.assertIn("never the workflow's own token", out[0])


if __name__ == "__main__":
    unittest.main()
