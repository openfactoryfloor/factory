"""The builder: what it may pick up, what a built change may carry, and what the job that can write does with it."""
import json
import pathlib
import subprocess
import tempfile
import unittest
import urllib.error
import io

from factory import builder, config, reviewer
import made_up_http as httperror
from test_hoppers import ALICE, MALLORY, RULED, Ruled, issue
from test_events import pull
from test_status import NOW

ENV = {"CLAUDE_CODE_OAUTH_TOKEN": "sk-secret-credential", "PATH": ""}
CFG = config.parse(RULED)
FORM = {"built": True, "title": "Fix refund totals", "summary": ["Refunds are now taken off the total."], "untested": "The tests were not run.", "why_not": ""}


class Site(Ruled):
    """A shop that keeps what is written, answers for single issues, and may already hold an item's branch."""

    def __init__(self, *a, branches=(), **kw):
        super().__init__(*a, **kw)
        self.branches, self.wrote = set(branches), []

    def get(self, path):
        if path.startswith("git/ref/heads/"):
            if path.split("heads/")[1].replace("%2F", "/") in self.branches:
                return {"ref": path}
            raise httperror.HTTPError("u", 404, "gone", {}, io.BytesIO(b""))
        if path.startswith("issues/") and path.split("/")[1].isdigit():
            found = next(i for i in self.open_issues if i["number"] == int(path.split("/")[1]))
            return {"state": "open", **found}                # (GitHub always gives an issue's state)
        if path.startswith("pulls?state=open&head="):
            ref = path.split("head=", 1)[1].split("&", 1)[0].split(":", 1)[1]
            return [p for p in self.prs.values() if (p.get("head") or {}).get("ref") == ref]
        if path == "":
            return {"default_branch": "main"}
        return super().get(path)

    def pages(self, path, limit):
        return list(self.prs.values()) if path.startswith("pulls?state=open") else super().pages(path, limit)

    def _request(self, method, path, body=None):
        self.wrote.append((method, path, body))
        return json.dumps({"number": 60}).encode()


def repo():
    """A small real repository to build in."""
    work = tempfile.mkdtemp()
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.test"], ["config", "user.name", "T"]):
        subprocess.run(["git", "-C", work, *args], check=True)
    (pathlib.Path(work) / "till.py").write_text("total = 1\n")
    subprocess.run(["git", "-C", work, "add", "-A"], check=True)
    subprocess.run(["git", "-C", work, "commit", "-q", "-m", "start"], check=True)
    return work


def model(form=FORM, edit=lambda work: (pathlib.Path(work) / "till.py").write_text("total = 2\n")):
    def call(prompt, environ, model, system=None, ask=None, seconds=0, work=None):
        call.prompt = prompt
        if isinstance(form, Exception):
            raise form
        edit(work)
        return json.dumps(form)
    return call


BUG = issue(3, "Refund totals are wrong", ["bug"], body="Take refunds off the total.", user=ALICE)


class Pick(unittest.TestCase):
    def test_the_oldest_item_the_rule_lets_start_and_nothing_while_one_is_in_progress(self):
        gh = Site(issues=[BUG, issue(2, labels=["bug"], created="2026-01-01T12:00:00Z", user=MALLORY), issue(4, labels=["enhancement"], user=ALICE)])
        self.assertEqual(builder.pick(gh, CFG, NOW)["item"]["number"], 3)
        self.assertIn("may not be started", builder.pick(gh, CFG, NOW, 2)["why"])           # a stranger's, even when asked for by number
        self.assertIn("may not be started", builder.pick(gh, CFG, NOW, 4)["why"])           # its hopper waits for a person
        busy = Site(prs=[{**pull(50), "created_at": "2026-01-16T11:30:00Z", "head": {"sha": "a" * 40, "ref": "factory/item-9", "repo": {"full_name": "example/shop"}}}],
                    issues=[BUG, issue(9, labels=["bug"], user=ALICE)])                        # (opened half an hour ago: machines are at it)
        self.assertIn("in progress already", builder.pick(busy, CFG, NOW)["why"])
        self.assertIn("names no hopper", builder.pick(gh, config.parse(RULED.split("hoppers:")[0]), NOW)["why"])


