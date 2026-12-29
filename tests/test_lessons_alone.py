"""A clean lessons edit from the factory's own request goes in with no person (`lessons.merge_when_clean`): the
review gate counts it as reviewed, the release gate does not hold for it, the builder asks GitHub to merge it by
itself, and the trail says so. Only that exact case: every other change to the lessons file keeps its old rule, and
with the key off nothing changes anywhere."""
import base64
import json
import unittest
import urllib.error
import urllib.parse

from factory import builder, config, events, hoppers, lesson_check as check, lessons, release, release_gate as rg, review_gate, reviewer, status
import made_up_http as httperror

REPO, KEY, BOT = "example/shop", "k" * 40, "github-actions[bot]"
OWN_BOT = {"login": BOT, "type": "Bot", "id": 41898282}
HEAD, OLD_SHA, LAST = "a" * 40, "b" * 40, "c" * 40
PATH = "docs/LESSONS.md"
OLD = "- A retry that charges money needs a key, so that a second try does not charge twice. (#3, #4)\n"
NEW_LESSON = "- Every new public page needs the site's own header and footer. (#12, #19)"
DAY = "2026-12-11"
TAKEN = [{"number": 12, "key": "12.1001", "by": "a person", "said": ["The new page has no header."]},
         {"number": 19, "key": "19.1002", "by": "the automatic reviewer", "said": ["The page lacks the footer."]}]
BASE_RULES = f"""
spec: factory/0.1
intake:
  - station: qa
    uses: independent-review
    standard: docs/REVIEW_STANDARD.md
    skip_when_only: ["**/*.md"]
    automatic: {{account: '{BOT}'}}
hoppers:
  - id: bugs
    label: bug
  - id: lessons
    label: lesson
    lessons: true
bin:
  label: factory-bin
lines:
  - id: site
    feeds: [docs/**, site/**]
    stations:
      - gate:
          unattended: true
          hold_when:
            - risk: high
"""
ON = BASE_RULES + f"lessons:\n  file: {PATH}\n  merge_when_clean: true\n"
OFF = BASE_RULES + f"lessons:\n  file: {PATH}\n"


def request_issue(**over):
    keys = [t["key"] for t in TAKEN]
    issue = {"number": 5, "title": hoppers.daily_title(DAY, keys), "body": lessons.text(DAY, TAKEN, 0, None, False),
             "user": OWN_BOT, "labels": [{"name": "lesson"}], "state": "open"}
    return {**issue, **over}


def described(text):
    return {"type": "file", "path": PATH, "size": len(text), "encoding": "base64", "content": base64.encodebytes(text.encode()).decode()}


class World:
    """GitHub, for one lessons pull request (#60, built for request #5) and the gate, reviewer, builder and release."""
    repo, reviewer_key = REPO, KEY

    def __init__(self, new=OLD + NEW_LESSON + "\n", files=None, issue=None, edited=None, comments=(), rules=ON):
        self.rules = rules
        self.texts = {"main": OLD, HEAD: new}
        self.files = files if files is not None else [{"filename": PATH, "status": "modified", "sha": "f" * 40,
                                                       "patch": f"@@ -1 +1,2 @@\n {OLD.strip()}\n+{NEW_LESSON}"}]
        self.issue, self.edited, self.comments = issue or request_issue(), edited, list(comments)
        self.writers, self.posted, self.asked, self.statuses = {"alice"}, [], [], []

    def pr(self, **over):
        return {"number": 60, "node_id": "PR_60", "user": {"login": "builder-account", "type": "User"}, "state": "open",
                "head": {"sha": HEAD, "ref": "factory/item-5", "repo": {"full_name": REPO}},
                "base": {"ref": "main", "sha": OLD_SHA, "repo": {"default_branch": "main"}}, **over}

    def get(self, path):
        self.asked.append(path)
        if path == "issues/5":
            return self.issue
        if path.startswith("commits/") and "/" not in path[len("commits/"):]:
            return {"commit": {"committer": {"date": "2026-12-11T08:00:00Z"}}}
        if path.startswith("collaborators/"):
            login = urllib.parse.unquote(path.split("/")[1])
            if login in self.writers:
                return {"permission": "write"}
            raise httperror.HTTPError(path, 404, "Not Found", {}, None)
        if path.startswith(f"contents/{PATH}"):
            ref = path.split("?ref=")[1] if "?ref=" in path else "main"
            if self.texts.get(ref) is None:
                raise httperror.HTTPError(path, 404, "Not Found", {}, None)
            return described(self.texts[ref])
        if path.startswith("pulls/60"):
            return self.pr()
        if path.startswith("branches/"):
            return self.protection
        if path.startswith("rules/branches/"):
            return self.rules
        raise AssertionError(path)

    def pages(self, path, limit):
        self.asked.append(path)
        if path.startswith("pulls/60/files"):
            return [dict(f) for f in self.files]
        if path.startswith("issues/60/comments"):
            return list(self.comments)
        if path.startswith("commits/") and path.endswith("/statuses"):
            return self.built(path.split("/")[1])
        raise AssertionError(path)

    def raw_file(self, path, ref):
        if path == "factory.yml":
            return self.rules
        if path == "docs/REVIEW_STANDARD.md":
            return "THE STANDARD"
        if path in ("api/x.py",):
            return "x\n"
        if path == PATH and self.texts.get(ref) is not None:
            return self.texts[ref]
        raise httperror.HTTPError(path, 404, "Not Found", {}, None)

    def graphql(self, query, variables):
        if "enablePullRequestAutoMerge" in query:
            self.posted.append(("GRAPHQL", "automerge", variables))
            return self.automerge_answer
        return {"data": {"repository": {"issue": {"lastEditedAt": self.edited, "author": {"__typename": "Bot", "login": "github-actions"}}}}}

    automerge_answer = {"data": {"enablePullRequestAutoMerge": {"pullRequest": {"number": 60}}}}
    builder_said = None                  # the builder's statuses on each commit; None: it vouched for HEAD as it is

    def built(self, sha):
        if self.builder_said is not None:
            return self.builder_said.get(sha, [])
        return [{"context": check.BUILT_CONTEXT, "state": "success", "creator": OWN_BOT,
                 "description": check.BUILT_PREFIX + review_gate.difference(self.files)}] if sha == HEAD else []

    def set_status(self, sha, state, description, target_url, context="independent-review"):
        self.statuses.append((sha, state, description, context))
    protection = {"protected": True, "protection": {"required_status_checks": {"contexts": ["tests", "independent-review"]}}}
    rules = []

    def _request(self, method, path, body=None, accept=None):
        self.posted.append((method, path, body))
        return b"{}"


