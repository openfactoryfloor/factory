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
'''
PASS_STEP = '''      - name: Get the builder's token from its token address (after what is set has been looked after)
        id: pass
        working-directory: factory
        env:
          ADDRESS: ${{ inputs.token_address }}
        run: |
          python3 -m factory.builder_pass --for merger --address "$ADDRESS"
'''
DIFFERENCES = [
    ("name: merger\n", "name: merger-with-pass\n"),
    ("""# SAFETY. It asks with the builder's account (`builder_token`), never with the workflow's own token: a merge made with
# the workflow's token starts no workflow, so the release after a merge would not run. Taking things off is done first,
# with the workflow's own token alone. Nothing here checks out or runs a pull request. It never approves or bypasses
# anything; it merges only through GitHub, which requires every check. Pin `uses:` and `factory_ref` to the same full commit id.
""", """# WITH A PASS: this is merger.yml with exactly these differences (tests/test_merger.py holds them). In place of a stored
# `builder_token`, the job sends its GitHub identity token to `token_address` and nowhere else, and is handed a
# short-lived token for the builder's account, masked at once (factory/builder_pass.py). It runs only this workflow's
# own commit of Open Factory Floor, found from the identity token before anything else: there is no factory_ref. What
# is set is looked after first, with the workflow's own token, so a token address that cannot be reached stops only the
# setting of new ones (and fails the run); one that refuses the pass ends the run there, green, in one line (v0.120.6).
# The caller grants `id-token: write`. Nothing here checks out or runs a pull request. It never approves or bypasses
# anything; it merges only through GitHub, which requires every check.
"""),
    ("""      factory_ref:
        description: The version of Open Factory Floor to run. Use the same commit id as in `uses:`.
        type: string
        required: true
""", ""),
    ("""        type: boolean
        default: false
    secrets:
      reviewer_key:
        description: >-
          The automatic reviewer's key (FACTORY_REVIEWER_KEY, docs/AUTOMATIC_REVIEWER.md), so that its records are checked
          as the gate checks them. Only the step that judges, which holds no builder's token, receives it. Without it,
          the automatic reviewer's records do not count here, and people's records count as before.
        required: false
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
      update_address:
        description: >-
          Optional (v0.123.0): an https address that someone hosting your factory gives you, written in your workflow
          file. In each scheduled sweep (daily in the starter), once the merger's own work is done, the job's GitHub identity token is sent to it
          and it is asked whether an update of your factory's own files is waiting; if one is, the address opens it as a
          pull request, which your own review and tests then judge (docs/MERGING.md, "Asking for updates"). It never fails
          the run. Empty: nothing is asked.
        type: string
        default: ""
    secrets:
      reviewer_key:
        description: >-
          The automatic reviewer's key (FACTORY_REVIEWER_KEY, docs/AUTOMATIC_REVIEWER.md), so that its records are checked
          as the gate checks them. Only the step that judges, which holds no builder's token, receives it. Without it,
          the automatic reviewer's records do not count here, and people's records count as before.
        required: false
"""),
    ("""      statuses: read
    steps:
""" + FACTORY_AT_REF, """      statuses: read
      id-token: write            # this job's identity token, for the token address alone (and its own commit)
    steps:
""" + OWN_COMMIT),
    ("""      - name: Ask GitHub to merge by itself, where the factory file says so (the builder's account)
        working-directory: factory
        env:
          GITHUB_TOKEN: ${{ github.token }}
          FACTORY_BUILDER_TOKEN: ${{ secrets.builder_token }}
""", PASS_STEP + """      - name: Ask GitHub to merge by itself, where the factory file says so (the builder's account)
        if: steps.pass.outputs.given != 'no'      # (v0.120.6: the pass refused: nothing new is set, and the run is green)
        working-directory: factory
        env:
          GITHUB_TOKEN: ${{ github.token }}
          FACTORY_BUILDER_TOKEN: ${{ steps.pass.outputs.token }}
"""),
]
UPDATE_STEP = '''      - name: Ask whether an update of the factory's own files is waiting (the scheduled sweep; never fails the run)
        # v0.123.0, last, after the merger's own work: only in the scheduled sweep, only where `update_address` is written,
        # and never failing the run. It sends this job's identity token to that address and nowhere else, and is handed
        # nothing: an update, if one is waiting, is opened by the address as a pull request like any other.
        if: ${{ !cancelled() && inputs.sweep && inputs.update_address != '' }}
        continue-on-error: true
        timeout-minutes: 2
        working-directory: factory
        env:
          ADDRESS: ${{ inputs.update_address }}
          GITHUB_TOKEN: ${{ github.token }}     # to read factory.yml first: only `merge_by_itself: everything` asks
        run: |
          python3 -m factory.update_ask --address "$ADDRESS" || true