class Build(unittest.TestCase):
    def test_the_models_edits_come_back_as_a_patch_with_its_form(self):
        work, call = repo(), model()
        result = builder.build(Site(issues=[BUG]), ENV, work, CFG, now=NOW, call=call)
        self.assertEqual((result["action"], result["item"], result["title"]), ("build", 3, "Fix refund totals"))
        self.assertIn("+total = 2", result["patch"])
        self.assertIn("Take refunds off the total.", call.prompt)

    def test_what_cannot_be_used_goes_to_the_bin_with_a_fixed_reason(self):
        def write(name, text="x\n"):
            def edit(work):
                path = pathlib.Path(work) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            return edit
        cases = [(model(edit=lambda w: None), "nothing"), (model(edit=write(".github/workflows/x.yml")), "off-limits"), (model(edit=write("factory.yml")), "off-limits"),
                 (model(edit=write("big.txt", "x" * (builder.MAX_PATCH + 1))), "too-large"),
                 (model(edit=lambda w: (pathlib.Path(w) / "pic.bin").write_bytes(bytes(range(256)) * 4)), "not-text"),
                 (model(edit=lambda w: (pathlib.Path(w) / "link").symlink_to("/etc/passwd")), "not-text"),
                 (model({**FORM, "built": False, "why_not": "Too vague."}), "declined")]
        for call, kind in cases:
            result = builder.build(Site(issues=[BUG]), ENV, repo(), CFG, now=NOW, call=call)
            self.assertEqual((result["action"], result["kind"]), ("bin", kind))
        self.assertEqual(builder.build(Site(issues=[BUG], branches=["factory/item-3"]), ENV, repo(), CFG, now=NOW, call=model())["kind"], "tried")

    def test_a_long_request_is_given_to_the_model_whole(self):
        long = "Take refunds off the total, line by line. " * 1400                  # about 59,000 characters
        self.assertLess(len(long), builder.TEXT)
        call = model()
        result = builder.build(Site(issues=[issue(3, "Refund totals", ["bug"], body=long, user=ALICE)]), ENV, repo(), CFG, now=NOW, call=call)
        self.assertEqual(result["action"], "build")
        self.assertIn(long, call.prompt)                                    # every character, inside the fence

    def test_a_request_the_door_cut_before_it_wrote_a_hidden_line_is_still_not_built(self):
        from factory import hoppers
        head = hoppers.DOOR + "\n<!-- factory-request 0 -->\nThis request came in through the request door.\n\n> `words`\n"
        for old in ("> `(the rest was cut: a request shows at most 200 rows)`", "> `(the rest was too long to show here)`"):
            with self.subTest(old=old):
                self.assertTrue(builder.too_long({"body": head + old + "\n"}))
                self.assertTrue(builder.too_long({"body": (head + old).replace("\n", "\r\n")}))
                self.assertFalse(builder.too_long({"body": "Not through the door.\n" + old}))      # only in a door issue
                self.assertFalse(builder.too_long({"body": head + "> `see " + old[3:] + " here`"}))    # only as a whole line

    def test_a_request_longer_than_the_builder_reads_or_cut_short_at_the_door_is_not_built(self):
        from factory import hoppers, intake
        cut = intake.issue_body("example-form", "\n".join(f"line {n}" for n in range(intake.ROWS + 5)))
        self.assertIn(hoppers.DOOR_CUT, cut)
        too_long = intake.issue_body("example-form", ("@#" * 140 + "\n") * 400)
        self.assertIn("the rest was too long to show here", too_long)
        for body in ("x" * (builder.TEXT + 1), cut, too_long):
            call = model()
            result = builder.build(Site(issues=[issue(3, "Refund totals", ["bug", "factory-go"], body=body, user=ALICE)]), ENV, repo(), CFG, now=NOW, call=call)
            with self.subTest(body=body[:40]):
                self.assertEqual((result["action"], result["kind"]), ("bin", "too-long"))
                self.assertFalse(hasattr(call, "prompt"))                   # the model was never asked
        self.assertIn("longer than the builder reads whole", builder.why("too-long", CFG))
        typed = builder.build(Site(issues=[issue(3, "Refund totals", ["bug"], body="I copied " + hoppers.DOOR_CUT + " into my words.", user=ALICE)]),
                              ENV, repo(), CFG, now=NOW, call=model())
        self.assertEqual(typed["action"], "build")                          # (the door's words count only in the door's own issue)

    def test_a_build_spent_for_nothing_goes_to_the_bin_and_only_one_that_cost_nothing_is_tried_again(self):
        # Out of steps or time, no form at the end, a result carrying the credential: a build was spent.
        for call in (model(reviewer.ReviewerError("The model did not answer in time")), model("not a form"), model({**FORM, "title": "sk-secret-credential"})):
            result = builder.build(Site(issues=[BUG]), ENV, repo(), CFG, now=NOW, call=call)
            self.assertEqual((result["action"], result["kind"]), ("bin", "unfinished"))
        for call in (model(reviewer.NotAsked("The model call failed (status 529)")), model(reviewer.CredentialRefused("refused"))):
            result = builder.build(Site(issues=[BUG]), ENV, repo(), CFG, now=NOW, call=call)
            self.assertEqual((result["action"], result["warn"]), ("skip", True))

    def test_a_sentence_before_the_form_is_allowed_and_the_result_must_fit_the_hand_over(self):
        def chatty(prompt, environ, model, system=None, ask=None, seconds=0, work=None):
            (pathlib.Path(work) / "till.py").write_text("total = 2\n")
            return "All done. Here is the form:\n" + json.dumps(FORM) + "\n"
        self.assertEqual(builder.build(Site(issues=[BUG]), ENV, repo(), CFG, now=NOW, call=chatty)["action"], "build")
        self.assertTrue(builder.read_form("Done.\n{\n  \"built\": true,\n  \"title\": \"x\"\n}\n")["built"])       # set out over lines
        wide = model(edit=lambda w: (pathlib.Path(w) / "t.txt").write_text("\u00e9" * 40_000))      # each becomes six characters as JSON
        self.assertEqual(builder.build(Site(issues=[BUG]), ENV, repo(), CFG, now=NOW, call=wide)["kind"], "too-large")
        self.assertLess(builder.MAX_RESULT, 131_072)
        self.assertEqual(builder.build(Site(issues=[BUG]), {"PATH": ""}, repo(), CFG, now=NOW, call=model())["action"], "skip")       # no credential
        self.assertEqual(builder.build(Site(issues=[]), ENV, repo(), CFG, now=NOW, call=model())["action"], "skip")