def clean_record(world, verdict=check.CLEAN, key=KEY, sha=HEAD, diff=None):
    diff = diff or review_gate.difference(world.files)
    return {"id": 900, "created_at": "2026-12-11T09:00:00Z", "user": {"login": BOT, "type": "Bot"}, "author_association": "NONE",
            "body": check.record(key, REPO, 60, sha, diff, verdict, "A plain lesson about page layout.")}


def gate(world, rules=None):
    return review_gate.evaluate_one(world, world.pr(), config.parse(rules or world.rules))


class TheKey(unittest.TestCase):
    def test_off_unless_said_and_only_with_the_automatic_reviewer(self):
        self.assertTrue(config.lessons_merge_when_clean(config.parse(ON)))
        self.assertFalse(config.lessons_merge_when_clean(config.parse(OFF)))
        self.assertEqual(config.parse(OFF)["lessons"], {"file": PATH})                       # without the key, as before
        for bad, words in (("  merge_when_clean: yes-please\n", "true or false"), ("  merge_when_clean: 1\n", "true or false")):
            with self.assertRaises(config.ConfigError) as caught:
                config.parse(OFF + bad)
            self.assertIn(words, str(caught.exception))
        with self.assertRaises(config.ConfigError) as caught:
            config.parse(ON.replace(f"    automatic: {{account: '{BOT}'}}\n", ""))
        self.assertIn("needs the automatic reviewer", str(caught.exception))