'''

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
      update_address: ""                   # optional (v0.123.0): an address that opens updates of your factory's files for you; empty asks nothing
"""),
    ("""      builder_token: ${{ secrets.FACTORY_BUILDER_TOKEN }}
""", ""),
]


def made(text: str, differences) -> str:
    for old, new in differences:
        assert text.count(old) == 1, old[:80]
        text = text.replace(old, new)
    return text


class TheFiles(unittest.TestCase):
    def test_with_pass_is_merger_with_exactly_these_differences(self):
        self.assertEqual(WITH_PASS.read_text(), made(PLAIN.read_text(), DIFFERENCES) + UPDATE_STEP)     # (v0.123.0: and the ask, last)
        self.assertEqual(STARTER_WITH_PASS.read_text(), made(STARTER.read_text(), STARTER_DIFFERENCES))

    def test_the_plain_one_asks_for_no_identity_and_holds_only_the_builder_token(self):
        flow = yaml.safe_load(PLAIN.read_text())
        self.assertNotIn("id-token", flow["jobs"]["merge"]["permissions"])
        self.assertNotIn("contents: write", PLAIN.read_text())
        look, ask, decide = flow["jobs"]["merge"]["steps"][-3:]
        self.assertEqual(decide["id"], "next")                            # v0.128.0, last: which item, with the workflow's own token alone
        self.assertEqual(set(decide["env"]), {"GITHUB_TOKEN", "BRANCH"})
        self.assertEqual(ask["env"]["FACTORY_BUILDER_TOKEN"], "${{ secrets.builder_token }}")
        self.assertEqual(ask["env"]["GITHUB_TOKEN"], "${{ github.token }}")
        self.assertNotIn("FACTORY_BUILDER_TOKEN", look["env"])            # looking after what is set: the workflow's token alone
        self.assertIn("--no-arming", look["run"])

    def test_the_pass_one_runs_its_own_commit_only(self):
        flow = yaml.safe_load(WITH_PASS.read_text())
        steps = flow["jobs"]["merge"]["steps"]
        self.assertEqual(steps[0]["id"], "own")
        self.assertEqual(steps[1]["with"]["ref"], "${{ steps.own.outputs.sha }}")
        self.assertNotIn("inputs.factory_ref", WITH_PASS.read_text())                 # (named only in its note: none here)
        self.assertEqual(flow["jobs"]["merge"]["permissions"]["id-token"], "write")
        names = [s.get("name", "") for s in steps]
        self.assertLess(names.index("Look after what is set to merge by itself (the workflow's own token)"),
                        next(i for i, n in enumerate(names) if n.startswith("Get the builder's token")))     # before any pass is asked for
        self.assertNotIn("FACTORY_BUILDER_TOKEN", steps[names.index("Look after what is set to merge by itself (the workflow's own token)")]["env"])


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
ARMED = {"enabled_by": {"login": BUILDER}}
ASKED = f"<!-- factory-merger asked sha={SHA} -->\nx"
UNSET = f"<!-- factory-merger unset sha={SHA} -->\nx"


class GitHub:
    """GitHub, made up: one pull request, its comments, and the GraphQL calls (as whoever holds this client)."""
    repo = "example/shop"
    def __init__(self, pr=None, comments=(), shared=None, may_disable=True):
        self.state = shared if shared is not None else {
            "pr": {"number": 7, "state": "open", "draft": False, "node_id": "PR_7", "auto_merge": None, "user": {"login": "writer"},
                   "base": {"ref": "main", "repo": {"id": 1, "default_branch": "main"}}, "head": {"sha": SHA, "repo": {"id": 1}}, **(pr or {})},
            "comments": list(comments), "posted": []}
        self.asked, self.may_disable = [], may_disable
        self.disable_answer = self.enable_answer = None
        self.enable_raises = self.post_fails = self.stays_armed = False

    @property
    def pr(self):
        return self.state["pr"]

    @property
    def posted(self):
        return self.state["posted"]

    def builder(self, **kw):
        """The builder's account on the same made-up GitHub."""
        other = GitHub(shared=self.state, **kw)
        return other

    def get(self, path):
        if path.startswith("collaborators/"):
            return {"permission": "write" if path.startswith("collaborators/writer/") else "read"}
        assert path == "pulls/7", path
        return dict(self.pr)

    def pages(self, path, limit):
        return [{"user": {"login": "github-actions[bot]", "type": "Bot"}, "body": b} for b in self.state["comments"]]

    def _request(self, method, path, body):
        if self.post_fails:
            raise OSError("made up")
        self.state["posted"].append((method, path, body))
        self.state["comments"].append(body["body"])

    def graphql(self, query, variables):
        self.asked.append((query, variables))
        if "disablePullRequestAutoMerge" in query:
            if not self.may_disable:
                return {"errors": [{"message": "Resource not accessible by integration"}]}
            if self.disable_answer is not None:
                return self.disable_answer
            if not self.stays_armed:
                self.pr["auto_merge"] = None
            return {"data": {"disablePullRequestAutoMerge": {"pullRequest": {"number": 7}}}}
        if self.enable_raises:
            self.pr["auto_merge"] = dict(ARMED)
            raise OSError("made up")
        if self.enable_answer is not None:
            return self.enable_answer
        if self.pr.get("mergeable_state") == "clean":          # (v0.120.4: as GitHub: nothing outstanding, no auto-merge)
            return {"errors": [{"type": "UNPROCESSABLE", "message": "Pull request Pull request is in clean status"}]}
        self.pr["auto_merge"] = dict(ARMED)
        return {"data": {"enablePullRequestAutoMerge": {"pullRequest": {"number": 7}}}}

    def did(self, word):
        return [q for q, _ in self.asked if word in q]


PASSED = {"head_sha": SHA, "state": "success", "tier": {"review": risk.CODE, "areas": []}}


def run(setting="everything", decided=None, held=True, gh=None, asker="builder", merge=None, raises=None, extra=""):
    gh = gh or GitHub()
    asker = gh.builder() if asker == "builder" else asker
    text = "spec: factory/0.1\nintake: []\n" + (f"merge_by_itself: {setting}\n" if setting else "") + (f"merge: {merge}\n" if merge else "") + extra
    decided = decided if decided is not None else {**PASSED, "head_sha": gh.pr["head"]["sha"]}

    def evaluate(g, pr, cfg):
        if raises:
            raise raises
        return decided
    with mock.patch.object(review_gate, "load_config", lambda g, b: config.parse(text)), \
            mock.patch.object(merger, "held_for_review", lambda g, b, a=None: (held, "" if held else "not held for review")), \
            mock.patch.object(review_gate, "evaluate_one", evaluate):
        m = merger.Merger(gh, asker)
        said = m.one(7)
    return said, gh, m, asker


def armed_for(sha=SHA, head=SHA, **pr):
    """A pull request this tool set to merge by itself for `sha`, its head now `head`."""
    return GitHub({"head": {"sha": head, "repo": {"id": 1}}, "auto_merge": dict(ARMED), **pr}, comments=[f"<!-- factory-merger asked sha={sha} -->\nx"])


class Arming(unittest.TestCase):
    def test_nothing_by_default_and_with_nothing(self):
        for setting in (None, "nothing"):
            said, gh, _, builder = run(setting)
            self.assertIn("nothing", said)
            self.assertEqual((builder.did("enable"), gh.posted), ([], []))

    def test_asks_once_as_the_builder_for_the_judged_head_never_with_the_workflow_token(self):
        said, gh, _, builder = run(merge="squash")
        self.assertIn("set to merge by itself", said)
        (variables,) = [v for q, v in builder.asked if "enable" in q]
        self.assertEqual(variables, {"id": "PR_7", "method": "SQUASH", "head": SHA})
        self.assertEqual(gh.did("enable"), [])
        bodies = [b["body"] for _, _, b in gh.posted]
        self.assertTrue(bodies[0].startswith(f"<!-- factory-merger asking sha={SHA} -->"))    # its intent, before GitHub is asked
        self.assertTrue(bodies[1].startswith(f"<!-- factory-merger asked sha={SHA} -->"))
        said, gh, _, builder = run(gh=gh)                                 # now set, for this head: kept
        self.assertIn("kept", said)
        self.assertEqual(builder.did("enable"), [])

    def test_never_where_the_rule_would_not(self):
        cases = [({"held": False}, "not held"), ({"decided": {**PASSED, "state": "failure"}}, "has not passed"),
                 ({"decided": {**PASSED, "head_sha": NEW}}, "has not passed")]
        for kw, word in cases:
            said, gh, _, builder = run(**kw)
            self.assertIn(word, said)
            self.assertEqual(builder.did("enable"), [])
        for pr in ({"draft": True}, {"head": {"sha": SHA, "repo": {"id": 2}}}, {"base": {"ref": "other", "repo": {"id": 1, "default_branch": "main"}}},
                   {"state": "closed"}, {"user": {"login": "dependabot[bot]"}}):
            said, gh, _, builder = run(gh=GitHub(pr))
            self.assertEqual(builder.did("enable"), [], pr)

    def test_never_a_change_in_the_bin(self):
        """A change the builder put in the bin, because something could not be known, or one a person put there: a
        person's, at every setting, before anything is asked."""
        for setting in ("everything", "ordinary"):
            said, gh, _, builder = run(setting, gh=GitHub({"labels": [{"name": "Factory-Bin"}]}), extra="bin:\n  label: factory-bin\n")
            self.assertIn("bin's label", said)
            self.assertEqual(builder.did("enable"), [])
        said, gh, _, builder = run(gh=GitHub({"labels": [{"name": "factory-bin"}]}))       # no bin in the factory file: as before
        self.assertNotIn("bin's label", said)

    def test_a_bin_label_put_on_between_the_reads_is_seen_on_the_last(self):
        class Later(GitHub):
            reads = 0

            def get(self, path):
                got = super().get(path)
                if path == "pulls/7":
                    Later.reads += 1
                    if Later.reads > 1:
                        got["labels"] = [{"name": "factory-bin"}]
                return got
        said, gh, _, builder = run(gh=Later(), extra="bin:\n  label: factory-bin\n")
        self.assertGreater(Later.reads, 1)
        self.assertIn("bin's label", said)
        self.assertEqual(builder.did("enable"), [])

    def test_hoppers_that_cannot_be_read_hold_it_and_none_at_all_do_not(self):
        said, gh, _, builder = run(extra="hoppers: 3\n")                  # there, and not usable: not known, so held
        self.assertIn("cannot be read", said)
        self.assertEqual(builder.did("enable"), [])
        said, gh, _, builder = run()                                       # no hoppers or bin section: no bin, merged as before
        self.assertNotIn("bin", said)
        self.assertNotEqual(builder.did("enable"), [])

    def test_ordinary_never_sets_a_high_risk_change_and_says_it_waits(self):
        decided = {**PASSED, "tier": {"review": risk.HIGH, "areas": ["release tooling"]}}
        said, gh, _, builder = run("ordinary", decided)
        self.assertIn("high-risk", said)
        self.assertEqual(builder.did("enable"), [])
        self.assertIn("release tooling", gh.posted[0][2]["body"])
        run("ordinary", decided, gh=gh)
        self.assertEqual(len(gh.posted), 1)
        said, gh, _, builder = run("everything", decided)
        self.assertEqual(len(builder.did("enable")), 1)

    def test_a_refusal_is_one_comment_never_a_mention_and_not_asked_again(self):
        gh = GitHub()
        builder = gh.builder()
        builder.enable_answer = {"errors": [{"message": "Auto merge is not allowed for this repository @someone"}]}
        said, gh, _, builder = run(gh=gh, asker=builder)
        self.assertIn("a person merges it", said)
        body = gh.posted[1][2]["body"]
        self.assertTrue(body.startswith(f"<!-- factory-merger refused sha={SHA} -->"))
        self.assertNotIn("@someone", body)
        run(gh=gh, asker=builder)
        self.assertEqual(len(builder.did("enable")), 1)

    def test_two_runs_at_once_never_say_would_not_of_one_on_auto_merge(self):
        gh = GitHub()
        builder = gh.builder()

        def already(query, variables):
            builder.asked.append((query, variables))
            gh.pr["auto_merge"] = dict(ARMED)                             # the other run's
            return {"errors": [{"message": "Pull request is already enabled for auto merge"}]}
        builder.graphql = already
        said, gh, _, _ = run(gh=gh, asker=builder)
        self.assertIn("set at the same time", said)
        self.assertNotIn("refused", " ".join(b["body"] for _, _, b in gh.posted))

    def test_no_builder_token_sets_nothing_and_says_so(self):
        said, gh, m, _ = run(asker=None)
        self.assertIn("sets nothing", said)
        self.assertFalse(m.failed)

    def test_at_most_the_limit_are_newly_set_in_one_run(self):
        gh = GitHub()
        m = merger.Merger(gh, gh.builder(), limit=0)
        text = "spec: factory/0.1\nintake: []\nmerge_by_itself: everything\n"
        with mock.patch.object(review_gate, "load_config", lambda g, b: config.parse(text)), \
                mock.patch.object(merger, "held_for_review", lambda g, b, a=None: (True, "")), \
                mock.patch.object(review_gate, "evaluate_one", lambda g, pr, cfg: PASSED):
            self.assertIn("left for the next run", m.one(7))


class WhatIsItsOwn(unittest.TestCase):
    """Its own marks alone tell what is its own: never the account that enabled an auto-merge."""
    def test_the_builders_lessons_auto_merge_is_left_alone_at_every_setting(self):
        for setting in (None, "nothing", "ordinary", "everything"):
            gh = GitHub({"auto_merge": dict(ARMED), "head": {"sha": NEW, "repo": {"id": 1}}})     # the builder's own, no mark of ours
            said, gh, _, builder = run(setting, {**PASSED, "head_sha": NEW, "tier": {"review": risk.HIGH, "areas": ["lessons"]}}, gh=gh)
            self.assertIn("not by this tool", said, setting)
            self.assertEqual((gh.did("disable"), builder.did("disable"), gh.posted), ([], [], []), setting)
            self.assertIsNotNone(gh.pr["auto_merge"])

    def test_a_persons_own_after_this_tool_took_its_own_off(self):
        gh = GitHub({"auto_merge": {"enabled_by": {"login": "writer"}}, "head": {"sha": NEW, "repo": {"id": 1}}}, comments=[ASKED, UNSET])
        said, gh, _, _ = run("nothing", gh=gh)
        self.assertIn("not by this tool", said)
        self.assertEqual(gh.did("disable"), [])

    def test_ours_by_an_outstanding_ask_whoever_github_says_enabled_it(self):
        for enabled in ({}, {"enabled_by": None}, {"enabled_by": {"login": "somebody-else"}}, dict(ARMED)):
            gh = GitHub({"auto_merge": enabled, "head": {"sha": NEW, "repo": {"id": 1}}}, comments=[ASKED])
            said, gh, _, _ = run("everything", gh=gh)
            self.assertIn("taken off", said, enabled)

    def test_only_the_workflow_accounts_marks_count(self):
        gh = GitHub({"auto_merge": dict(ARMED), "head": {"sha": NEW, "repo": {"id": 1}}})
        gh.pages = lambda path, limit: [{"user": {"login": "mallory", "type": "User"}, "body": ASKED}]
        said, gh, _, _ = run(gh=gh)
        self.assertIn("not by this tool", said)                          # somebody's comment is no mark of ours

    def test_switched_on_but_unmarked_is_taken_off_in_the_same_run(self):
        gh = GitHub()
        gh.post_fails = True
        said, gh, m, _ = run(gh=gh)
        self.assertIsNone(gh.pr["auto_merge"])
        self.assertTrue(m.failed)                                         # (its own mark of taking it off could not be written either)

    def test_an_enable_whose_answer_was_lost_is_taken_off(self):
        gh = GitHub()
        builder = gh.builder()
        builder.enable_raises = True
        said, gh, _, _ = run(gh=gh, asker=builder)
        self.assertIn("taken off", said)
        self.assertIsNone(gh.pr["auto_merge"])


class NeverLeftSetWhenItWouldNotBeSetNow(unittest.TestCase):
    def off(self, said, gh):
        self.assertIn("taken off auto-merge", said)
        self.assertIsNone(gh.pr["auto_merge"])
        self.assertTrue(gh.posted[-1][2]["body"].startswith(f"<!-- factory-merger unset sha={gh.pr['head']['sha']} -->"))

    def test_a_new_version_either_setting_off_before_the_gate_is_asked(self):
        for setting in ("everything", "ordinary"):
            said, gh, _, _ = run(setting, raises=RuntimeError("never asked"), gh=armed_for(head=NEW))
            self.off(said, gh)

    def test_a_new_version_that_passed_is_set_again_by_the_next_run(self):
        gh = armed_for(head=NEW)
        said, gh, _, _ = run("everything", {**PASSED, "head_sha": NEW}, gh=gh)
        self.off(said, gh)
        said, gh, _, _ = run("everything", {**PASSED, "head_sha": NEW}, gh=gh)
        self.assertIn("set to merge by itself", said)

    def test_the_setting_lowered_ordinary_and_high_a_finding_not_held_or_the_gate_unread(self):
        for kw in ({"setting": "nothing"}, {"setting": "ordinary", "decided": {**PASSED, "tier": {"review": risk.HIGH, "areas": ["x"]}}},
                   {"decided": {**PASSED, "state": "failure"}}, {"held": False}, {"raises": RuntimeError("gate")}):
            said, gh, _, _ = run(gh=armed_for(), **kw)
            self.off(said, gh)

    def test_taken_off_with_the_workflows_own_token_first_and_the_builders_where_github_will_not(self):
        said, gh, _, builder = run("nothing", gh=armed_for(), asker=None)  # no builder token at all
        self.off(said, gh)
        self.assertEqual(len(gh.did("disable")), 1)
        gh = armed_for()
        gh.may_disable = False
        said, gh, _, builder = run("nothing", gh=gh)
        self.off(said, gh)
        self.assertEqual(len(builder.did("disable")), 1)

    def test_a_disarm_github_does_not_confirm_fails_the_run_and_leaves_no_mark(self):
        for how in ("refused", "stays"):
            gh = armed_for()
            if how == "refused":
                gh.may_disable = False
            else:
                gh.stays_armed = True
            said, gh, m, _ = run("nothing", gh=gh, asker=None)
            self.assertIn("COULD NOT", said, how)
            self.assertTrue(m.failed)
            self.assertEqual(gh.posted, [], how)


def sweep(gh, setting="everything", **kw):
    out = []
    text = "spec: factory/0.1\nintake: []\n" + (f"merge_by_itself: {setting}\n" if setting else "")
    with mock.patch.object(review_gate, "load_config", lambda g, b: config.parse(text)), \
            mock.patch.object(merger, "held_for_review", lambda g, b, a=None: (True, "")), \
            mock.patch.object(review_gate, "evaluate_one", lambda g, pr, cfg: {**PASSED, "head_sha": pr["head"]["sha"], "state": "pending"}), \
            mock.patch("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a)))):
        code = merger.main(["--sweep", *kw.get("args", [])], env={"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t", "FACTORY_SWEEP_HOUR": "1",
                                                                  **kw.get("env", {})}, gh=gh, asker=kw.get("asker"))
    return code, out


class Many(GitHub):
    """Forty open pull requests; the oldest armed by this tool for an earlier version."""
    def __init__(self):
        super().__init__()
        self.prs = {n: {**self.pr, "number": n, "node_id": f"PR_{n}"} for n in range(1, 41)}
        self.prs[1] = {**self.prs[1], "head": {"sha": NEW, "repo": {"id": 1}}, "auto_merge": dict(ARMED)}
        self.fail_on, self.reads = None, 0

    def get(self, path):
        if path.startswith("pulls/"):
            n = int(path.split("/")[1])
            if n == self.fail_on:
                raise OSError("made up")
            return dict(self.prs[n])
        return super().get(path)

    def pages(self, path, limit):
        self.reads += 1
        if path.startswith("pulls?"):
            return [dict(self.prs[n]) for n in sorted(self.prs, reverse=True)][:limit]
        n = int(path.split("/")[1])
        if n == self.fail_on:
            raise OSError("made up")
        return [{"user": {"login": "github-actions[bot]", "type": "Bot"}, "body": ASKED}] if n == 1 else []

    def graphql(self, query, variables):
        self.asked.append((query, variables))
        self.prs[int(variables["id"].split("_")[1])]["auto_merge"] = None
        return {"data": {"disablePullRequestAutoMerge": {"pullRequest": {"number": 1}}}}

    def _request(self, method, path, body):
        self.state["posted"].append((method, path, body))


class TheSweep(unittest.TestCase):
    def test_forty_open_the_oldest_armed_is_looked_after(self):
        gh = Many()
        code, out = sweep(gh, args=["--no-arming"])
        self.assertEqual(len(out), 1)                                     # the one on auto-merge, alone
        self.assertTrue(out[0].startswith("#1: taken off"))
        self.assertIsNone(gh.prs[1]["auto_merge"])
        self.assertEqual(code, 0)

    def test_one_pull_request_failing_never_stops_the_sweep_and_the_run_fails(self):
        gh = Many()
        gh.prs[20] = {**gh.prs[20], "auto_merge": dict(ARMED)}
        gh.fail_on = 20
        code, out = sweep(gh, args=["--no-arming"])
        self.assertEqual(code, 1)
        self.assertIn("#20: could not be looked at", " ".join(out))
        self.assertTrue(any(line.startswith("#1: taken off") for line in out))

    def test_no_builder_token_still_takes_off(self):
        gh = Many()
        code, out = sweep(gh, args=["--no-arming"])
        self.assertTrue(any(line.startswith("#1: taken off") for line in out))
        self.assertEqual(code, 0)


class TheIntentFirst(unittest.TestCase):
    """Its intent is written before GitHub is asked, so no order of failures leaves an auto-merge it does not know."""
    def test_switched_on_and_nothing_after_written_is_confirmed_next_run(self):
        gh = GitHub()
        builder = gh.builder()
        real = gh._request

        def once_then_fail(method, path, body):
            if "asked sha=" in body["body"]:
                raise OSError("made up")                               # its confirmation lost
            real(method, path, body)
        gh._request = once_then_fail
        said, gh, m, _ = run(gh=gh, asker=builder)
        self.assertIsNotNone(gh.pr["auto_merge"])
        self.assertTrue(m.failed)
        gh._request = real
        said, gh, _, _ = run(gh=gh)                                       # next run: its own, by its intent; confirmed
        self.assertIn("confirmed", said)
        self.assertTrue(gh.posted[-1][2]["body"].startswith(f"<!-- factory-merger asked sha={SHA} -->"))

    def test_switched_on_the_job_died_and_it_would_not_be_set_now_is_taken_off(self):
        gh = GitHub({"auto_merge": dict(ARMED)}, comments=[f"<!-- factory-merger asking sha={SHA} -->\nx"])
        said, gh, _, _ = run("nothing", gh=gh)
        self.assertIn("taken off", said)
        self.assertIsNone(gh.pr["auto_merge"])

    def test_its_intent_with_nothing_switched_on_is_tidied_then_set_afresh(self):
        gh = GitHub(comments=[f"<!-- factory-merger asking sha={SHA} -->\nx"])     # the job died before GitHub was asked
        said, gh, _, builder = run(gh=gh)
        bodies = [b["body"] for _, _, b in gh.posted]
        self.assertTrue(bodies[0].startswith(f"<!-- factory-merger unset sha={SHA} -->"))
        self.assertIn("set to merge by itself", said)

    def test_a_persons_auto_merge_after_a_tidied_intent_is_theirs(self):
        gh = GitHub({"auto_merge": {"enabled_by": {"login": "writer"}}},
                    comments=[f"<!-- factory-merger asking sha={SHA} -->\nx", f"<!-- factory-merger unset sha={SHA} -->\nx"])
        said, gh, _, _ = run("nothing", gh=gh)
        self.assertIn("not by this tool", said)

    def test_its_intent_not_written_nothing_is_asked(self):
        gh = GitHub()
        gh.post_fails = True
        said, gh, m, builder = run(gh=gh)
        self.assertIn("nothing is asked", said)
        self.assertEqual(builder.did("enable"), [])
        self.assertIsNone(gh.pr["auto_merge"])


class TheRaces(unittest.TestCase):
    def test_an_intent_is_never_tidied_away_from_one_switched_on_meanwhile(self):
        gh = GitHub(comments=[f"<!-- factory-merger asking sha={SHA} -->\nx"])
        listed = dict(gh.pr)                                              # listed before another run switched it on
        gh.pr["auto_merge"] = dict(ARMED)
        text = "spec: factory/0.1\nintake: []\nmerge_by_itself: everything\n"
        with mock.patch.object(review_gate, "load_config", lambda g, b: config.parse(text)), \
                mock.patch.object(merger, "held_for_review", lambda g, b, a=None: (True, "")), \
                mock.patch.object(review_gate, "evaluate_one", lambda g, pr, cfg: PASSED):
            said = merger.Merger(gh, gh.builder()).one(7, listed)
        self.assertNotIn("unset", " ".join(b["body"] for _, _, b in gh.posted))
        self.assertIn("confirmed", said)                                  # its own, by its intent

    def test_a_stale_listing_never_arms(self):
        for change in ({"state": "closed"}, {"draft": True}, {"base": {"ref": "other", "repo": {"id": 1, "default_branch": "main"}}},
                       {"head": {"sha": SHA, "repo": {"id": 2}}}, {"head": {"sha": NEW, "repo": {"id": 1}}}):
            gh = GitHub()
            listed = dict(gh.pr)
            gh.pr.update(change)                                          # what GitHub says now
            builder = gh.builder()
            text = "spec: factory/0.1\nintake: []\nmerge_by_itself: everything\n"
            with mock.patch.object(review_gate, "load_config", lambda g, b: config.parse(text)), \
                    mock.patch.object(merger, "held_for_review", lambda g, b, a=None: (True, "")), \
                    mock.patch.object(review_gate, "evaluate_one", lambda g, pr, cfg: PASSED):
                said = merger.Merger(gh, builder).one(7, listed)
            self.assertEqual(builder.did("enable"), [], change)
            self.assertIn("nothing asked", said, change)

    def test_every_run_first_looks_after_every_pull_request_on_auto_merge(self):
        # GitHub keeps one run waiting per group, and a later one replaces it, so a run for one pull request can be
        # dropped: every run's first step therefore looks after all of them, whatever started it (both workflows).
        for path in (PLAIN, WITH_PASS):
            steps = yaml.safe_load(path.read_text())["jobs"]["merge"]["steps"]
            look = next(s for s in steps if s.get("name", "").startswith("Look after"))
            # (v0.120.3: then it judges, for the step that sets; its first command looks after every one, whatever started it)
            commands = [one.strip() for one in look["run"].strip().splitlines() if "factory.merger" in one]
            self.assertEqual(commands[0], 'python3 -m factory.merger --sweep --no-arming --judge-into "$RUNNER_TEMP/judged.json"')
            self.assertTrue(all("--judge-only" in one for one in commands[1:]))
        # and that step, run for whatever pull request, takes off another one on auto-merge that needs it
        gh = Many()                                                        # #1 armed for an earlier version
        code, out = sweep(gh, args=["--no-arming"])
        self.assertTrue(out[0].startswith("#1: taken off"))

    def test_every_run_is_one_at_a_time_for_the_repository(self):
        for path in (PLAIN, WITH_PASS):
            flow = yaml.safe_load(path.read_text())
            self.assertEqual(flow["concurrency"], {"group": "factory-merger-${{ github.repository }}", "cancel-in-progress": False})


class TheLastGuards(unittest.TestCase):
    def test_a_list_that_does_not_say_which_are_on_auto_merge_fails_the_run(self):
        gh = Many()
        real = gh.pages

        def without(path, limit):
            found = real(path, limit)
            if path.startswith("pulls?"):
                for one in found:
                    one.pop("auto_merge", None)
            return found
        gh.pages = without
        code, out = sweep(gh, args=["--no-arming"])
        self.assertEqual(code, 1)
        self.assertIn("does not say which are on auto-merge", out[0])

    def test_a_refusal_closes_its_intent_at_once(self):
        gh = GitHub()
        builder = gh.builder()
        builder.enable_answer = {"errors": [{"message": "Auto merge is not allowed for this repository"}]}
        run(gh=gh, asker=builder)
        words = [b["body"].split(" sha=")[0].rsplit(" ", 1)[1] for _, _, b in gh.posted]
        self.assertEqual(words, ["asking", "refused", "unset"])
        gh.pr["auto_merge"] = {"enabled_by": {"login": "writer"}}         # a person's own, later
        said, gh, _, _ = run("nothing", gh=gh)
        self.assertIn("not by this tool", said)


class Counting(Many):
    """GitHub's requests, counted, at what each costs: a list of pull requests one read for each hundred, the factory
    file one, the hold four, the gate eight (as a judged pull request costs the gate today)."""
    def __init__(self, n):
        GitHub.__init__(self)
        self.prs = {k: {**self.pr, "number": k, "node_id": f"PR_{k}"} for k in range(1, n + 1)}
        self.fail_on, self.reads, self.count = None, 0, 0

    def get(self, path):
        self.count += 1
        return super().get(path)

    def pages(self, path, limit):
        found = super().pages(path, limit)
        self.count += max(1, -(-len(found) // 100))
        return found

    def graphql(self, query, variables):
        self.count += 1
        return super().graphql(query, variables)


def counted(n, args):
    gh = Counting(n)

    def config_(g, b):
        gh.count += 1
        return config.parse("spec: factory/0.1\nintake: []\nmerge_by_itself: everything\n")

    def held_(g, b, a=None):
        gh.count += 4
        return True, ""

    def gate_(g, pr, cfg):
        gh.count += 8
        return {**PASSED, "head_sha": pr["head"]["sha"], "state": "pending"}
    with mock.patch.object(review_gate, "load_config", config_), mock.patch.object(merger, "held_for_review", held_), \
            mock.patch.object(review_gate, "evaluate_one", gate_), mock.patch("builtins.print", lambda *a, **k: None):
        merger.main(args, env={"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t", "FACTORY_SWEEP_HOUR": "1"}, gh=gh, asker=gh.builder())
    return gh.count


class TheCost(unittest.TestCase):
    """The requests one hourly sweep costs, both its steps, for 0, 10, 50 and 200 open pull requests none on auto-merge:
    the taking-off step reads the list alone; the arming step judges at most JUDGED, so its cost stops growing."""
    def test_held(self):
        for n, off, on in ((0, 1, 1), (10, 1, 97), (50, 1, 97), (200, 2, 98)):
            with self.subTest(n=n):
                self.assertEqual(counted(n, ["--sweep", "--no-arming"]), off)
                self.assertEqual(counted(n, ["--sweep"]), on)

    def test_the_rotation_gives_each_its_turn(self):
        seen = set()
        gh = Counting(50)
        for hour in range(1, 6):
            got = merger.sweep(gh, merger.Merger(gh, gh), True, {"FACTORY_SWEEP_HOUR": str(hour)})
            seen |= {p["number"] for p in got}
        self.assertEqual(seen, set(range(1, 51)))


class HeldForReview(unittest.TestCase):
    """v0.120.2: the hold, as an account that does not administer rulesets sees it. Like the real GitHub, this made-up
    one shows a ruleset's `bypass_actors` only to an administrator (`admin=True`), and to every reader its own
    `current_user_can_bypass` (`can_bypass`, None: not given)."""

    class Rules(GitHub):
        def __init__(self, rules=None, ruleset=None, protection=None, required=True, admin=False, can_bypass="never", branch=None):
            super().__init__()
            self.rules, self.ruleset, self.protection, self.required = rules, ruleset, protection, required
            self.branch = branch                   # (v0.120.6: the branch's own answer, `branches/main`; None: not read)
            self.admin, self.can_bypass, self.read = admin, can_bypass, []

        def pages(self, path, limit):              # (v0.120.4: the rules read page by page, as GitHub hands them)
            if path.startswith("rules/branches/"):
                return self.get(path)
            return super().pages(path, limit)

        def get(self, path):
            self.read.append(path)
            if path.startswith("rules/branches/"):
                if self.rules is None:
                    raise OSError("not read")
                return self.rules
            if path.startswith("rulesets/"):
                if self.ruleset is None:
                    raise OSError("not read")
                shown = {k: v for k, v in self.ruleset.items() if k != "bypass_actors" or self.admin}     # (as GitHub: administrators alone)
                if self.can_bypass is not None:
                    shown["current_user_can_bypass"] = self.can_bypass
                return shown
            if path.startswith("branches/") and path.endswith("/protection"):
                if self.protection is None:
                    raise OSError("not read")
                return self.protection
            if path == "branches/main":
                if self.branch is None:
                    raise OSError("not read")
                return self.branch
            return super().get(path)

    RULE = [{"type": "required_status_checks", "ruleset_id": 9,
             "parameters": {"required_status_checks": [{"context": "independent-review", "integration_id": 15368}]}}]
    OURS = {"enforcement": "active", "bypass_actors": []}          # our own ruleset, as an administrator would read it

    def held(self, asker_kw=None, **kw):
        """(held?, why) with the workflow's token `gh` and, unless asker_kw is False, the builder's account `asker`."""
        gh = self.Rules(**{**kw, "can_bypass": kw.get("can_bypass", "never")})
        asker = None if asker_kw is False else self.Rules(**{**kw, **(asker_kw or {})})
        with mock.patch.object(merger.lesson_check, "gate_required", lambda g, b: gh.required):
            return merger.held_for_review(gh, "main", asker)

    def test_our_own_ruleset_as_the_builders_account_sees_it(self):
        self.assertEqual(self.held(rules=self.RULE, ruleset=self.OURS), (True, ""))       # bypass_actors withheld; "never": held
        self.assertEqual(self.held(rules=self.RULE, ruleset=self.OURS, admin=True), (True, ""))     # shown, and empty: held

    def test_each_fact_missing_is_named(self):
        cases = {
            "this account may bypass": (dict(rules=self.RULE, ruleset=self.OURS, can_bypass="always"), "bypass"),
            "pull requests only": (dict(rules=self.RULE, ruleset=self.OURS, can_bypass="pull_requests_only"), "bypass"),
            "exempt": (dict(rules=self.RULE, ruleset=self.OURS, can_bypass="exempt"), "bypass"),
            "a bypass list shown, not empty": (dict(rules=self.RULE, ruleset={"enforcement": "active", "bypass_actors": [{"actor_type": "RepositoryRole"}]},
                                                    admin=True), "bypass"),
            "not given is never taken as never": (dict(rules=self.RULE, ruleset=self.OURS, can_bypass=None), "unread"),
            "the ruleset not read": (dict(rules=self.RULE), "unread"),
            "not active": (dict(rules=self.RULE, ruleset={"enforcement": "evaluate", "bypass_actors": []}), "active"),
            "not tied to GitHub Actions": (dict(rules=[{**self.RULE[0], "parameters": {"required_status_checks": [{"context": "independent-review",
                                                                                                                  "integration_id": 1}]}}], ruleset=self.OURS), "tied"),
            "tied to no source": (dict(rules=[{**self.RULE[0], "parameters": {"required_status_checks": [{"context": "independent-review"}]}}],
                                       ruleset=self.OURS), "tied"),
            "not required": (dict(rules=self.RULE, ruleset=self.OURS, required=False), "required"),
        }
        for name, (kw, word) in cases.items():
            with self.subTest(name=name):
                held, why = self.held(**kw)
                self.assertFalse(held)
                self.assertEqual(why, merger.NOT_HELD[word].format(context="independent-review", branch="main"))
                self.assertEqual(len(why.splitlines()), 1)

    def test_who_may_bypass_is_read_as_the_builders_account(self):
        gh, asker = self.Rules(rules=self.RULE, ruleset=self.OURS, can_bypass="always"), self.Rules(rules=self.RULE, ruleset=self.OURS)
        with mock.patch.object(merger.lesson_check, "gate_required", lambda g, b: True):
            self.assertEqual(merger.held_for_review(gh, "main", asker), (True, ""))      # the workflow's own bypass is not what counts
        self.assertIn("rulesets/9", asker.read)
        self.assertNotIn("rulesets/9", gh.read)

    def test_the_look_after_step_with_no_builders_account_judges_the_rule_alone(self):
        self.assertEqual(self.held(asker_kw=False, rules=self.RULE, ruleset=self.OURS, can_bypass=None), (True, ""))     # never a take-off for what it cannot see
        self.assertEqual(self.held(asker_kw=False, rules=self.RULE), (True, ""))       # (rules/branches lists active rules alone)
        self.assertFalse(self.held(asker_kw=False, rules=self.RULE, ruleset={"enforcement": "disabled"})[0])
        self.assertFalse(self.held(asker_kw=False, rules=self.RULE, ruleset=self.OURS, required=False)[0])
        tied_elsewhere = [{**self.RULE[0], "parameters": {"required_status_checks": [{"context": "independent-review", "integration_id": 1}]}}]
        self.assertFalse(self.held(asker_kw=False, rules=tied_elsewhere, ruleset=self.OURS)[0])

    def test_branch_protection_enforced_for_administrators_only(self):
        checks = {"required_status_checks": {"checks": [{"context": "independent-review", "app_id": 15368}]}}
        self.assertTrue(self.held(rules=[], protection={**checks, "enforce_admins": {"enabled": True}})[0])
        self.assertFalse(self.held(rules=[], protection={**checks, "enforce_admins": {"enabled": False}})[0])
        no_source = {"required_status_checks": {"contexts": ["independent-review"]}, "enforce_admins": {"enabled": True}}
        self.assertFalse(self.held(rules=[], protection=no_source)[0])                    # naming no source: not enough
        # (v0.120.6: its administrators' answer not shown, and the branch's own not read either: that is the one fact named)
        self.assertEqual(self.held(rules=[], protection=None)[1], merger.NOT_HELD["unshown"].format(context="independent-review", branch="main"))

    # v0.120.6: what a non-administrator was shown on a real project held by classic protection, 26 December 2026
    # (`GET branches/main`, trimmed), its administrators' answer refused to both the workflow's token and the builder's pass
    SHOWN = {"name": "main", "protected": True, "protection": {"enabled": True, "required_status_checks": {
        "enforcement_level": "everyone", "contexts": ["unit-tests", "independent-review"],
        "checks": [{"context": "unit-tests", "app_id": 15368}, {"context": "independent-review", "app_id": 15368}]}}}

    def shown(self, **changed):
        branch = {**self.SHOWN, "protection": {**self.SHOWN["protection"], "required_status_checks": {
            **self.SHOWN["protection"]["required_status_checks"], **changed.pop("checks", {})}}}
        branch["protection"].update(changed)
        return branch

    def test_classic_protection_as_the_branch_shows_it_where_its_administrators_answer_is_refused(self):
        self.assertEqual(self.held(rules=[], protection=None, branch=self.SHOWN), (True, ""))
        self.assertEqual(self.held(asker_kw=False, rules=[], protection=None, branch=self.SHOWN), (True, ""))

    def test_each_fact_the_branch_does_not_show_is_named(self):
        actions = lambda **c: [{"context": "independent-review", "app_id": 15368, **c}]     # noqa: E731
        cases = {
            "not enabled": (self.shown(enabled=False), "off"),
            "enabled not a boolean": (self.shown(enabled="true"), "off"),
            "enabled missing": ({"protected": True, "protection": {"required_status_checks": self.SHOWN["protection"]["required_status_checks"]}}, "off"),
            "no protection shown": ({"protected": True}, "unshown"),
            "protection of another type": ({"protected": True, "protection": ["enabled"]}, "unshown"),
            "the branch not an object": (["main"], "unshown"),
            "enforced for non-administrators only": (self.shown(checks={"enforcement_level": "non_admins"}), "everyone"),
            "enforcement off": (self.shown(checks={"enforcement_level": "off"}), "everyone"),
            "enforcement in other letters": (self.shown(checks={"enforcement_level": "Everyone"}), "everyone"),
            "enforcement missing": (self.shown(checks={"enforcement_level": None}), "everyone"),
            "required checks missing": (self.shown(required_status_checks=None), "everyone"),
            "the gate named in contexts alone": (self.shown(checks={"checks": [{"context": "unit-tests", "app_id": 15368}]}), "classic_tied"),
            "the gate from another app": (self.shown(checks={"checks": actions(app_id=1)}), "classic_tied"),
            "the gate from no app": (self.shown(checks={"checks": actions(app_id=None)}), "classic_tied"),
            "the app id as text": (self.shown(checks={"checks": actions(app_id="15368")}), "classic_tied"),
            "the app id a float": (self.shown(checks={"checks": actions(app_id=15368.0)}), "classic_tied"),
            "checks of another type": (self.shown(checks={"checks": {"independent-review": 15368}}), "classic_tied"),
        }
        for name, (branch, word) in cases.items():
            with self.subTest(name=name):
                held, why = self.held(rules=[], protection=None, branch=branch)
                self.assertFalse(held)
                self.assertEqual(why, merger.NOT_HELD[word].format(context="independent-review", branch="main"))
                self.assertEqual(len(why.splitlines()), 1)

    def test_the_administrators_answer_where_shown_is_judged_as_before_whatever_the_branch_shows(self):
        checks = {"required_status_checks": {"checks": [{"context": "independent-review", "app_id": 15368}]}}
        found = self.held(rules=[], protection={**checks, "enforce_admins": {"enabled": False}}, branch=self.SHOWN)
        self.assertEqual(found, (False, merger.NOT_HELD["protection"].format(context="independent-review", branch="main")))

    def test_a_rulesets_shortfall_is_still_the_fact_named(self):
        held, why = self.held(rules=self.RULE, ruleset=self.OURS, can_bypass="always", protection=None, branch=self.shown(enabled=False))
        self.assertEqual((held, why), (False, merger.NOT_HELD["bypass"].format(context="independent-review", branch="main")))

    def test_the_run_says_the_one_fact_on_the_pull_request_line(self):
        gh = self.Rules(rules=self.RULE, ruleset=self.OURS, can_bypass=None)
        m = merger.Merger(gh, self.Rules(rules=self.RULE, ruleset=self.OURS, can_bypass="always"))
        m.default = "main"
        with mock.patch.object(merger.lesson_check, "gate_required", lambda g, b: True):
            self.assertEqual(m.held(), (False, merger.NOT_HELD["bypass"].format(context="independent-review", branch="main")))


if __name__ == "__main__":
    unittest.main()