class Record(unittest.TestCase):
    def built(self):
        return builder.build(Site(issues=[BUG]), ENV, repo(), CFG, now=NOW, call=model())

    def record(self, result, gh=None, work=None, **kw):
        gh, work = gh or Site(issues=[BUG]), work or repo()
        pushed = []

        def run(command, **more):
            if "push" in command:
                pushed.append(command[-1])
                return subprocess.CompletedProcess(command, 0, "", "")
            return subprocess.run(command, **more)
        said = builder.record(gh, result, work, CFG, "main", now=NOW, run=run, run_gate=lambda: 0, **kw)
        return said, gh, pushed, work

    def test_a_built_change_becomes_a_branch_a_pull_request_and_started_checks(self):
        said, gh, pushed, work = self.record(self.built(), start=["tests.yml"], start_with_pr=["factory-reviewer.yml"])
        self.assertEqual((said, pushed), ("Built #3 as pull request #60.", ["HEAD:refs/heads/factory/item-3"]))
        (_, path, made), tests, review = gh.wrote
        self.assertEqual((path, made["head"], made["base"], made["title"]), ("pulls", "factory/item-3", "main", "Fix refund totals"))
        self.assertTrue(made["body"].startswith("Fixes #3\n"))
        self.assertIn("> `Refunds are now taken off the total.`", made["body"])
        self.assertEqual(tests[1:], ("actions/workflows/tests.yml/dispatches", {"ref": "factory/item-3"}))
        self.assertEqual(review[1:], ("actions/workflows/factory-reviewer.yml/dispatches", {"ref": "main", "inputs": {"pr": "60"}}))
        log = subprocess.run(["git", "-C", work, "log", "-1", "--format=%an|%s"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(log, "github-actions[bot]|Fix refund totals")

    def test_with_an_account_of_its_own_the_pull_request_is_opened_by_it_and_nothing_is_started_here(self):
        own = Site(issues=[BUG])
        said, gh, pushed, _ = self.record(self.built(), start=["tests.yml"], start_with_pr=["factory-reviewer.yml"], opener=own)
        self.assertEqual((said, pushed), ("Built #3 as pull request #60.", ["HEAD:refs/heads/factory/item-3"]))
        self.assertEqual(([w[1] for w in own.wrote], gh.wrote), (["pulls"], []))

    def test_a_request_closed_after_the_rule_was_asked_gets_nothing_pushed_or_opened(self):
        """Request office, step 1: a request cancelled at the door while it was being built. The record job asks the
        rule, then looks at the issue again just before it pushes, and once more after it opens the pull request."""
        from unittest import mock
        result = self.built()
        with mock.patch.object(builder, "closed", lambda gh, number: True):
            said, gh, pushed, _ = self.record(result)
        self.assertIn("was closed while it was being built: nothing recorded", said)
        self.assertEqual((gh.wrote, pushed), ([], []))
        answers = iter([False, True])                        # open just before the push, closed once the pull request is opened
        with mock.patch.object(builder, "closed", lambda gh, number: next(answers)):
            said, gh, pushed, _ = self.record(self.built())
        self.assertIn("was closed again", said)
        self.assertEqual(pushed, ["HEAD:refs/heads/factory/item-3"])
        self.assertEqual([w[:2] for w in gh.wrote], [("POST", "pulls"), ("PATCH", "pulls/60")])
        self.assertEqual(gh.wrote[1][2], {"state": "closed"})

    def test_an_issue_read_with_no_state_is_not_known_and_nothing_is_pushed(self):
        gh = Site(issues=[BUG])
        gh.get = (lambda real: lambda path: {"message": "Not Found"} if path == "issues/3" else real(path))(gh.get)
        self.assertIsNone(builder.closed(gh, 3))
        said, gh2, pushed, _ = self.record(self.built(), gh)
        self.assertIn("could not be read just before anything was pushed", said)
        self.assertEqual(pushed, [])

    def test_an_issue_that_cannot_be_read_just_before_the_push_is_not_called_cancelled_and_nothing_is_pushed(self):
        from unittest import mock
        with mock.patch.object(builder, "closed", lambda gh, number: None):
            said, gh, pushed, _ = self.record(self.built())
        self.assertIn("could not be read just before anything was pushed", said)
        self.assertNotIn("was closed", said)
        self.assertEqual((gh.wrote, pushed), ([], []))

    def test_unknown_once_the_pull_request_is_opened_is_read_again_and_then_taken_as_unsafe(self):
        from unittest import mock
        answers = iter([False, None, False])                 # open before the push; then not to be read once, then open
        with mock.patch.object(builder, "closed", lambda gh, number: next(answers)):
            said, gh, pushed, _ = self.record(self.built(), start=["tests.yml"])
        self.assertEqual(said, "Built #3 as pull request #60.")                       # read again: open, so on as usual
        self.assertIn(("POST", "actions/workflows/tests.yml/dispatches"), [w[:2] for w in gh.wrote])

        answers = iter([False, None, None, None])           # never read again: closed for now, nothing merged or started
        with mock.patch.object(builder, "closed", lambda gh, number: next(answers)):
            said, gh, pushed, _ = self.record(self.built(), start=["tests.yml"], start_with_pr=["factory-reviewer.yml"])
        self.assertIn("marked for a person, nothing started", said)
        self.assertEqual(pushed, ["HEAD:refs/heads/factory/item-3"])
        writes = [w[:2] for w in gh.wrote]                                                # opened, labelled, said: nothing started, never closed
        self.assertEqual(writes, [("POST", "pulls"), ("POST", "issues/60/labels"), ("POST", "issues/60/comments")])
        self.assertEqual(gh.wrote[1][2], {"labels": ["factory-bin"]})
        self.assertIn("take the label off to let it go on, or close it", gh.wrote[2][2]["body"])
        self.assertIn("checks were never started: a person letting it go on starts them too", gh.wrote[2][2]["body"])

    def test_a_built_change_whose_request_was_closed_is_not_taken_up_again(self):
        from unittest import mock
        with mock.patch.object(builder, "closed", lambda gh, number: True):
            self.assertIsNone(builder.to_revise(Again(built_pr(), failed=["tests"]), CFG))

    def test_the_rule_is_asked_again_by_the_job_that_can_write(self):
        # The result names an item the builder may not start: a stranger's, or one that has been closed or binned since.
        for gh in (Site(issues=[{**BUG, "user": MALLORY}]), Site(issues=[]), Site(issues=[{**BUG, "labels": [{"name": "bug"}, {"name": "factory-bin"}]}])):
            said, gh, pushed, _ = self.record(self.built(), gh)
            self.assertIn("nothing recorded", said)
            self.assertEqual((gh.wrote, pushed), ([], []))

    def test_a_patch_is_checked_again_and_one_that_no_longer_fits_is_left_for_the_next_run(self):
        sneaky = {**self.built(), "patch": "diff --git a/.github/x.yml b/.github/x.yml\nnew file mode 100644\n--- /dev/null\n+++ b/.github/x.yml\n@@ -0,0 +1 @@\n+x\n"}
        said, gh, pushed, _ = self.record(sneaky)
        self.assertIn("in the bin", said)
        self.assertEqual(([w[1] for w in gh.wrote], pushed), (["issues/3/labels", "issues/3/comments"], []))
        moved = repo()
        (pathlib.Path(moved) / "till.py").write_text("total = 5\n")
        subprocess.run(["git", "-C", moved, "commit", "-qam", "moved"], check=True)
        said, gh, pushed, _ = self.record(self.built(), work=moved)
        self.assertIn("no longer fits", said)
        self.assertEqual((gh.wrote, pushed), ([], []))

    def test_an_item_that_could_not_be_built_gets_the_bins_label_and_the_reason(self):
        said, gh, _, _ = self.record({"action": "bin", "item": 3, "kind": "declined", "said": "Too `vague` <!-- x -->"})
        (_, p1, labels), (_, p2, comment) = gh.wrote
        self.assertEqual((p1, labels, p2), ("issues/3/labels", {"labels": ["factory-bin"]}, "issues/3/comments"))
        self.assertIn("the builder judged it could not build this as asked", comment["body"])
        self.assertIn("> `Too 'vague' <! -- x -- >`", comment["body"])

    def test_a_pull_request_github_refuses_leaves_no_branch_and_a_check_that_cannot_start_is_said(self):
        class Refusing(Site):
            def _request(self, method, path, body=None):
                if (method, path) == ("POST", "pulls") or "nothing.yml" in path:
                    raise httperror.HTTPError("u", 403, "no", {}, io.BytesIO(b""))
                return super()._request(method, path, body)
        with self.assertRaises(builder.BuilderError) as stopped:
            self.record(self.built(), Refusing(issues=[BUG]))
        self.assertIn("Allow GitHub Actions to create", str(stopped.exception))

        class Halfway(Site):
            def _request(self, method, path, body=None):
                if "nothing.yml" in path:
                    raise httperror.HTTPError("u", 404, "no", {}, io.BytesIO(b""))
                return super()._request(method, path, body)
        gh = Halfway(issues=[BUG])
        with self.assertRaises(builder.BuilderError) as stopped:
            self.record(self.built(), gh, start=["nothing.yml", "tests.yml"])
        self.assertIn("as pull request #60, but could not start nothing.yml", str(stopped.exception))
        self.assertEqual([w[1] for w in gh.wrote], ["pulls", "actions/workflows/tests.yml/dispatches"])     # the rest still started

    def test_a_result_that_cannot_be_read_writes_nothing(self):
        for bad in (None, {"action": "build", "item": 3}, {"action": "bin", "item": 3, "kind": "because", "said": ""}, {"action": "build", "item": "3", "patch": "x", "title": "", "untested": "", "summary": []}):
            with self.assertRaises(reviewer.ReviewerError):
                builder.record(Site(issues=[BUG]), bad, "/nowhere", CFG, "main", now=NOW)
        self.assertEqual(builder.record(Site(issues=[BUG]), {"action": "skip"}, "/nowhere", CFG, "main"), "Nothing to record.")

    def test_workflows_to_start_are_named_by_file(self):
        self.assertEqual(builder.workflows("tests.yml, lint.yaml"), ["tests.yml", "lint.yaml"])
        with self.assertRaises(builder.BuilderError):
            builder.workflows("../../dispatches")


def built_pr(number=60, item=3, head="b" * 40, commits=1, labels=()):
    return {**pull(number), "head": {"sha": head, "ref": f"factory/item-{item}", "repo": {"full_name": "example/shop"}}, "commits": commits,
            "labels": [{"name": n} for n in labels], "user": {"login": "github-actions[bot]", "type": "Bot"}}


FOUND = "<!-- independent-review sha=%s verdict=findings -->\n**In short**\n- Refunds are counted twice.\n" % ("b" * 40)


class Again(Site):
    """A shop with one built change open, which the tests failed or a review sent back."""

    def __init__(self, pr, failed=(), record=None, **kw):
        super().__init__(prs=[pr], issues=[BUG], **kw)
        self.failed = failed
        self.comments = {pr["number"]: [{"id": 1, "body": record, "created_at": "2026-01-15T14:00:00Z", "author_association": "OWNER",
                                         "user": ALICE}] if record else []}

    def get(self, path):
        if path.startswith("pulls/"):
            return self.prs[int(path.split("/")[1])]
        if "/check-runs" in path:
            return {"check_runs": [{"name": "tests", "status": "completed", "conclusion": "failure" if "tests" in self.failed else "success",
                                    "check_suite": {"id": 1}, "started_at": "2026-01-15T13:00:00Z", "id": 1}]}
        if path.endswith("/status?per_page=100"):
            return {"statuses": []}
        if path.startswith("commits/"):
            return {"commit": {"committer": {"date": "2026-01-15T12:00:00Z"}}}
        return super().get(path)

    def pages(self, path, limit):
        if path.startswith("issues/") and path.endswith("/comments"):
            return self.comments.get(int(path.split("/")[1]), [])
        return super().pages(path, limit)


class TakenUpAgain(unittest.TestCase):
    def build(self, gh, call=None, **kw):
        fetched = []
        result = builder.build(gh, ENV, repo(), CFG, now=NOW, call=call or model(), fetch=lambda work, branch, environ: fetched.append(branch), **kw)
        return result, fetched

    def test_a_built_change_sent_back_is_taken_up_before_anything_new_is_started(self):
        for gh, told in ((Again(built_pr(), failed=["tests"]), "These required checks FAILED on your change: tests"),
                         (Again(built_pr(), record=FOUND), "Refunds are counted twice.")):
            call = model()
            result, fetched = self.build(gh, call)
            self.assertEqual((result["action"], result["pr"], result["item"], result["base"]), ("revise", 60, 3, "b" * 40))
            self.assertEqual(fetched, ["factory/item-3"])
            self.assertIn("YOU HAVE BUILT THIS BEFORE", call.prompt)
            self.assertIn(told, call.prompt)
            self.assertIn("Take refunds off the total.", call.prompt)          # the request itself, again

    def test_one_that_passed_is_waiting_or_has_had_its_tries_is_left_alone(self):
        recent = {"created_at": "2026-01-16T11:30:00Z"}
        for gh, why in ((Again({**built_pr(), **recent}), "in progress already"),                   # opened just now, nothing wrong: in progress
                        (Again({**built_pr(commits=3), **recent}, failed=["tests"]), "nothing waiting may be started"),   # its tests failed on its last version: the bin
                        (Again(built_pr(labels=["factory-bin"]), failed=["tests"]), "nothing waiting may be started"),   # marked as stuck
                        (Again({**built_pr(), "draft": True}, failed=["tests"]), "nothing waiting may be started")):
            result, fetched = self.build(gh)
            self.assertEqual((result["action"], fetched), ("skip", []))
            # Still its item's change, so nothing new is built for #3. Each case gives its one reason: one being worked on
            # holds `at_once`; one in the bin, or at its limit (in the bin by the bin's own rule), does not, and #3 is still
            # being built, so nothing waiting may start; a draft waits on a person, so it holds no slot either.
            self.assertIn(why, result["why"])

    def test_a_change_taken_up_again_whose_request_is_too_long_is_marked_for_a_person_not_rebuilt(self):
        gh = Again(built_pr(), failed=["tests"])
        gh.open_issues = [{**BUG, "body": "x" * (builder.TEXT + 1)}]
        call = model()
        result, fetched = self.build(gh, call)
        self.assertEqual((result["action"], result["pr"], result["kind"]), ("stuck", 60, "too-long"))
        self.assertFalse(hasattr(call, "prompt"))                          # the model was never asked

    def test_a_try_that_comes_to_nothing_marks_the_change_for_a_person_and_is_not_repeated(self):
        result, _ = self.build(Again(built_pr(), failed=["tests"]), model({**FORM, "built": False, "why_not": "I cannot see why it fails."}))
        self.assertEqual((result["action"], result["pr"], result["kind"]), ("stuck", 60, "declined"))
        result, _ = self.build(Again(built_pr(), failed=["tests"]), model(reviewer.ReviewerError("The model did not answer in time")))
        self.assertEqual((result["action"], result["kind"]), ("stuck", "unfinished"))
        gh = Again(built_pr(), failed=["tests"])
        said = builder.record(gh, {"action": "stuck", "pr": 60, "item": 3, "kind": "declined", "said": "I cannot see why."}, "/nowhere", CFG, "main", now=NOW)
        self.assertIn("marked for a person", said)
        (_, p1, labels), (_, p2, comment) = gh.wrote
        self.assertEqual((p1, labels, p2), ("issues/60/labels", {"labels": ["factory-bin"]}, "issues/60/comments"))
        self.assertIn("> `I cannot see why.`", comment["body"])

    def test_the_new_version_is_pushed_onto_the_same_branch_and_said_on_the_pull_request(self):
        work = repo()
        head = subprocess.run(["git", "-C", work, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        gh = Again(built_pr(head=head), failed=["tests"])
        result = builder.build(gh, ENV, work, CFG, now=NOW, call=model(), fetch=lambda *a: None)
        subprocess.run(["git", "-C", work, "reset", "-q", "--hard"], check=True)          # the record job starts from a clean checkout
        pushed, old = [], builder.fetch_branch
        builder.fetch_branch = lambda work, branch, environ=None, run=None: None

        def run(command, **more):
            if "push" in command:
                pushed.append(command[-1])
                return subprocess.CompletedProcess(command, 0, "", "")
            return subprocess.run(command, **more)
        try:
            said = builder.record(gh, result, work, CFG, "main", now=NOW, run=run, run_gate=lambda: 0, start=["tests.yml"], start_with_pr=["factory-reviewer.yml"])
        finally:
            builder.fetch_branch = old
        self.assertEqual((said, pushed), ("Pushed a new version of pull request #60.", ["HEAD:refs/heads/factory/item-3"]))
        self.assertEqual([w[1] for w in gh.wrote], ["issues/60/comments", "actions/workflows/tests.yml/dispatches", "actions/workflows/factory-reviewer.yml/dispatches"])
        self.assertIn("took this up again", gh.wrote[0][2]["body"])
        # A change that moved on meanwhile gets nothing.
        moved = Again(built_pr(head="c" * 40), failed=["tests"])
        self.assertIn("moved on", builder.record(moved, result, work, CFG, "main", now=NOW, run=run, run_gate=lambda: 0))
        self.assertEqual(moved.wrote, [])

    def test_an_item_asked_for_by_number_is_built_whatever_is_sent_back(self):
        gh = Again(built_pr(item=9), failed=["tests"])
        result, fetched = self.build(gh, only=3)
        self.assertEqual(fetched, [])


class TheBreakerInTheBuilder(unittest.TestCase):
    """The builder asks `at_once` and the breaker through the report's own reading of its changes (status.as_open)."""

    def test_no_new_item_while_stuck_most_are_in_the_bin_but_a_send_back_is_still_taken_up(self):
        from unittest import mock
        from factory import status
        stopped = {"at_once": 1, "in_progress": [], "waiting": [], "stuck": list(range(4, 14)), "stuck_most": 3, "stuck_most_project": 10, "stopped": True,
                   "waiting_most": 5, "held": {}, "next": None, "used": True}
        real = builder.hoppers.gather
        with mock.patch.object(builder.hoppers, "gather", lambda *a, **k: {**real(*a, **k), "builder": stopped}):
            picked = builder.pick(Site(issues=[BUG]), CFG, NOW)
            self.assertIn("no new item is started for anybody: 10 of the builder's items are in the bin across the project", picked["why"])
            result = builder.build(Again(built_pr(), failed=["tests"]), ENV, repo(), CFG, now=NOW, call=model(), fetch=lambda *a: None)
            self.assertEqual(result["action"], "revise")                  # revisions go on
        seen, as_open = [], status.as_open

        def counted(pr, own, repo):
            seen.append(pr["number"])
            return as_open(pr, own, repo)
        with mock.patch.object(status, "as_open", counted):
            builder.pick(Again(built_pr()), CFG, NOW)
        self.assertEqual(seen, [60])                                      # its built change read as the report reads it


class ChecksMustBeReadable(unittest.TestCase):
    def test_a_refused_read_of_a_built_changes_checks_is_an_error_never_no_result(self):
        gh = Again(built_pr())
        real = gh.get

        def refused(path):
            if "/check-runs" in path:
                raise httperror.HTTPError(path, 403, "Resource not accessible by integration", {}, io.BytesIO(b""))
            return real(path)
        gh.get = refused
        with self.assertRaises(builder.BuilderError) as said:
            builder.pick(gh, CFG, NOW)
        self.assertIn("checks: read", str(said.exception))

    def test_a_finished_build_is_recorded_though_the_counts_moved_while_it_ran(self):
        """The record step asks only what concerns the item: at_once, the breaker and the waiting brake were met when
        the build began, and a change that came meanwhile does not throw the paid-for build away."""
        from unittest import mock
        result = builder.build(Site(issues=[BUG]), ENV, repo(), CFG, now=NOW, call=model())
        self.assertEqual(result["action"], "build")
        for moved in ({"stopped": True, "stuck": list(range(4, 14))}, {"in_progress": [61]}):
            with self.subTest(moved=list(moved)):
                real = builder.hoppers.gather
                with mock.patch.object(builder.hoppers, "gather", lambda *a, **k: (lambda f: {**f, "builder": {**f["builder"], **moved}})(real(*a, **k))):
                    self.assertIn("no new item is started" if "in_progress" not in moved else "in progress already", builder.pick(Site(issues=[BUG]), CFG, NOW)["why"])
                    said, gh, pushed, _ = Record.record(self, result)
                self.assertEqual(said, "Built #3 as pull request #60.")
                declined = builder.record(Site(issues=[BUG]), {"action": "bin", "item": 3, "kind": "declined", "said": ""}, "/nowhere", CFG, "main", now=NOW)
                self.assertIn("is in the bin", declined)                       # a declined item is binned, not left

    def test_a_finished_build_is_recorded_though_its_requesters_waiting_brake_moved_while_it_ran(self):
        from unittest import mock
        result = builder.build(Site(issues=[BUG]), ENV, repo(), CFG, now=NOW, call=model())
        self.assertEqual(result["action"], "build")
        held = {"held": {"alice": {"why": "waiting", "changes": list(range(61, 67))}}}               # alice: six changes came to wait on a person meanwhile
        real = builder.hoppers.gather
        with mock.patch.object(builder.hoppers, "gather", lambda *a, **k: (lambda f: {**f, "builder": {**f["builder"], **held}})(real(*a, **k))):
            self.assertIn("wait on a person", builder.pick(Site(issues=[BUG]), CFG, NOW, only=3)["why"])     # a new start of it is refused
            said, gh, pushed, _ = Record.record(self, result)
        self.assertEqual(said, "Built #3 as pull request #60.")                                          # but the paid-for build is kept

    def test_both_jobs_of_the_builder_may_read_checks(self):
        import yaml
        root = pathlib.Path(__file__).resolve().parent.parent
        for name in ("builder.yml", "builder-with-identity.yml", "builder-with-pass.yml"):
            jobs = yaml.safe_load((root / ".github/workflows" / name).read_text())["jobs"]
            for job in ("build", "record"):
                with self.subTest(workflow=name, job=job):
                    self.assertEqual(jobs[job]["permissions"].get("checks"), "read")
        for name in ("factory-builder.yml", "factory-builder-with-pass.yml"):
            with self.subTest(starter=name):
                self.assertEqual(yaml.safe_load((root / "starter" / name).read_text())["jobs"]["build"]["permissions"].get("checks"), "read")

class StartedForASendBack(unittest.TestCase):
    """A run started for one item that is being built already (by the reviewer after it sent the change back, or by
    hand): it revises its own pull request, and only when every condition for that holds; otherwise nothing."""

    def build(self, gh, only=3):
        fetched = []
        result = builder.build(gh, ENV, repo(), CFG, now=NOW, call=model(), only=only, fetch=lambda work, branch, environ: fetched.append(branch))
        return result, fetched

    def test_a_named_item_being_built_revises_its_own_pull_request(self):
        result, fetched = self.build(Again(built_pr(), failed=["tests"]))
        self.assertEqual((result["action"], result["pr"], result["item"]), ("revise", 60, 3))
        self.assertEqual(fetched, ["factory/item-3"])

    def test_otherwise_nothing(self):
        cases = {
            "a draft": Again({**built_pr(), "draft": True}, failed=["tests"]),
            "in the bin": Again(built_pr(labels=("factory-bin",)), failed=["tests"]),
            "not sent back on its present head": Again(built_pr()),
            "at the cap": Again(built_pr(commits=3), failed=["tests"]),
            "its issue closed": Again(built_pr(), failed=["tests"]),
            "into another branch": Again({**built_pr(), "base": {"ref": "release"}}, failed=["tests"]),
        }
        cases["its issue closed"].open_issues = [{**BUG, "state": "closed"}]
        for name, gh in cases.items():
            with self.subTest(name):
                result, fetched = self.build(gh)
                self.assertEqual((result["action"], fetched), ("skip", []))
                self.assertIn("being built already", result["why"])
        two = Again(built_pr(), failed=["tests"])
        two.prs[61] = {**built_pr(61), "number": 61}                    # two open from its branch: which is unclear, so nothing
        self.assertEqual(self.build(two)[0]["action"], "skip")

    def test_the_lower_cap_a_requests_key_allows_holds_here_too(self):
        from factory import hoppers
        door = lambda n: issue(3, "Refund totals are wrong", ["bug", "factory-go"], body="\n".join([hoppers.DOOR, hoppers.builds_line(n), "> `x`"]), user=ALICE)  # noqa: E731
        gh = Again(built_pr(commits=1), failed=["tests"])
        gh.open_issues = [door(1)]
        result, fetched = self.build(gh)
        self.assertEqual((result["action"], result.get("capped"), fetched), ("skip", [60], []))      # marked for a person, not revised
        gh = Again(built_pr(commits=1), failed=["tests"])
        gh.open_issues = [door(2)]
        self.assertEqual(self.build(gh)[0]["action"], "revise")

    def test_it_never_picks_up_a_different_change(self):
        gh = Again(built_pr(item=9), failed=["tests"])                  # a different item's change was sent back
        result, fetched = self.build(gh, only=3)
        self.assertNotEqual(result.get("pr"), 60)
        self.assertEqual(fetched, [])


class Wire:
    """The made-up GitHub on the other end of a real `review_gate.GitHub`: every call goes through the factory's own
    joining of the address, and is answered by `site` (a made-up shop) only when GitHub itself would answer it. GitHub
    answers 404 for an address under the repository that ends in a slash (repos/OWNER/REPO/, the fault v0.126.1
    mends) or holds an empty part, and for any other repository. Only reads: the build step writes nothing."""

    def __init__(self, site):
        self.site, self.asked = site, []

    def path(self, req) -> str:
        """The path under the repository that `req` asks for, or the 404 GitHub would give for its address."""
        root = f"https://api.github.com/repos/{self.site.repo}"
        url = req.full_url
        self.asked.append(url)
        where = url[len(root):].split("?", 1)[0] if url.startswith(root) else None
        if where is None or (where and not where.startswith("/")) or where.endswith("/") or "//" in where:
            raise httperror.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))
        return url[len(root) + 1:]

    def __call__(self, req, timeout=None):
        path = self.path(req)
        if req.get_method() != "GET":
            raise httperror.HTTPError(req.full_url, 405, "Not Allowed", {}, io.BytesIO(b""))
        if "per_page=100&page=" in path and "/check-runs" not in path:   # review_gate.pages over a list, one page at a time
            base, page = path.rsplit("per_page=100&page=", 1)
            said = self.site.pages(base.rstrip("?&"), 10_000) if page == "1" else []
        else:
            said = self.site.get(path)
        return Answer(json.dumps(said).encode())


class Answer(io.BytesIO):
    headers: dict = {}


class OverTheWire(unittest.TestCase):
    """v0.126.1: a run started for one item (by hand, or the reviewer's start after a send-back) read the repository
    itself as repos/OWNER/REPO/, which GitHub answers 404, so every such run crashed. The made-up shops answer by
    path and never saw the address. Here the same runs go through the real client and its addresses."""

    def wire(self, site):
        from unittest import mock
        from factory import review_gate
        site.repo = "example/shop"
        wire = Wire(site)
        gh = review_gate.GitHub(site.repo, "t")
        return gh, wire, mock.patch("urllib.request.urlopen", wire)

    def test_a_named_item_being_built_revises_its_own_pull_request(self):
        gh, wire, patched = self.wire(Again(built_pr(), failed=["tests"]))
        fetched = []
        with patched:
            result = builder.build(gh, ENV, repo(), CFG, now=NOW, call=model(), only=3, fetch=lambda work, branch, environ: fetched.append(branch))
        self.assertEqual((result["action"], result["pr"], result["item"], fetched), ("revise", 60, 3, ["factory/item-3"]))
        self.assertIn("https://api.github.com/repos/example/shop", wire.asked)      # the repository itself, exactly

    def test_the_reviewers_start_after_a_send_back(self):
        gh, wire, patched = self.wire(Again(built_pr(), record=FOUND))
        with patched:
            self.assertEqual(builder.to_start_again(gh, CFG, 60), 3)

    def test_the_wire_refuses_what_github_refuses(self):
        from factory import review_gate
        gh, wire, patched = self.wire(Again(built_pr()))
        with patched:
            for path in ("pulls/60/", "/pulls/60", "pulls//60"):
                with self.subTest(path), self.assertRaises(urllib.error.HTTPError) as caught:
                    review_gate.GitHub.get(gh, path)
                self.assertEqual(caught.exception.code, 404)
        self.assertEqual(review_gate.repo_url("o/r", ""), "https://api.github.com/repos/o/r")
        self.assertEqual(review_gate.repo_url("o/r", "pulls/1"), "https://api.github.com/repos/o/r/pulls/1")

    def test_every_address_under_a_repository_is_joined_in_one_place(self):
        """The fault came from a join written out by hand. Every client that asks about one repository joins its
        address with review_gate.repo_url, so an empty path can never again end in a slash."""
        import re
        root = pathlib.Path(builder.__file__).parent
        for path in sorted(root.glob("*.py")):
            for line in path.read_text().splitlines():
                with self.subTest(path.name, line=line.strip()):
                    self.assertIsNone(re.search(r"/repos/\{[^}]*\}/\{", line))     # a path joined on by hand


class TheReviewersRecordJob(unittest.TestCase):
    """What the reviewer's record job hands to its start job: an item's number, or nothing. From GitHub alone."""

    def test_findings_on_the_present_version_of_the_one_built_change_under_its_cap(self):
        self.assertEqual(builder.to_start_again(Again(built_pr(), record=FOUND), CFG, 60), 3)

    def test_nothing_otherwise(self):
        passed = FOUND.replace("verdict=findings", "verdict=pass")
        cases = {
            "a pass": Again(built_pr(), record=passed),
            "failed tests alone (the review's record says nothing)": Again(built_pr(), failed=["tests"]),
            "findings on an older version": Again(built_pr(head="c" * 40), record=FOUND),
            "at the cap": Again(built_pr(commits=3), record=FOUND),
            "in the bin": Again(built_pr(labels=("factory-bin",)), record=FOUND),
            "a draft": Again({**built_pr(), "draft": True}, record=FOUND),
            "not a built change": Again({**built_pr(), "head": {"sha": "b" * 40, "ref": "feature", "repo": {"full_name": "example/shop"}}}, record=FOUND),
            "from a fork": Again({**built_pr(), "head": {"sha": "b" * 40, "ref": "factory/item-3", "repo": {"full_name": "someone/shop"}}}, record=FOUND),
        }
        for name, gh in cases.items():
            with self.subTest(name):
                self.assertIsNone(builder.to_start_again(gh, CFG, 60))

    def test_the_command_writes_only_digits_and_only_for_a_number(self):
        import os
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "out"
            out.write_text("")
            env = {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t", "GITHUB_OUTPUT": str(out)}
            with mock.patch.dict(os.environ, env), mock.patch.object(builder.review_gate, "GitHub", lambda repo, token: Again(built_pr(), record=FOUND)), \
                    mock.patch.object(builder.review_gate, "load_config", lambda gh, branch: CFG):
                self.assertEqual(builder.main(["start-again", "--pr", "60", "--branch", "main"]), 0)
                self.assertEqual(out.read_text(), "item=3\n")
                out.write_text("")
                for bad in ("60; echo", "", "6" * 12, "-1"):
                    self.assertEqual(builder.main(["start-again", "--pr", bad, "--branch", "main"]), 0)
                self.assertEqual(out.read_text(), "")


class Reviewed(unittest.TestCase):
    def test_the_model_call_for_building_has_file_tools_only_and_the_reviewers_has_none(self):
        work, plain = reviewer.claude_command("claude", None, "s", "a", work=True), reviewer.claude_command("claude", None, "s", "a")
        self.assertEqual(work[work.index("--tools") + 1], "Read,Edit,Write,Glob,Grep")
        self.assertEqual((plain[plain.index("--tools") + 1], plain[plain.index("--max-turns") + 1]), ("", "1"))
        self.assertNotIn("--permission-mode", plain)
        self.assertIn("Read(//proc/**)", work)                       # where its own credential could be read back
        self.assertNotIn("Read(//proc/**)", plain)


class BuildsAllowed(unittest.TestCase):
    """The builds a request may use (request office, step 1): the project's bin.sent_back, or fewer where the key
    that filed it at the request door allows fewer. The line can only lower the number, in every reading."""

    def door_issue(self, *lines):
        from factory import hoppers
        return issue(3, "Refund totals are wrong", ["bug", "factory-go"], body="\n".join([hoppers.DOOR, *lines, "> `Take refunds off the total.`"]), user=ALICE)

    def test_the_line_only_ever_lowers(self):
        from factory import hoppers
        line = hoppers.builds_line
        self.assertEqual(hoppers.builds_allowed(BUG, 3), 3)                                     # not through the door: the project's
        self.assertEqual(hoppers.builds_allowed(self.door_issue(), 3), 3)                      # through the door, no line
        self.assertEqual(hoppers.builds_allowed(self.door_issue(line(2)), 3), 2)
        self.assertEqual(hoppers.builds_allowed(self.door_issue(line(9)), 3), 3)               # asking for more gives no more
        self.assertEqual(hoppers.builds_allowed(self.door_issue(line(2), line(1)), 3), 1)      # every line read: the smallest counts
        self.assertEqual(hoppers.builds_allowed(self.door_issue(line(5), line(2)), 3), 2)
        for odd in ("<!-- factory-request-builds two -->", "<!-- factory-request-builds -3 -->", "<!-- factory-request-builds 1e9 -->",
                    "<!-- factory-request-builds 2.5 -->", "<!--factory-request-builds 1-->"):
            with self.subTest(odd=odd):
                self.assertEqual(hoppers.builds_allowed(self.door_issue(odd), 3), 3)           # not digits as the door writes them: no effect
        self.assertEqual(hoppers.builds_allowed(issue(3, body=line(1), user=ALICE), 3), 3)     # typed into an issue that did not come through the door
        self.assertEqual(hoppers.builds_allowed(None, 3), 3)

    def test_a_cap_below_the_projects_is_marked_for_a_person_once_reached(self):
        from factory import hoppers
        capped = self.door_issue(hoppers.builds_line(1))
        gh = Again(built_pr(commits=1), failed=["tests"])
        gh.open_issues = [capped]
        result = builder.build(gh, ENV, repo(), CFG, now=NOW, call=model(), fetch=lambda *a: None)
        self.assertEqual(result["capped"], [60])                     # handed on to be marked; the run went on to what it would do
        self.assertNotEqual(result["action"], "revise")
        said = builder.record(gh, {"action": "skip", "capped": [60]}, "/nowhere", CFG, "main", now=NOW)
        self.assertIn("every build its key allows: marked for a person", said)
        self.assertEqual(gh.wrote[0][1:], ("issues/60/labels", {"labels": ["factory-bin"]}))
        words = gh.wrote[1][2]["body"]
        self.assertIn("allows 1 build,", words)
        for what in ("close it", "build on it by hand", "file the request again", "does not have the builder try again"):
            self.assertIn(what, words)
        self.assertNotIn("could not put it right", words)
        gh.wrote.clear()                                             # asked again by the record step: not marked twice
        gh.prs[60]["labels"] = [{"name": "factory-bin"}]
        self.assertIn("nothing recorded for it", builder.record(gh, {"action": "skip", "capped": [60]}, "/nowhere", CFG, "main", now=NOW))

    def test_a_failure_marking_a_capped_change_stops_nothing(self):
        gh = Again(built_pr(commits=1), failed=["tests"])
        gh.open_issues = [self.door_issue(__import__("factory.hoppers", fromlist=["x"]).builds_line(1))]

        def refused(method, path, body=None):
            raise httperror.HTTPError(path, 502, "Bad Gateway", {}, io.BytesIO(b""))
        gh._request = refused
        said = builder.record(gh, {"action": "skip", "capped": [60]}, "/nowhere", CFG, "main", now=NOW)
        self.assertIn("could not be marked for a person (status 502): the next run tries again", said)
        self.assertIn("Nothing to record.", said)

    def test_the_capped_list_is_checked_like_the_rest(self):
        for bad in ("60", [60.0], ["60"], [True], [0], list(range(1, 30))):
            with self.subTest(bad=bad):
                with self.assertRaises(builder.reviewer.ReviewerError):
                    builder.check_result({"action": "skip", "capped": bad})
        self.assertEqual(builder.check_result({"action": "skip", "capped": [60, 60]}), {"action": "skip", "capped": [60]})

    def test_under_the_cap_it_is_revised_and_reached_but_not_sent_back_it_is_left(self):
        from factory import hoppers
        gh = Again(built_pr(commits=1), failed=["tests"])
        gh.open_issues = [self.door_issue(hoppers.builds_line(2))]
        self.assertEqual(builder.build(gh, ENV, repo(), CFG, now=NOW, call=model(), fetch=lambda *a: None)["action"], "revise")
        gh = Again(built_pr(commits=1))                                                        # reached, nothing wrong: in progress
        gh.open_issues = [self.door_issue(hoppers.builds_line(1))]
        self.assertEqual(builder.build(gh, ENV, repo(), CFG, now=NOW, call=model(), fetch=lambda *a: None)["action"], "skip")
        gh = Again(built_pr(commits=3), failed=["tests"])                                     # at the project's own limit: as before
        gh.open_issues = [self.door_issue(hoppers.builds_line(1))]
        self.assertEqual(builder.build(gh, ENV, repo(), CFG, now=NOW, call=model(), fetch=lambda *a: None)["action"], "skip")