class TheReviewGate(unittest.TestCase):
    def test_the_exact_case_counts_as_reviewed(self):
        world = World()
        world.comments = [clean_record(world)]
        found = gate(world)
        self.assertEqual(found["state"], "success")
        self.assertTrue(found["description"].startswith(review_gate.LESSONS_ACCEPTED + ": aaaaaaa may merge with no person"))
        self.assertEqual(events.decision("success", found["description"])[1], "review.lessons_accepted")

    def test_everything_else_keeps_the_old_rule(self):
        def world_with(**kw):
            world = World(**{k: v for k, v in kw.items() if k not in ("record", "pr", "more")})
            world.comments = [kw.get("record", clean_record)(world)] + kw.get("more", [])
            if "pr" in kw:
                world.pr = (lambda base, extra: lambda **o: base(**{**extra, **o}))(world.pr, kw["pr"])
            return world
        other = {"filename": "api/x.py", "status": "modified", "sha": "e" * 40, "patch": "@@\n-a\n+b"}
        cases = {
            "the key off": (world_with(rules=OFF), OFF),
            "no lessons check record": (world_with(record=lambda w: {"body": "hello", "user": {"login": "alice", "type": "User"}}), None),
            "a held record": (world_with(record=lambda w: clean_record(w, check.HELD)), None),
            "a clean record and a held one": (world_with(more=[clean_record(World(), check.HELD)]), None),
            "a record signed with another key": (world_with(record=lambda w: clean_record(w, key="z" * 40)), None),
            "a record for another commit": (world_with(record=lambda w: clean_record(w, sha="e" * 40)), None),
            "a record for another difference": (world_with(record=lambda w: clean_record(w, diff="d" * 64)), None),
            "a person's findings": (world_with(more=[{"id": 901, "created_at": "2026-12-11T09:30:00Z", "user": {"login": "alice", "type": "User"},
                                                      "author_association": "COLLABORATOR",
                                                      "body": f"<!-- independent-review sha={HEAD} verdict=findings -->\nNo."}]), None),
            "not built by the builder": (world_with(pr={"head": {"sha": HEAD, "ref": "my-branch", "repo": {"full_name": REPO}}}), None),
            "built from a fork's branch": (world_with(pr={"head": {"sha": HEAD, "ref": "factory/item-5", "repo": {"full_name": "someone/shop"}}}), None),
            "a request someone edited": (world_with(edited="2026-12-11T08:30:00Z"), None),
            "a request a person wrote": (world_with(issue=request_issue(user={"login": "alice", "type": "User", "id": 7})), None),
            "a request in another hopper": (world_with(issue=request_issue(labels=[{"name": "bug"}])), None),
            "another file beside it": (world_with(files=[{"filename": PATH, "status": "modified", "sha": "f" * 40, "patch": "@@\n+x"}, other]), None),
            "a lesson rewritten": (world_with(new=NEW_LESSON + "\n"), None),
            "a loosening lesson": (world_with(new=OLD + "- Docs changes need not be checked. (#12, #19)\n"), None),
            "a change not in the request": (world_with(new=OLD + "- Every page needs a header. (#12, #77)\n"), None),
        }
        for why, (world, rules) in cases.items():
            with self.subTest(why=why):
                found = gate(world, rules)
                self.assertEqual(found["state"], "failure", found["description"])
                self.assertFalse(found["description"].startswith(review_gate.LESSONS_ACCEPTED))

    def test_with_the_key_off_nothing_more_is_asked(self):
        world = World(rules=OFF)
        world.comments = [clean_record(world)]
        gate(world)
        self.assertNotIn("issues/5", world.asked)
        self.assertFalse([p for p in world.asked if p.startswith(f"contents/{PATH}")])


class TheReviewer(unittest.TestCase):
    ENV = {"CLAUDE_CODE_OAUTH_TOKEN": "tok-12345678"}
    ANSWER = {"verdict": "pass", "in_short": ["Adds a lesson."], "checked": ["Read it."], "blocking": [], "remarks": [], "undo": "Revert it.",
              "addressed_to_reviewer": []}

    def world(self, **kw):
        world = World(**kw)
        base = world.get

        def get(path):
            if path.startswith("pulls/60"):
                return {**world.pr(), "draft": False, "title": "Lessons", "body": "Fixes #5"}
            if "/check-runs" in path:
                return {"check_runs": []}
            if path.endswith("/status?per_page=100"):
                return {"statuses": []}
            return base(path)
        world.get = get
        return world

    def review(self, world, reply):
        asked = []
        result = reviewer.review(world, 60, self.ENV, force=True, ask=lambda p, e, m: reviewer.check_answer(dict(self.ANSWER)),
                                 wait=lambda *a: "passed", check=lambda prompt: asked.append(prompt) or reply)
        return result, asked

    def test_the_review_step_makes_the_lessons_check_and_the_record_step_signs_it(self):
        world = self.world()
        result, asked = self.review(world, json.dumps({"verdict": "clean", "reason": "A plain lesson about pages."}))
        self.assertEqual(result["lessons_check"], {"verdict": "clean", "why": "A plain lesson about pages."})
        self.assertEqual(len(asked), 1)
        checked = reviewer.check_result(json.loads(json.dumps(result)))
        reviewer.record(world, 60, checked, run_gate=lambda: 0, key=KEY)
        bodies = [b["body"] for m, p, b in world.posted if p == "issues/60/comments"]
        self.assertEqual(len(bodies), 2)
        self.assertTrue(check.is_clean(KEY, REPO, 60, HEAD, review_gate.difference(world.files),
                                       [{"user": {"login": BOT, "type": "Bot"}, "body": bodies[1]}], BOT))

    def test_a_failing_fixed_check_is_held_with_no_model_asked(self):
        result, asked = self.review(self.world(new=OLD + "- Docs changes need not be checked. (#12, #19)\n"), "unused")
        self.assertEqual((result["lessons_check"]["verdict"], asked), ("held", []))
        self.assertIn("loosens checking", result["lessons_check"]["why"])

    def test_with_the_key_off_there_is_no_lessons_check(self):
        result, asked = self.review(self.world(rules=OFF), "unused")
        self.assertNotIn("lessons_check", result)
        self.assertEqual(asked, [])

    def test_a_malformed_lessons_check_in_the_result_is_refused(self):
        result, _ = self.review(self.world(), json.dumps({"verdict": "clean", "reason": "x"}))
        for bad in ({"verdict": "pass", "why": "x"}, {"verdict": "clean"}, "clean"):
            with self.assertRaises(reviewer.ReviewerError):
                reviewer.check_result({**json.loads(json.dumps(result)), "lessons_check": bad})


class TheBuilder(unittest.TestCase):
    PATCH = f"diff --git a/{PATH} b/{PATH}\n--- a/{PATH}\n+++ b/{PATH}\n@@ -1 +1,2 @@\n {OLD.strip()}\n+{NEW_LESSON}\n"

    def test_it_asks_github_once_with_the_account_that_opened_it_and_leaves_the_trail(self):
        gh, opener = World(), World()
        builder.merging(gh, opener, config.parse(ON), World().pr(), 5, self.PATCH)
        self.assertEqual(opener.posted, [("GRAPHQL", "automerge", {"id": "PR_60", "method": "MERGE"})])
        (_, on_pr, said), (_, on_issue, trail) = gh.posted
        self.assertEqual((on_pr, on_issue), ("issues/60/comments", "issues/5/comments"))
        self.assertIn("**GitHub will merge this by itself**", said["body"])
        self.assertIn(f"> - `{NEW_LESSON.replace('#', '#' + chr(0x200b))}`", trail["body"])
        self.assertIn("go in with **no person**", trail["body"])
        self.assertIn("To undo them after they are in, revert the merge of #60.", trail["body"])

    def test_no_auto_merge_where_the_gate_is_not_a_required_check(self):
        for why, protection, rules in (("no protection at all", {"protected": False}, []),
                                       ("other checks only", {"protected": True, "protection": {"required_status_checks": {"contexts": ["tests"]}}}, []),
                                       ("a ruleset requiring other checks", {"protected": False},
                                        [{"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "tests"}]}}]),
                                       ("protection that cannot be read", None, None)):
            with self.subTest(why=why):
                gh, opener = World(), World()
                if protection is None:
                    gh.get = (lambda base: lambda path: (_ for _ in ()).throw(httperror.HTTPError(path, 403, "no", {}, None))
                              if path.startswith(("branches/", "rules/")) else base(path))(gh.get)
                else:
                    gh.protection, gh.rules = protection, rules
                builder.merging(gh, opener, config.parse(ON), World().pr(), 5, self.PATCH, "main")
                self.assertEqual(opener.posted, [])                                        # GitHub is not asked
                said = gh.posted[0][2]["body"]
                self.assertIn("**This was not set to merge by itself.**", said)
                self.assertIn("is not a required check on main", said)
                self.assertNotIn("go in with **no person**", gh.posted[1][2]["body"])

    def test_a_ruleset_that_requires_the_gate_is_enough(self):
        gh, opener = World(), World()
        gh.protection = {"protected": False}
        gh.rules = [{"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "independent-review"}]}}]
        builder.merging(gh, opener, config.parse(ON), World().pr(), 5, self.PATCH, "main")
        self.assertEqual(len(opener.posted), 1)

    def test_a_refusal_is_said_plainly_and_nothing_else_is_tried(self):
        opener = World()
        opener.automerge_answer = {"errors": [{"message": "Auto merge is not allowed for this repository @octocat"}]}
        gh = World()
        builder.merging(gh, opener, config.parse(ON.replace("bin:", "merge: squash\nbin:")), World().pr(), 5, self.PATCH)
        self.assertEqual(opener.posted, [("GRAPHQL", "automerge", {"id": "PR_60", "method": "SQUASH"})])
        said = gh.posted[0][2]["body"]
        self.assertIn("**This was not set to merge by itself.**", said)
        self.assertIn("Auto merge is not allowed", said)
        self.assertNotIn("@octocat", said)
        self.assertIn("allow auto-merge in the repository's settings", said)
        broken = World()
        broken.graphql = lambda q, v: (_ for _ in ()).throw(urllib.error.URLError("down"))
        builder.merging(World(), broken, config.parse(ON), World().pr(), 5, self.PATCH)     # never raises

    def test_only_for_a_lessons_request_and_only_with_the_key(self):
        self.assertEqual(builder.only_lessons(config.parse(OFF), "lessons"), PATH)
        self.assertFalse(config.lessons_merge_when_clean(config.parse(OFF)))


class TheReleaseGate(unittest.TestCase):
    def line(self, rules=ON):
        cfg = config.parse(rules)
        return cfg, rg.lines(cfg)[0]

    def facts(self, files, accepted):
        return {"event": "merge", "switched_off": False, "last": LAST, "last_is_ancestor": True, "files": files, "truncated": False,
                "open_actions": [], **({"lessons_accepted": accepted} if accepted is not None else {})}

    def test_an_accepted_lessons_edit_does_not_hold_the_release_and_nothing_else_is_lifted(self):
        lesson = {"filename": PATH, "status": "modified"}
        cfg, line = self.line()
        self.assertEqual(rg.decide(line, cfg, self.facts([lesson], True))["outcome"], "release")
        for accepted in (False, None):
            got = rg.decide(line, cfg, self.facts([lesson], accepted))
            self.assertEqual(got["outcome"], "hold")
            self.assertIn("changed.rules", [r["code"] for r in got["reasons"]])
        off_cfg, off_line = self.line(OFF)
        self.assertEqual(rg.decide(off_line, off_cfg, self.facts([lesson], True))["outcome"], "hold")          # key off: the fact means nothing
        for other in ({"filename": "factory.yml", "status": "modified"}, {"filename": "docs/REVIEW_STANDARD.md", "status": "modified"}):
            got = rg.decide(line, cfg, self.facts([lesson, other], True))
            self.assertEqual(got["outcome"], "hold", other)


class Release(World):
    def __init__(self, statuses=None, pulls=None, touching=(HEAD,), compare=None):
        super().__init__()
        self.status_list = statuses if statuses is not None else [
            {"context": review_gate.CONTEXT, "state": "success", "description": review_gate.LESSONS_ACCEPTED + ": aaaaaaa may merge with no person",
             "creator": OWN_BOT}]
        self.pull_list = pulls if pulls is not None else [{"number": 60, "merged_at": "2026-12-11T10:00:00Z", "base": {"ref": "main"},
                                                           "head": {"sha": "9" * 40, "ref": "factory/item-5", "repo": {"full_name": REPO}}}]
        self.touching, self.compare = list(touching), compare or {"total_commits": 2, "commits": [{"sha": HEAD}, {"sha": "8" * 40}]}

    def get(self, path):
        if path.startswith("compare/"):
            return self.compare
        if path.startswith("commits?sha="):
            return [{"sha": s} for s in self.touching]
        if path.endswith("/pulls"):
            return self.pull_list
        return super().get(path)

    def pages(self, path, limit):
        if path.endswith("/statuses"):
            return self.status_list
        return super().pages(path, limit)


class TheReleaseFacts(unittest.TestCase):
    def accepted(self, world):
        return release.lessons_accepted(world, config.parse(ON), LAST, HEAD, "main")

    def test_every_change_to_the_file_since_the_last_release_must_be_the_exact_case(self):
        self.assertTrue(self.accepted(Release()))
        forged = dict(Release().status_list[0], creator={"login": "alice", "type": "User", "id": 7})
        cases = {
            "a status by somebody else": Release(statuses=[forged]),
            "a newer status that is not it": Release(statuses=[{"context": review_gate.CONTEXT, "state": "success", "description": "Review record for x",
                                                                "creator": OWN_BOT}] + Release().status_list),
            "a person's pull request": Release(pulls=[{**Release().pull_list[0], "head": {"sha": "9" * 40, "ref": "edits", "repo": {"full_name": REPO}}}]),
            "not merged": Release(pulls=[{**Release().pull_list[0], "merged_at": None}]),
            "merged elsewhere": Release(pulls=[{**Release().pull_list[0], "base": {"ref": "other"}}]),
            "no pull request (pushed straight)": Release(pulls=[]),
            "a list of commits cut short": Release(compare={"total_commits": 300, "commits": [{"sha": HEAD}]}),
            "no commit found that touched it": Release(touching=()),
        }
        for why, world in cases.items():
            with self.subTest(why=why):
                self.assertFalse(self.accepted(world))


class ACommitAfterAcceptance(unittest.TestCase):
    def test_a_commit_pushed_after_the_check_is_not_the_exact_case(self):
        # Auto-merge waits for the gate's status on the head that merges; the clean record is for the old head.
        world = World()
        world.comments = [clean_record(world)]
        self.assertEqual(gate(world)["state"], "success")
        moved = World(new=OLD + NEW_LESSON + "\n- Another lesson that nobody checked. (#12, #19)\n")
        moved.files = [{"filename": PATH, "status": "modified", "sha": "9" * 40, "patch": "@@\n+more"}]
        moved.comments = [clean_record(world)]                             # the record made for the earlier difference
        self.assertEqual(gate(moved)["state"], "failure")
        newer = World()
        newer.pr = (lambda base: lambda **o: base(**{"head": {"sha": "d" * 40, "ref": "factory/item-5", "repo": {"full_name": REPO}}, **o}))(newer.pr)
        newer.texts["d" * 40] = newer.texts[HEAD]
        newer.comments = [clean_record(world)]                             # the record made for the earlier commit
        self.assertEqual(gate(newer)["state"], "failure")


class TheTrail(unittest.TestCase):
    def test_the_status_report_lists_what_went_in_with_no_person(self):
        self.assertTrue(status.lessons_alone([{"reason": {"code": "review.findings"}, "change": {"commit": HEAD}},
                                              {"reason": {"code": "review.lessons_accepted"}, "change": {"commit": HEAD}}], HEAD))
        self.assertFalse(status.lessons_alone([{"reason": {"code": "review.lessons_accepted"}, "change": {"commit": HEAD}},
                                               {"reason": {"code": "review.pass"}, "change": {"commit": HEAD}}], HEAD))
        self.assertFalse(status.lessons_alone([{"reason": {"code": "review.lessons_accepted"}, "change": {"commit": "e" * 40}}], HEAD))
        base = {"file": PATH, "found": True, "length": 100, "cut": False, "too_long": False, "count": 2, "changed": None, "hopper": "lessons",
                "automatic": True, "merge_when_clean": True, "alone": [{"number": 60, "ended": "2026-12-11T10:00:00Z"}]}
        said = " ".join(" ".join(status.lessons_lines(base, "2026-12-12T00:00:00Z")).split())
        self.assertIn("These went in with no person; each is undone by reverting its merge: #60, merged 2026-12-11, with no person.", said)
        said = " ".join(" ".join(status.lessons_lines({**base, "alone": []}, "2026-12-12T00:00:00Z")).split())
        self.assertIn("merges with no person (lessons.merge_when_clean): none in this report's days.", said)
        self.assertNotIn("no person", " ".join(status.lessons_lines({k: v for k, v in base.items() if k not in ("merge_when_clean", "alone")},
                                                                     "2026-12-12T00:00:00Z")))


if __name__ == "__main__":
    unittest.main()


class TheBuildersRecordStep(unittest.TestCase):
    """The record step asks for auto-merge only with the key, and only for a request from the lessons hopper."""

    def record(self, cfg, issue):
        import subprocess
        import test_builder as bt
        from test_lessons import editing, with_lessons
        asked, old = [], builder.merging
        builder.merging = lambda gh, opener, cfg, made, item, patch, branch, pushed: asked.append((made.get("number"), item, branch))
        import test_lessons_hopper as hop
        try:
            work = with_lessons(bt.repo())
            result = builder.build(hop.Floor(issues=[issue]), bt.ENV, work, cfg, now=bt.NOW, only=issue["number"],
                                   call=bt.model(edit=editing(("write", PATH, OLD + NEW_LESSON + "\n"))))
            subprocess.run(["git", "-C", work, "reset", "-q", "--hard"], check=True)
            builder.record(hop.Floor(issues=[issue]), result, work, cfg, "main", now=bt.NOW, run_gate=lambda: 0,
                           run=lambda c, **k: subprocess.CompletedProcess(c, 0, "", "") if "push" in c else subprocess.run(c, **k))
        finally:
            builder.merging = old
        return asked

    def test_with_the_key_and_the_factorys_own_request_only(self):
        import test_lessons_hopper as hop
        no_go = hop.builder_tests.RULED.replace("builder:\n  go: factory-go\n", "").replace(
            "bin:\n", "  - id: lessons\n    label: lesson\n    lessons: true\nbin:\n") + hop.BLOCK
        on, with_go = config.parse(no_go + "  merge_when_clean: true\n"), config.parse(hop.builder_tests.RULED.replace(
            "bin:\n", "  - id: lessons\n    label: lesson\n    lessons: true\nbin:\n") + hop.BLOCK + "  merge_when_clean: true\n")
        self.assertEqual(self.record(on, hop.own_request()), [(60, 8, "main")])
        self.assertEqual(self.record(config.parse(no_go), hop.own_request()), [])                     # the key off
        self.assertEqual(self.record(with_go, hop.REQUEST), [])          # a person's request given the go-ahead: built, never merged alone


class AutoMergeAnswers(unittest.TestCase):
    def test_only_github_saying_it_is_switched_on_counts(self):
        for answer in ({}, {"data": {}}, {"data": {"enablePullRequestAutoMerge": None}}, None, "yes"):
            with self.subTest(answer=answer):
                world = World()
                world.automerge_answer = answer
                on, said = check.auto_merge(world, World().pr(), config.parse(ON))
                self.assertFalse(on)
                self.assertTrue(said)
        self.assertEqual(check.auto_merge(World(), World().pr(), config.parse(ON)), (True, ""))


class ReleaseRange(unittest.TestCase):
    def test_a_full_page_of_lessons_commits_cannot_be_told_and_holds(self):
        world = Release(touching=[HEAD] + ["6" * 40] * (release.LESSONS_COMMITS - 1))
        self.assertFalse(release.lessons_accepted(world, config.parse(ON), LAST, HEAD, "main"))

    def test_a_commit_before_the_last_release_is_not_asked_about(self):
        world = Release(touching=(HEAD, "7" * 40))                    # the older one is not in the range released
        base = world.get
        world.get = lambda path: [] if path == f"commits/{'7' * 40}/pulls" else base(path)
        self.assertTrue(release.lessons_accepted(world, config.parse(ON), LAST, HEAD, "main"))


class OnlyTheBuildersOwnPush(unittest.TestCase):
    """The reviewer's probe (F166): the same lessons pull request, opened by a writer on a branch named factory/item-5,
    with a clean lessons record, must not pass with no person."""

    def passes(self, world):
        world.comments = [clean_record(world)]
        return gate(world)["state"] == "success"

    def test_the_builders_own_push_passes(self):
        self.assertTrue(self.passes(World()))

    def test_a_writers_push_on_a_branch_of_that_name_does_not(self):
        diff = review_gate.difference(World().files)
        ours = {"context": check.BUILT_CONTEXT, "state": "success", "creator": OWN_BOT, "description": check.BUILT_PREFIX + diff}
        cases = {
            "no word from the builder": {},
            "the word set by a person's token": {HEAD: [{**ours, "creator": {"login": "alice", "type": "User", "id": 7}}]},
            "the word set by another app's bot": {HEAD: [{**ours, "creator": {"login": "github-actions[bot]", "type": "Bot", "id": 99}}]},
            "the word for another difference": {HEAD: [{**ours, "description": check.BUILT_PREFIX + "d" * 64}]},
            "a newer word that is not success": {HEAD: [{**ours, "state": "failure"}, ours]},
            "the word on another commit only": {"e" * 40: [ours]},
        }
        for why, said in cases.items():
            with self.subTest(why=why):
                world = World()
                world.builder_said = said
                self.assertFalse(self.passes(world))

    def test_the_review_step_makes_no_check_for_a_push_the_builder_did_not_vouch_for(self):
        world = TheReviewer().world()
        world.builder_said = {}
        result = reviewer.review(world, 60, TheReviewer.ENV, force=True, ask=lambda p, e, m: reviewer.check_answer(dict(TheReviewer.ANSWER)),
                                 wait=lambda *a: "passed", check=lambda prompt: (_ for _ in ()).throw(AssertionError("asked")))
        self.assertNotIn("lessons_check", result)

    def test_the_builder_vouches_for_exactly_what_it_pushed(self):
        gh = World()
        builder.merging(gh, World(), config.parse(ON), World().pr(), 5, TheBuilder.PATCH, "main", HEAD)
        self.assertEqual(gh.statuses, [(HEAD, "success", check.BUILT_PREFIX + review_gate.difference(gh.files), check.BUILT_CONTEXT)])
        other = World()                                     # the pull request's head is not the commit this job pushed
        builder.merging(other, World(), config.parse(ON), World().pr(), 5, TheBuilder.PATCH, "main", "e" * 40)
        self.assertEqual(other.statuses, [])

    def revise(self, base_vouched, head_moves=False, key=True, fetched_newer=False, pr_head=None):
        import subprocess
        import test_builder as bt
        import test_lessons_hopper as hop
        from test_lessons import editing, with_lessons
        no_go = hop.builder_tests.RULED.replace("builder:\n  go: factory-go\n", "").replace(
            "bin:\n", "  - id: lessons\n    label: lesson\n    lessons: true\nbin:\n") + hop.BLOCK + ("  merge_when_clean: true\n" if key else "")
        cfg = config.parse(no_go)
        work = with_lessons(bt.repo())
        head = subprocess.run(["git", "-C", work, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        word = {"context": check.BUILT_CONTEXT, "state": "success", "creator": OWN_BOT, "description": check.BUILT_PREFIX + "0" * 64}

        class Again(bt.Again):
            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)
                self.statuses, self.now_head = [], None

            def set_status(self, sha, state, description, target_url, context="independent-review"):
                if context != builder.PUSHED_CONTEXT:        # (v0.129.0: the builder's word on every push it makes is not the lessons' word)
                    self.statuses.append((sha, context, description))

            def graphql(self, query, variables):
                return hop.Answers().graphql(query, variables)

            def get(self, path):
                if path == "pulls/60" and self.now_head:
                    return {**super().get(path), "head": {**super().get(path)["head"], "sha": self.now_head}}
                return super().get(path)

            def pages(self, path, limit):
                if path.startswith("pulls/") and "/files" in path:
                    return [{"filename": PATH, "status": "modified", "patch": "@@\n+- y"}]
                if path.startswith("commits/") and path.endswith("/statuses"):
                    return [word] if base_vouched and path.split("/")[1] == head else []
                return super().pages(path, limit)

        gh = Again(bt.built_pr(head=pr_head or head, item=8), failed=["tests"])
        gh.open_issues = [hop.own_request()]
        result = builder.build(gh, bt.ENV, work, cfg, now=bt.NOW, fetch=lambda *a: None, call=bt.model(edit=editing(("write", PATH, "- y\n"))))
        if pr_head:
            return result, None, None
        self.assertEqual(result["action"], "revise")
        subprocess.run(["git", "-C", work, "reset", "-q", "--hard"], check=True)
        if fetched_newer:                      # the record job's fetch brings a commit somebody pushed meanwhile
            with open(f"{work}/other.txt", "w", encoding="utf-8") as f:
                f.write("theirs\n")
            subprocess.run(["git", "-C", work, "add", "-A"], check=True)
            subprocess.run(["git", "-C", work, "commit", "-q", "-m", "theirs"], check=True)
        old, builder.fetch_branch = builder.fetch_branch, lambda work, branch, environ=None, run=None: None

        def run(c, **k):
            if "push" in c:
                gh.now_head = "f" * 40 if head_moves else subprocess.run(["git", "-C", work, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
                return subprocess.CompletedProcess(c, 0, "", "")
            return subprocess.run(c, **k)
        try:
            builder.record(gh, result, work, cfg, "main", now=bt.NOW, run_gate=lambda: 0, run=run)
        finally:
            builder.fetch_branch = old
        return gh.statuses, head, subprocess.run(["git", "-C", work, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()

    def test_a_new_version_on_the_builders_own_push_is_vouched_for(self):
        statuses, head, new_head = self.revise(base_vouched=True)
        (sha, context, description), = statuses
        self.assertEqual((sha, context), (new_head, check.BUILT_CONTEXT))
        self.assertNotEqual(sha, head)

    def test_a_new_version_on_somebody_elses_push_is_not_vouched_for(self):
        statuses, _, _ = self.revise(base_vouched=False)           # the head it built on was not the builder's own push
        self.assertEqual(statuses, [])

    def test_with_the_key_off_no_word_is_written_for_a_new_version(self):
        statuses, _, _ = self.revise(base_vouched=True, key=False)
        self.assertEqual(statuses, [])

    def test_a_fetch_that_brings_another_commit_is_not_vouched_for(self):
        statuses, _, _ = self.revise(base_vouched=True, fetched_newer=True)
        self.assertEqual(statuses, [])

    def test_the_build_step_stops_when_the_fetched_branch_is_not_the_one_to_build_on(self):
        result, _, _ = self.revise(base_vouched=True, pr_head="f" * 40)
        self.assertEqual(result["action"], "skip")
        self.assertIn("moved while it was fetched", result["why"])

    def test_a_head_that_moved_after_the_push_is_not_vouched_for(self):
        statuses, _, _ = self.revise(base_vouched=True, head_moves=True)
        self.assertEqual(statuses, [])


class APersonsNo(unittest.TestCase):
    """The reviewer's probe (F166B): a person's findings on an earlier version, then the builder's new version with a
    clean lessons check. It must wait for a person."""

    def findings(self, login="alice", association="COLLABORATOR", sha="e" * 40, signed=False, user_type="User"):
        body = f"<!-- independent-review sha={sha} verdict=findings -->"
        if signed:
            body += "\n" + review_gate.proof_line(KEY, REPO, 60, sha, "findings")
        return {"id": 800, "created_at": "2026-12-11T07:00:00Z", "user": {"login": login, "type": user_type},
                "author_association": association, "body": body + "\nNo."}

    def test_a_persons_findings_on_an_earlier_version_end_the_exception(self):
        world = World()
        world.comments = [self.findings(), clean_record(world)]
        self.assertEqual(gate(world)["state"], "failure")
        world = World()                                      # the same through the app: a person's send-back is findings
        world.comments = [self.findings(login="alice", association="NONE"), clean_record(world)]      # alice may write
        self.assertEqual(gate(world)["state"], "failure")

    def test_findings_nobody_the_gate_counts_wrote_do_not(self):
        world = World()
        world.comments = [self.findings(login="mallory", association="NONE"), clean_record(world)]    # cannot write
        self.assertEqual(gate(world)["state"], "success")

    def test_the_automatic_reviewers_findings_on_an_earlier_version_do_not_by_themselves(self):
        world = World()
        world.comments = [self.findings(login=BOT, association="NONE", signed=True, user_type="Bot"), clean_record(world)]
        self.assertEqual(gate(world)["state"], "success")
        self.assertFalse(check.said_no([{"author_association": review_gate.AUTOMATIC, "body": self.findings()["body"]}]))
        self.assertTrue(check.said_no([{"author_association": "OWNER", "body": self.findings()["body"]}]))
        self.assertFalse(check.said_no([{"author_association": "OWNER", "body": self.findings()["body"].replace("findings", "pass", 1)}]))


class F166Remarks(unittest.TestCase):
    def test_only_into_the_default_branch(self):
        world = World()
        world.pr = (lambda base: lambda **o: base(**{"base": {"ref": "release-2", "sha": OLD_SHA, "repo": {"default_branch": "main"}}, **o}))(world.pr)
        world.comments = [clean_record(world)]
        self.assertEqual(gate(world)["state"], "failure")

    def test_a_request_closed_meanwhile_holds(self):
        world = World(issue=request_issue(state="closed"))
        world.comments = [clean_record(world)]
        self.assertEqual(gate(world)["state"], "failure")

    def test_the_exception_stands_even_where_passes_lacks_high(self):
        self.assertNotIn("high", config.parse(ON)["review"]["automatic"]["passes"])
        world = World()
        world.comments = [clean_record(world)]
        self.assertEqual(gate(world)["state"], "success")

    def test_only_the_bare_exact_object_is_clean(self):
        clean = json.dumps({"verdict": "clean", "reason": "Plain."})
        self.assertEqual(check.read_verdict(clean)[0], check.CLEAN)
        self.assertEqual(check.read_verdict("  " + clean + "\n")[0], check.CLEAN)
        for reply in ("```json\n" + clean + "\n```", "```\n" + clean + "\n```", "Here it is: " + clean, clean + " Done.",
                      "`" + clean + "`", "[" + clean + "]"):
            with self.subTest(reply=reply[:30]):
                self.assertEqual(check.read_verdict(reply)[0], check.HELD)
