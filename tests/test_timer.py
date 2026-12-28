"""The timer for lines that batch (docs/BATCHING.md, "The timer"): one batch start per due line per tick, nothing on a
guess, and a person told where what waits cannot move by itself."""
import contextlib
import io
import json
import pathlib
import unittest
import urllib.error
from unittest import mock

from factory import batch, config, release, timer, waiting
import made_up_http as httperror
from test_batch import GO, LAST, C1, C2, HEAD, at, run_of
from test_batch_start import LINED, AskForABatch, Opener, WaitHub, start_job_of, waited_jobs

ROOT = pathlib.Path(__file__).resolve().parent.parent
NOW = "2026-12-04T10:00:00Z"                  # a Friday, 10:00 in London
ENV = {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t0ken", "GITHUB_WORKFLOW_REF": "example/shop/.github/workflows/timer.yml@refs/heads/main",
       "GITHUB_RUN_ID": "500"}
HOURS = '      hours: {days: [mon, tue, wed, thu, fri], from: "08:00", to: "18:00", timezone: Europe/London}\n'


def http(code):
    return httperror.HTTPError("u", code, "x", {}, io.BytesIO(b""))


class TimerHub(WaitHub):
    """GitHub as the timer sees it: the release workflow's runs, the timer's own earlier runs, and the issues."""

    def __init__(self, rules_text, timer_runs=("failure", "failure"), **over):
        super().__init__(rules_text, **over)
        self.timer_runs = timer_runs

    def get(self, path):
        if path.startswith("actions/workflows/timer.yml/runs?"):
            self.asked.append(path)
            if isinstance(self.timer_runs, Exception):
                raise self.timer_runs
            return {"workflow_runs": [{"id": 500, "conclusion": None}] + [{"id": 400 + i, "conclusion": c} for i, c in enumerate(self.timer_runs)]}
        if path.startswith("issues/"):
            self.asked.append(path)
            found = [i for i in self.issues if i["number"] == int(path.split("/")[1])]
            return {**found[0], "state": "open"} if found else {"number": int(path.split("/")[1]), "state": "closed"}
        return super().get(path)

    def _request(self, method, path, body=None, accept=None):
        self.sent.append((method, path, body))
        if (method, path) == ("POST", "issues"):
            issue = {"number": 100 + len(self.issues), "title": body["title"], "body": body["body"], "user": {"login": "github-actions[bot]", "type": "Bot"}}
            self.issues.append(issue)
            return json.dumps(issue).encode()
        if method == "POST" and path.endswith("/comments"):
            return b"{}"
        if method == "PATCH" and path.startswith("issues/"):
            number = int(path.split("/")[1])
            self.issues = [i for i in self.issues if i["number"] != number] if body.get("state") == "closed" else self.issues
            return b"{}"
        raise AssertionError((method, path))


def batching(block="    batch: {}\n"):
    return LINED + block


BOT = {"login": "github-actions[bot]", "type": "Bot"}


def hold_issue(number=7):
    """The gate's own waiting issue for line api, as the gate writes it after a hold."""
    return {"number": number, "title": release.hold_title("api"), "body": "the gate's reasons\n\n" + release.hold_mark("api"), "user": BOT}


def timer_issue(number=12):
    """A waiting issue the timer opened: the gate's title and mark, with the timer's mark above it."""
    return {**hold_issue(number), "body": "a run was stuck\n\n" + waiting.timer_mark("api") + "\n" + release.hold_mark("api")}


def outsider(number, kind, title="hello"):
    """An issue anyone could open, ending with the went-wrong mark for line api."""
    return {"number": number, "title": title, "body": "look\n\n" + release.wrong_mark("api", kind), "user": {"login": "mallory", "type": "User"}}


def wrong_issue(number=9, kind="release-failed"):
    return {"number": number, "title": release.wrong_title("api"), "body": "what went wrong\n\n" + release.wrong_mark("api", kind), "user": BOT}


ANSWERED = {"name": "start / " + release.start_job("api"), "conclusion": "success", "steps": [{"name": release.WAIT_STEP, "conclusion": "skipped"}]}
GATE_OK = {"name": "gate / " + release.GATE_JOB, "conclusion": "success"}
OUTCOMES = {
    # what the release run that a start began looks like once it has finished: (its jobs, how it ended, the issue it opens)
    "held": ([ANSWERED, GATE_OK, {"name": "gate / " + release.GO_JOB + " (${{ inputs.line }})", "conclusion": "skipped"}, {"name": "production", "conclusion": "skipped"}],
             "success", hold_issue),
    "held, and its issue could not be written": ([ANSWERED, GATE_OK, {"name": "production", "conclusion": "skipped"}], "success", None),
    "production failed": ([ANSWERED, GATE_OK, {"name": "gate / " + release.go_job("api"), "conclusion": "success"}, {"name": "production", "conclusion": "failure"}],
                          "failure", wrong_issue),
    "production failed, with no went-wrong issue": ([ANSWERED, GATE_OK, {"name": "gate / " + release.go_job("api"), "conclusion": "success"},
                                                     {"name": "production", "conclusion": "failure"}], "failure", None),
    "staging failed": ([ANSWERED, {"name": "staging", "conclusion": "failure"}, {"name": "gate", "conclusion": "skipped"}], "failure", None),
    "cancelled": ([ANSWERED, {"name": "staging", "conclusion": "cancelled"}], "cancelled", None),
    "released": ([ANSWERED] + GO, "success", None),
}


class Runner(Opener):
    """Stands in for GitHub's opener: each start it is sent becomes a finished run of the release workflow at the
    branch's head, ending as `outcome` says, and opening the issue the gate or the `failed` step would."""

    def __init__(self, gh, outcome, at=HEAD):
        super().__init__()
        self.gh, self.outcome, self.at = gh, outcome, at

    def __call__(self, req, timeout=None):
        jobs, conclusion, issue = OUTCOMES[self.outcome]
        number = max(r["run_number"] for r in self.gh.runs) + 1
        self.gh.runs.insert(0, run_of(self.at, number, event="workflow_dispatch", conclusion=conclusion))
        self.gh.jobs[number] = jobs
        if issue and not any(i["number"] == issue()["number"] for i in self.gh.issues):
            self.gh.issues.append(issue())
        return super().__call__(req, timeout)


class Ticking(unittest.TestCase):
    def tick(self, gh, only=None, now=NOW, opener=None):
        opener = opener or Opener()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = timer.tick(gh, config.parse(gh.rules), ENV, only, at(now), opener)
        self.assertNotIn("t0ken", out.getvalue())
        return code, out.getvalue().replace("\u200b", ""), opener

    def started(self, opener):
        return [(r.full_url.rsplit("/repos/example/shop/", 1)[1], json.loads(r.data)) for r in opener.requests]


class Tick(Ticking):

    def test_each_reason_a_batch_is_due_sends_exactly_one_start(self):
        window = [run_of(LAST, 77)] + [run_of(LAST, n) for n in range(78, 158)]
        for case, gh in (("count", TimerHub(batching("    batch: {at_most: 2}\n"))),
                         ("age", TimerHub(batching("    batch: {no_longer_than: 1}\n"))),
                         ("alone", TimerHub(batching("    batch: {alone: code}\n"))),
                         ("window", TimerHub(batching(), runs=window, jobs={77: GO}))):
            code, text, opener = self.tick(gh)
            self.assertEqual((code, self.started(opener)), (0, [("actions/workflows/deploy.yml/dispatches", {"ref": "main", "inputs": {"release": "batch"}})]), (case, text))
            self.assertIn("asked for a batch release of 2 waiting changes", text, case)
            self.assertEqual(gh.sent, [], case)

    def test_nothing_is_sent_when_nothing_is_due(self):
        hours = "    batch:\n      at_most: 2\n" + HOURS
        going = [run_of(HEAD, 78, when="2026-12-04T09:30:00Z", status="in_progress", conclusion=None), run_of(LAST, 77)]
        for case, gh, now in (("not due", TimerHub(batching()), NOW),
                              ("outside the hours", TimerHub(batching(hours)), "2026-12-04T19:00:00Z"),
                              ("a release under way", TimerHub(batching("    batch: {at_most: 2}\n"), runs=going, jobs={77: GO, 78: start_job_of(True)}), NOW),
                              ("nothing waiting", TimerHub(batching("    batch: {at_most: 1}\n"), files={C1: ["web/a.py"], C2: ["README.md"], HEAD: ["web/b.py"]}), NOW)):
            code, text, opener = self.tick(gh, now=now)
            self.assertEqual((code, opener.requests, gh.sent), (0, [], []), (case, text))
            self.assertIn("nothing sent", text, case)

    def test_when_the_hours_open_the_next_tick_sends_what_is_due(self):
        gh = TimerHub(batching("    batch:\n      at_most: 2\n" + HOURS))
        self.assertEqual(self.tick(gh, now="2026-12-07T07:59:00Z")[2].requests, [])           # Monday, before eight
        self.assertEqual(len(self.tick(gh, now="2026-12-07T08:00:00Z")[2].requests), 1)

    def test_what_cannot_be_worked_out_sends_nothing_and_fails_the_run(self):
        for case, gh in (("the runs cannot be read", TimerHub(batching("    batch: {at_most: 1}\n"), runs=http(502), timer_runs=("success",))),
                         ("no workflow", TimerHub(LINED.replace("    workflow: deploy.yml\n", "") + "    batch: {at_most: 1}\n", timer_runs=("success",))),
                         ("no release in view", TimerHub(batching("    batch: {at_most: 1}\n"), jobs={77: []}, timer_runs=("success",)))):
            code, text, opener = self.tick(gh)
            self.assertEqual((code, opener.requests, gh.sent), (1, [], []), (case, text))

    def test_a_line_without_the_block_is_never_touched(self):
        gh = TimerHub(LINED)
        code, text, opener = self.tick(gh)
        self.assertEqual((code, opener.requests, gh.asked, gh.sent), (0, [], [], []))
        self.assertIn("No line batches", text)
        code, text, opener = self.tick(TimerHub(LINED), only="api")
        self.assertEqual((code, opener.requests), (0, []))
        self.assertIn("does not batch", text)

    def test_two_lines_each_get_their_own_answer(self):
        two = LINED.replace("lines:\n", "lines:\n  - id: docs\n    feeds: [README.md]\n    workflow: deploy.yml\n    stations:\n      - gate:\n          unattended: true\n    batch: {}\n") \
            + "    batch: {at_most: 2}\n"
        both = [{"name": "gate / " + release.GATE_JOB, "conclusion": "success"}, {"name": "gate / " + release.go_job("api"), "conclusion": "success"},
                {"name": "docs / " + release.GATE_JOB, "conclusion": "success"}, {"name": "docs / " + release.go_job("docs"), "conclusion": "success"}]
        gh = TimerHub(two, jobs={77: both})
        code, text, opener = self.tick(gh)
        self.assertEqual((code, len(opener.requests)), (0, 1), text)
        self.assertIn("api: asked for a batch release", text)
        self.assertIn("docs: nothing sent", text)
        # One line named: only that one.
        code, text, opener = self.tick(TimerHub(two, jobs={77: both}), only="docs")
        self.assertEqual((code, opener.requests), (0, []))
        self.assertNotIn("api:", text)

    def test_a_refusal_from_github_is_not_tried_again_and_a_person_is_told_once(self):
        gh = TimerHub(batching("    batch: {at_most: 2}\n"))
        code, text, opener = self.tick(gh, opener=Opener(fail=http(403)))
        self.assertEqual((code, len(opener.requests)), (1, 1))
        (method, path, body), = gh.sent
        self.assertEqual((method, path, body["title"], body["labels"]), ("POST", "issues", release.hold_title("api"), [release.HOLD_LABEL]))
        self.assertTrue(body["body"].rstrip().endswith(release.hold_mark("api")))
        self.assertIn("GitHub refused", body["body"])
        # The next tick refused again: the issue is open, and is not written again.
        code, text, opener = self.tick(gh, opener=Opener(fail=http(403)))
        self.assertEqual((code, len(opener.requests), len(gh.sent)), (1, 1, 1))
        self.assertIn("already open", text)

    def test_when_github_cannot_be_reached_it_says_only_what_is_known(self):
        gh = TimerHub(batching("    batch: {at_most: 2}\n"))
        code, text, opener = self.tick(gh, opener=Opener(fail=urllib.error.URLError("down")))
        self.assertEqual((code, len(opener.requests), gh.sent), (1, 1, []))
        self.assertIn("it is not known whether this was done", text)
        self.assertNotIn("not started", text.lower())

    def test_a_release_run_going_for_longer_than_a_change_may_wait_asks_a_person(self):
        old = [run_of(HEAD, 78, when="2026-12-04T05:00:00Z", status="in_progress", conclusion=None), run_of(LAST, 77)]
        gh = TimerHub(batching("    batch: {at_most: 2, no_longer_than: 4}\n"), runs=old, jobs={77: GO, 78: start_job_of(True)})
        code, text, opener = self.tick(gh)
        self.assertEqual((code, opener.requests), (0, []))
        (method, path, body), = gh.sent
        self.assertIn("run 78 of the release workflow has been going for 5.0 hours", body["body"])
        # Under the limit, nobody is asked.
        recent = [run_of(HEAD, 78, when="2026-12-04T07:00:00Z", status="in_progress", conclusion=None), run_of(LAST, 77)]
        gh = TimerHub(batching("    batch: {at_most: 2, no_longer_than: 4}\n"), runs=recent, jobs={77: GO, 78: start_job_of(True)})
        self.assertEqual(self.tick(gh)[2].requests + gh.sent, [])

    def test_a_person_is_told_when_what_waits_cannot_be_worked_out_on_several_ticks_running(self):
        for previous, told in ((("failure", "failure"), True), (("failure", "success"), False), (("success", "failure"), False),
                               (("failure",), False), (http(502), True)):
            gh = TimerHub(batching("    batch: {at_most: 1}\n"), runs=http(502), timer_runs=previous)
            code, text, opener = self.tick(gh)
            self.assertEqual((code, opener.requests), (1, []), previous)
            self.assertEqual(len(gh.sent), 1 if told else 0, (previous, text))
            if told:
                self.assertIn(f"on {timer.TROUBLE_TICKS} ticks running", gh.sent[0][2]["body"])

    def test_with_the_gates_hold_open_no_start_is_sent_and_the_issue_is_left_as_it_is(self):
        gh = TimerHub(batching("    batch: {at_most: 2}\n"))
        gh.issues = [hold_issue()]
        for _ in range(4):
            code, text, opener = self.tick(gh)
            self.assertEqual((code, opener.requests, gh.sent), (0, [], []), text)
            self.assertIn("waiting for a person in issue #7", text)

    def test_the_command_reads_with_the_access_it_is_given_and_prints_no_token(self):
        gh = TimerHub(batching("    batch: {at_most: 2}\n"))
        out = io.StringIO()
        real, opener = timer.tick, Opener()          # (the release it starts goes to a made-up GitHub, never to the real one)
        with mock.patch("factory.connector.connect", return_value=(gh, config.parse(gh.rules))), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch("factory.timer.tick", side_effect=lambda gh, cfg, env, only, now, sent: real(gh, cfg, env, only, now, opener)) as ticked:
            code = release.main(["timer"], dict(ENV))
        self.assertEqual(ticked.call_args.args[3], None)
        self.assertNotIn("t0ken", out.getvalue())
        self.assertIn(code, (0, 1))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(release.main(["timer", "--line", "no such line!"], dict(ENV)), 2)
            self.assertEqual(release.main(["waiting"], dict(ENV)), 2)        # every other command still needs its line


class NoStorm(Ticking):
    """A held or failed release is not a release point, so the batch stays due. The timer tries the work at a head once."""

    def ticks(self, gh, outcome, times=5):
        runner = Runner(gh, outcome)
        texts = []
        for _ in range(times):
            code, text, _ = self.tick(gh, opener=runner)
            texts.append(text)
        return runner, texts

    def test_a_held_batch_is_tried_once(self):
        for block in ("    batch: {at_most: 2}\n", "    batch: {no_longer_than: 1}\n"):          # due by count; due by age only
            gh = TimerHub(batching(block))
            runner, texts = self.ticks(gh, "held")
            self.assertEqual(len(runner.requests), 1, (block, texts))
            self.assertEqual(gh.sent, [], block)                         # the gate's own issue tells the person
            self.assertIn("waiting for a person in issue #7", texts[-1])

    def test_a_hold_with_no_issue_asking_anyone_is_tried_once_and_a_person_is_told_once(self):
        # The gate held, and no issue of its asks a person (it could not write one, or a person closed it unreleased).
        gh = TimerHub(batching("    batch: {at_most: 2}\n"))
        runner, texts = self.ticks(gh, "held, and its issue could not be written")
        self.assertEqual(len(runner.requests), 1, texts)
        self.assertIn("already tried, in run 78, and the gate held it", texts[-1])
        (method, path, body), = gh.sent
        self.assertIn("the gate held it", body["body"])

    def test_a_failed_production_is_tried_once(self):
        gh = TimerHub(batching("    batch: {at_most: 2}\n"))
        runner, texts = self.ticks(gh, "production failed")
        self.assertEqual((len(runner.requests), gh.sent), (1, []), texts)
        self.assertIn("went wrong is open on this line (release-failed)", texts[-1])

    def test_work_that_failed_with_nothing_to_say_so_is_tried_once_and_a_person_is_told_once(self):
        for outcome, words in (("staging failed", "did not finish"), ("production failed, with no went-wrong issue", "did not finish"),
                               ("cancelled", "was cancelled")):
            gh = TimerHub(batching("    batch: {at_most: 2}\n"))
            runner, texts = self.ticks(gh, outcome)
            self.assertEqual(len(runner.requests), 1, (outcome, texts))
            (method, path, body), = gh.sent
            self.assertEqual((method, path), ("POST", "issues"), outcome)
            self.assertIn(words, body["body"], outcome)
            self.assertIn(waiting.timer_mark("api"), body["body"])
            self.assertTrue(body["body"].rstrip().endswith(release.hold_mark("api")))

    def test_an_open_went_wrong_issue_keeps_it_quiet(self):
        gh = TimerHub(batching("    batch: {at_most: 2}\n"))
        gh.issues = [wrong_issue()]
        runner, texts = self.ticks(gh, "released")
        self.assertEqual((runner.requests, gh.sent), ([], []), texts)

    def test_a_new_merge_after_a_hold_gets_exactly_one_new_start(self):
        # Run 78 was held at the head before (C2); a person closed its issue without releasing; HEAD was merged since.
        gh = TimerHub(batching("    batch: {at_most: 2}\n"))
        jobs, conclusion, _ = OUTCOMES["held"]
        gh.runs.insert(0, run_of(C2, 78, event="workflow_dispatch", conclusion=conclusion))
        gh.jobs[78] = jobs
        runner, texts = self.ticks(gh, "held, and its issue could not be written")
        self.assertEqual(len(runner.requests), 1, texts)

    def test_a_line_that_releases_keeps_working_tick_after_tick(self):
        gh = TimerHub(batching("    batch: {at_most: 2}\n"))
        gh.compares[f"compare/{HEAD}...{HEAD}"] = {"status": "identical", "files": [], "commits": [], "total_commits": 0}
        runner, texts = self.ticks(gh, "released")
        self.assertEqual((len(runner.requests), gh.sent), (1, []), texts)
        self.assertIn("nothing waits on this line", texts[-1])

    def test_an_attempt_that_cannot_be_read_sends_nothing_and_is_trouble(self):
        gh = TimerHub(batching("    batch: {at_most: 2}\n"), timer_runs=("success",))
        gh.runs.insert(0, run_of(HEAD, 78, event="workflow_dispatch"))
        gh.jobs[78] = "not jobs"
        code, text, opener = self.tick(gh)
        self.assertEqual((code, opener.requests), (1, []), text)

    def test_a_later_attempt_that_waited_does_not_hide_an_earlier_one_that_was_held(self):
        gh = TimerHub(batching("    batch: {at_most: 2}\n"))
        jobs, conclusion, _ = OUTCOMES["held, and its issue could not be written"]
        gh.runs.insert(0, run_of(HEAD, 78, event="workflow_dispatch", conclusion=conclusion))
        gh.runs.insert(0, run_of(HEAD, 79, event="workflow_dispatch"))
        gh.jobs.update({78: jobs, 79: waited_jobs()})
        self.assertEqual(self.tick(gh)[2].requests, [])

    def test_several_attempts_of_one_run_are_read_by_the_newest(self):
        # Attempt 1 was held; attempt 2 (re-run) waited. The newest attempt waited, so the run is passed over.
        gh = TimerHub(batching("    batch: {at_most: 2}\n"))
        jobs, _, _ = OUTCOMES["held, and its issue could not be written"]
        gh.runs.insert(0, run_of(HEAD, 78, event="workflow_dispatch", run_attempt=2))
        gh.jobs[78] = [{**j, "run_attempt": 1} for j in jobs] + [{**j, "run_attempt": 2} for j in waited_jobs()]
        self.assertEqual(len(self.tick(gh)[2].requests), 1)

    def test_the_timers_own_issue_does_not_silence_it(self):
        gh = TimerHub(batching("    batch: {at_most: 2}\n"))
        gh.issues = [timer_issue()]
        code, text, opener = self.tick(gh)
        self.assertEqual(len(opener.requests), 1, text)
        self.assertEqual(gh.sent, [])                    # and it is not closed while the release it started is going

    def test_the_timer_closes_its_own_issue_on_a_quiet_tick_once_it_is_over(self):
        gh = TimerHub(batching())                        # not due: a quiet tick
        gh.issues = [timer_issue()]
        code, text, opener = self.tick(gh)
        self.assertEqual((code, opener.requests), (0, []), text)
        self.assertEqual([(m, p) for m, p, _ in gh.sent], [("POST", "issues/12/comments"), ("PATCH", "issues/12")])
        self.assertEqual(gh.issues, [])
        for _ in range(3):
            self.assertEqual(self.tick(gh)[2].requests, [])
        self.assertEqual(len(gh.sent), 2)

    def test_the_timer_does_not_close_its_issue_while_a_release_is_going_or_once_the_gate_has_written_over_it(self):
        going = [run_of(HEAD, 78, when="2026-12-04T09:30:00Z", status="in_progress", conclusion=None), run_of(LAST, 77)]
        gh = TimerHub(batching(), runs=going, jobs={77: GO, 78: start_job_of(True)})
        gh.issues = [timer_issue()]
        self.tick(gh)
        self.assertEqual(gh.sent, [])
        # The gate wrote its reasons over the issue between the tick's reading and the closing: it is left.
        gh = TimerHub(batching())
        gh.issues = [timer_issue()]
        real = gh.get

        def rewritten(path):
            if path == "issues/12":
                return {**hold_issue(12), "state": "open"}
            return real(path)
        gh.get = rewritten
        code, text, opener = self.tick(gh)
        self.assertEqual(gh.sent, [], text)
        self.assertIn("no longer the timer's own", text)

    def test_the_timer_tells_once_when_the_batch_is_due_and_the_gate_would_hold_it(self):
        gh = TimerHub(batching("    batch: {at_most: 2}\n"), files={C1: ["api/a.py"], C2: ["README.md"], HEAD: ["api/billing/charge.py"]})
        runner, texts = self.ticks(gh, "held", times=4)
        self.assertEqual(runner.requests, [], texts)
        (method, path, body), = gh.sent
        self.assertIn("the gate would hold it for a person, because: high risk: payments", body["body"])


OPEN_RULE = "            - open_action: release-failed\n"


class NobodyElsesIssues(Ticking):
    """Only issues the workflow's own account wrote, as the gate writes them, can quiet the timer or `batch`. The gate's
    view is read as the gate reads it."""

    def releasing(self, rules_text):
        gh = TimerHub(rules_text)
        gh.compares[f"compare/{HEAD}...{HEAD}"] = {"status": "identical", "files": [], "commits": [], "total_commits": 0}
        return gh

    def run_ticks(self, gh, times=4):
        runner = Runner(gh, "released")
        texts = [self.tick(gh, opener=runner)[1] for _ in range(times)]
        return runner, texts

    def test_an_outsiders_issue_of_a_kind_the_gate_does_not_list_quiets_nothing(self):
        for title in ("hello", release.wrong_title("api")):
            gh = self.releasing(batching("    batch: {at_most: 2}\n"))
            gh.issues = [outsider(40, "made-up", title)]
            runner, texts = self.run_ticks(gh)
            self.assertEqual((len(runner.requests), gh.sent), (1, []), texts)
            asked = WaitHub()
            asked.issues.append(outsider(40, "made-up", title))
            code, out, err, opener = AskForABatch.run_command(self, "batch", asked)
            self.assertEqual((code, len(opener.requests)), (0, 1), err)

    def test_an_outsiders_issue_of_a_kind_the_gate_lists_holds_as_the_gate_would_and_a_person_is_told_once(self):
        gh = self.releasing(batching("    batch: {at_most: 2}\n"))
        gh.issues = [outsider(40, "release-failed")]
        runner, texts = self.run_ticks(gh)
        self.assertEqual(runner.requests, [], texts)
        (method, path, body), = gh.sent
        self.assertIn("an earlier problem is still open: release-failed", body["body"])
        asked = WaitHub()
        asked.issues.append(outsider(40, "release-failed"))
        code, out, err, opener = AskForABatch.run_command(self, "batch", asked)
        self.assertEqual((code, opener.requests), (1, []))
        self.assertIn("the gate would hold it", " ".join(err.split()))

    def test_a_thousand_outsiders_issues_do_not_stop_a_healthy_line(self):
        crowd = [outsider(1000 + n, "x", title=f"spam {n}") for n in range(release.MAX_ISSUES)]
        gh = self.releasing(batching("    batch: {at_most: 2}\n").replace(OPEN_RULE, ""))
        gh.issues = list(crowd)
        runner, texts = self.run_ticks(gh)
        self.assertEqual((len(runner.requests), gh.sent), (1, []), texts)
        self.assertTrue(all("creator=" in p for p in gh.listed), gh.listed)        # the gate's full reading is not needed here
        # Where the gate has open_action rules, the gate itself would hold (it cannot be sure): said, once, and nothing sent.
        gh = self.releasing(batching("    batch: {at_most: 2}\n"))
        gh.issues = list(crowd)
        runner, texts = self.run_ticks(gh)
        self.assertEqual(runner.requests, [], texts)
        (method, path, body), = gh.sent
        self.assertIn("so many open issues that the gate cannot be sure", body["body"])

    def test_the_workflows_own_went_wrong_issue_still_quiets_it_whatever_its_kind(self):
        for kind in ("release-failed", "made-up"):
            gh = self.releasing(batching("    batch: {at_most: 2}\n"))
            gh.issues = [wrong_issue(kind=kind)]
            runner, texts = self.run_ticks(gh)
            self.assertEqual((runner.requests, gh.sent), ([], []), (kind, texts))

    def test_a_thousand_of_the_workflows_own_issues_cannot_be_worked_out(self):
        gh = self.releasing(batching("    batch: {at_most: 2}\n").replace(OPEN_RULE, ""))
        gh.timer_runs = ("success",)
        gh.issues = [{**outsider(1000 + n, "x"), "user": BOT} for n in range(release.MAX_ISSUES)]
        code, text, opener = self.tick(gh)
        self.assertEqual((code, opener.requests), (1, []), text)
        self.assertIn("too many open issues", text)

    def test_the_gates_own_reading_is_as_it_was(self):
        def old_find_issue(gh, mark, title):
            for issue in gh.pages("issues?state=open", release.MAX_ISSUES):
                user = issue.get("user") if isinstance(issue, dict) else None
                if isinstance(user, dict) and user.get("login") == release.OWN_ACCOUNT and user.get("type") == "Bot" and "pull_request" not in issue \
                        and issue.get("title") == title and (issue.get("body") or "").replace("\r", "").rstrip().split("\n")[-1] == mark:
                    return issue
            return None

        def old_open_actions(gh, line_id):
            issues = gh.pages("issues?state=open", release.MAX_ISSUES)
            if len(issues) >= release.MAX_ISSUES:
                return None
            kinds = []
            for issue in issues:
                if isinstance(issue, dict) and "pull_request" not in issue:
                    kinds += [kind for line, kind in release.WRONG.findall(issue.get("body") or "") if line == line_id]
            return list(dict.fromkeys(kinds))
        sets = [[], [hold_issue()], [timer_issue()], [wrong_issue()], [outsider(40, "release-failed")], [outsider(41, "x", release.hold_title("api"))],
                [{**hold_issue(), "pull_request": {}}], [hold_issue(), wrong_issue(), outsider(40, "a"), outsider(41, "b")],
                [outsider(n, "x") for n in range(release.MAX_ISSUES)]]
        for issues in sets:
            gh = WaitHub()
            gh.issues = issues
            self.assertEqual(release.find_issue(gh, release.hold_mark("api"), release.hold_title("api")),
                             old_find_issue(gh, release.hold_mark("api"), release.hold_title("api")))
            self.assertEqual(release.open_actions(gh, "api"), old_open_actions(gh, "api"))


class MutationsCaught(Ticking):
    def test_batch_refuses_when_the_gate_would_hold(self):
        gh = WaitHub(files={C1: ["api/a.py"], C2: ["README.md"], HEAD: ["api/billing/charge.py"]})
        code, out, err, opener = AskForABatch.run_command(self, "batch", gh)
        self.assertEqual((code, opener.requests), (1, []))
        self.assertIn("the gate would hold it for a person, because: high risk: payments", " ".join(err.split()))

    def test_tried_at_head_does_not_look_past_a_release_to_an_older_failed_run(self):
        gh = TimerHub(batching())
        failed_jobs, conclusion, _ = OUTCOMES["staging failed"]
        gh.runs.insert(0, run_of(HEAD, 78, event="workflow_dispatch", conclusion=conclusion))
        gh.runs.insert(0, run_of(HEAD, 79, event="workflow_dispatch"))
        gh.jobs.update({78: failed_jobs, 79: [ANSWERED] + GO})
        self.assertIsNone(release.tried_at_head(gh, "api", "main", ".github/workflows/deploy.yml", HEAD))
        gh.jobs[79] = waited_jobs()                     # with the later one a wait, the failed one is what decides
        self.assertEqual(release.tried_at_head(gh, "api", "main", ".github/workflows/deploy.yml", HEAD), {"run": 78, "held": False, "conclusion": "failure"})


class BatchRefusesWhatWasTried(unittest.TestCase):
    def test_batch_refuses_against_a_held_or_failed_line(self):
        from test_batch_start import AskForABatch
        for setup, words in ((lambda gh: gh.issues.append(hold_issue()), "waiting for a person in issue #7"),
                             (lambda gh: gh.issues.append(wrong_issue()), "went wrong is open"),
                             (lambda gh: (gh.runs.insert(0, run_of(HEAD, 78, event="workflow_dispatch", conclusion="failure")),
                                          gh.jobs.__setitem__(78, OUTCOMES["staging failed"][0])), "already tried, in run 78")):
            gh = WaitHub()
            setup(gh)
            code, out, err, opener = AskForABatch.run_command(self, "batch", gh)
            self.assertEqual((code, opener.requests), (1, []), err)
            self.assertIn(words, " ".join(err.split()))


WATCH_LINE = "    workflow: deploy.yml\n    watch: release-watch.yml\n"
GIVEN = "made-up-timer-token-7f3a"            # a made-up token the timer is given; never a real one


def watched(block="    batch: {at_most: 2}\n"):
    """Line api, with its watch in a workflow of its own."""
    return batching(block).replace("    workflow: deploy.yml\n", WATCH_LINE)


def credential(req) -> str:
    """Which made-up credential a request carried, by name, so that no token is ever printed by a failing test."""
    said = req.get_header("Authorization") or ""
    return {f"Bearer {GIVEN}": "given", "Bearer t0ken": "own"}.get(said, "other")


class Unwatched(Ticking):
    """A release the timer starts with the workflow's own token is not watched where the watch is a workflow of its
    own: GitHub starts no workflow for a run that token started. The timer then starts nothing and tells a person once."""

    def ticking(self, gh, env, times=4, opener=None, cfg_text=None):
        opener = opener or Runner(gh, "released")
        texts = []
        for _ in range(times):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = timer.tick(gh, config.parse(cfg_text or gh.rules), env, None, at(NOW), opener)
            texts.append((code, out.getvalue()))
        everything = " ".join(t for _, t in texts) + json.dumps(gh.sent) + " ".join((r.data or b"").decode() + r.full_url for r in opener.requests)
        self.assertNotIn(GIVEN, everything)
        self.assertNotIn("t0ken", everything)
        return opener, texts

    def releasing(self, rules_text):
        gh = TimerHub(rules_text)
        gh.compares[f"compare/{HEAD}...{HEAD}"] = {"status": "identical", "files": [], "commits": [], "total_commits": 0}
        return gh

    def assert_told_once(self, gh, opener, texts):
        self.assertEqual(opener.requests, [], texts)
        self.assertEqual([code for code, _ in texts], [0, 0, 0, 0], texts)
        (method, path, body), = gh.sent
        self.assertEqual((method, path, body["title"]), ("POST", "issues", release.hold_title("api")))
        words = " ".join(body["body"].split())
        for part in ("the batch is due", "would not be watched", "release-watch.yml", "`timer_token`", "FACTORY_TIMER_TOKEN",
                     "start the release with `batch` from an agent or a person", "which is watched"):
            self.assertIn(part, words)
        self.assertIn(waiting.timer_mark("api"), body["body"])
        self.assertIn("already open", texts[-1][1])

    def test_with_the_workflows_own_token_a_line_with_a_separate_watch_is_not_started_and_a_person_is_told_once(self):
        gh = self.releasing(watched())
        opener, texts = self.ticking(gh, dict(ENV))
        self.assert_told_once(gh, opener, texts)
        self.assertIn("nothing sent", texts[0][1])

    def test_with_the_workflows_own_token_a_line_without_a_separate_watch_is_started_as_before(self):
        gh = self.releasing(batching("    batch: {at_most: 2}\n"))
        opener, texts = self.ticking(gh, dict(ENV))
        self.assertEqual([credential(r) for r in opener.requests], ["own"], texts)
        self.assertEqual(gh.sent, [])

    def test_with_a_token_of_its_own_a_watched_line_is_started_once_and_only_with_that_token(self):
        for env in ({**ENV, waiting.TIMER_TOKEN: GIVEN, "GITHUB_ACTIONS": "true"}, {**ENV, waiting.TIMER_TOKEN: GIVEN},
                    {**ENV, waiting.TIMER_TOKEN: f"  {GIVEN}\n", "GITHUB_ACTIONS": "true"}):
            gh = self.releasing(watched())
            opener, texts = self.ticking(gh, env)
            self.assertEqual([credential(r) for r in opener.requests], ["given"], texts)
            self.assertEqual(opener.requests[0].full_url, "https://api.github.com/repos/example/shop/actions/workflows/deploy.yml/dispatches")
            self.assertEqual(json.loads(opener.requests[0].data), {"ref": "main", "inputs": {"release": "batch"}})
            self.assertEqual(gh.sent, [])
        # A line without a separate watch is started with it too: the timer starts with the token it is given.
        gh = self.releasing(batching("    batch: {at_most: 2}\n"))
        opener, texts = self.ticking(gh, {**ENV, waiting.TIMER_TOKEN: GIVEN, "GITHUB_ACTIONS": "true"})
        self.assertEqual([credential(r) for r in opener.requests], ["given"], texts)

    def test_when_it_cannot_tell_it_takes_the_token_to_be_the_workflows_own(self):
        for case, extra in (("not set", {}), ("empty", {waiting.TIMER_TOKEN: ""}), ("blank", {waiting.TIMER_TOKEN: "  \n"}),
                            ("the workflow's own, given twice", {waiting.TIMER_TOKEN: "t0ken", "GITHUB_ACTIONS": "true"}),
                            ("the workflow's own by its other name", {waiting.TIMER_TOKEN: "made-up-other-9", "GH_TOKEN": "made-up-other-9", "GITHUB_ACTIONS": "true"})):
            gh = self.releasing(watched())
            opener, texts = self.ticking(gh, {**ENV, **extra})
            with self.subTest(case):
                self.assert_told_once(gh, opener, texts)

    def test_a_watch_named_in_either_factory_file_counts(self):
        # The default branch's file names the watch, the releasing branch's does not; and the other way round.
        for read, given in ((batching("    batch: {at_most: 2}\n"), watched()), (watched(), batching("    batch: {at_most: 2}\n"))):
            gh = self.releasing(read)
            opener, texts = self.ticking(gh, dict(ENV), cfg_text=given)
            self.assert_told_once(gh, opener, texts)

    def test_a_refused_token_tells_a_person_and_never_falls_back_to_the_workflows_own(self):
        gh = self.releasing(watched())
        env = {**ENV, waiting.TIMER_TOKEN: GIVEN, "GITHUB_ACTIONS": "true"}
        for _ in range(3):
            opener, texts = self.ticking(gh, env, times=1, opener=Opener(fail=http(401)))
            self.assertEqual([credential(r) for r in opener.requests], ["given"])
            self.assertEqual(texts[0][0], 1)
        (method, path, body), = gh.sent
        words = " ".join(body["body"].split())
        self.assertIn("the access is not accepted", words)
        self.assertIn("has not expired", words)
        self.assertIn("never falls back to the workflow's own token", words)

    def test_once_given_a_token_the_next_tick_starts_what_is_due(self):
        gh = self.releasing(watched())
        self.ticking(gh, dict(ENV), times=1)
        self.assertEqual(len(gh.issues), 1)
        # Given a token, the next tick starts the release; the issue is left while it goes, as for any start.
        opener, texts = self.ticking(gh, {**ENV, waiting.TIMER_TOKEN: GIVEN, "GITHUB_ACTIONS": "true"}, times=1)
        self.assertEqual([credential(r) for r in opener.requests], ["given"], texts)


def docs_line(workflow="deploy.yml", block="    batch: {at_most: 1}\n", watch=""):
    """Line docs: fed by the README (one change waits), released by `workflow`."""
    return (f"  - id: docs\n    feeds: [README.md]\n    workflow: {workflow}\n{watch}    stations:\n      - gate:\n          unattended: true\n{block}")


def shared(api_block="    batch: {}\n", api_workflow="deploy.yml", api_watch=WATCH_LINE, docs=None):
    """Lines docs and api in one factory file. api has two changes waiting and, as given, its watch in a workflow of its own."""
    text = LINED.replace("lines:\n", "lines:\n" + (docs if docs is not None else docs_line()))
    return text.replace("    workflow: deploy.yml\n    stations:\n      - gate:\n          unattended: true\n          hold_when",
                        api_watch.replace("deploy.yml", api_workflow) + "    stations:\n      - gate:\n          unattended: true\n          hold_when") + api_block


BOTH_RELEASED = [{"name": "gate / " + release.GATE_JOB, "conclusion": "success"}, {"name": "gate / " + release.go_job("api"), "conclusion": "success"},
                 {"name": "docs / " + release.GATE_JOB, "conclusion": "success"}, {"name": "docs / " + release.go_job("docs"), "conclusion": "success"}]


class SharedWorkflow(Unwatched):
    """A start of a release workflow is a start for every line it releases: in that run each line's own first step and
    gate decide. So a start is unwatched when ANY line of that workflow has its watch in a workflow of its own."""

    def hub(self, rules_text):
        gh = self.releasing(rules_text)
        gh.jobs[77] = BOTH_RELEASED
        return gh

    def assert_docs_told_once(self, gh, opener, texts, watched="api"):
        self.assertEqual(opener.requests, [], texts)
        self.assertTrue(all(code == 0 for code, _ in texts), texts)
        (method, path, body), = gh.sent
        self.assertEqual((method, path, body["title"]), ("POST", "issues", release.hold_title("docs")))   # the issue of the line that was due
        words = " ".join(body["body"].split())
        for part in ("the batch is due", "would not be watched", "a start of deploy.yml is a start for every line it releases",
                     f"line {watched}, whose watch runs in a workflow of its own (release-watch.yml)", "`timer_token`", "which is watched"):
            self.assertIn(part, words)
        self.assertIn(waiting.timer_mark("docs"), body["body"])
        self.assertIn("docs: nothing sent", texts[0][1])

    def test_the_reviewers_case_a_due_line_without_a_watch_beside_a_watched_line_that_is_not_due(self):
        gh = self.hub(shared())
        opener, texts = self.ticking(gh, dict(ENV))
        self.assert_docs_told_once(gh, opener, texts)
        self.assertIn("api: nothing sent", texts[0][1])           # api is not due: nothing about it
        # Given a token, the same tick starts it, with that token only.
        gh = self.hub(shared())
        opener, texts = self.ticking(gh, {**ENV, waiting.TIMER_TOKEN: GIVEN, "GITHUB_ACTIONS": "true"})
        self.assertEqual([credential(r) for r in opener.requests], ["given"], texts)

    def test_a_watched_line_that_does_not_batch_at_all_counts_too(self):
        gh = self.hub(shared(api_block=""))
        opener, texts = self.ticking(gh, dict(ENV))
        self.assert_docs_told_once(gh, opener, texts)
        self.assertNotIn("api:", " ".join(t for _, t in texts))  # a line that does not batch is never ticked

    def test_the_same_workflow_spelt_another_way_counts(self):
        for spelling in ("Deploy.yml", "DEPLOY.yml"):
            gh = self.hub(shared(api_block="", api_workflow=spelling))
            opener, texts = self.ticking(gh, dict(ENV))
            with self.subTest(spelling):
                self.assert_docs_told_once(gh, opener, texts)
        self.assertTrue(waiting.same_workflow(".github/workflows/deploy.yml", "deploy.yml"))
        self.assertTrue(waiting.same_workflow("./Deploy.yml", "deploy.yml"))
        self.assertFalse(waiting.same_workflow(None, "deploy.yml"))
        self.assertFalse(waiting.same_workflow("", ""))
        self.assertFalse(waiting.same_workflow("deploy.yaml", "deploy.yml"))      # another file

    def test_a_watched_line_on_another_workflow_does_not_count(self):
        gh = self.hub(shared(api_block="", api_workflow="site.yml"))
        opener, texts = self.ticking(gh, dict(ENV), times=1)        # one tick: the fake's finished run is api's release, not docs'
        self.assertIn("docs: asked for a batch release", texts[0][1])
        self.assertEqual([credential(r) for r in opener.requests], ["own"], texts)
        self.assertEqual(gh.sent, [])

    def test_three_lines_name_every_watched_one(self):
        third = "  - id: web\n    feeds: [web/**]\n    workflow: deploy.yml\n    watch: web-watch.yml\n    stations:\n      - gate:\n          unattended: true\n"
        gh = self.hub(shared(api_block="", docs=docs_line() + third))
        opener, texts = self.ticking(gh, dict(ENV))
        self.assertEqual(opener.requests, [], texts)
        (method, path, body), = gh.sent
        words = " ".join(body["body"].split())
        self.assertIn("line web, whose watch runs in a workflow of its own (web-watch.yml)", words)
        self.assertIn("line api, whose watch runs in a workflow of its own (release-watch.yml)", words)

    def test_a_watched_line_in_only_one_reading_of_the_factory_file_counts(self):
        # Added at the releasing branch's tip only; and named only on the default branch.
        for tip, default in ((shared(api_block=""), shared(api_block="", api_watch="    workflow: deploy.yml\n")),
                             (shared(api_block="", api_watch="    workflow: deploy.yml\n"), shared(api_block=""))):
            gh = self.hub(tip)
            opener, texts = self.ticking(gh, dict(ENV), cfg_text=default)
            self.assert_docs_told_once(gh, opener, texts)

    def test_two_due_lines_each_get_one_issue_and_never_more(self):
        gh = self.hub(shared(api_block="    batch: {at_most: 2}\n"))
        opener, texts = self.ticking(gh, dict(ENV), times=5)
        self.assertEqual(opener.requests, [], texts)
        self.assertEqual(sorted(b["title"] for _, _, b in gh.sent), sorted([release.hold_title("docs"), release.hold_title("api")]))

    def test_batch_inside_a_workflow_refuses_for_the_other_lines_watch(self):
        gh = WaitHub(shared(api_block="", docs=docs_line(block="    batch: {}\n")))
        gh.jobs[77] = BOTH_RELEASED
        out, err, opener = io.StringIO(), io.StringIO(), Opener()
        with mock.patch("factory.connector.connect", return_value=(gh, config.parse(gh.rules))), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = waiting.main("batch", "docs", False, {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t0ken", "GITHUB_ACTIONS": "true"},
                                opener=opener, now=at(NOW))
        said = " ".join(err.getvalue().split())
        self.assertEqual((code, opener.requests), (1, []), said)
        self.assertIn("line api, whose watch runs in a workflow of its own (release-watch.yml)", said)
        self.assertIn("run `batch` from your own machine", said)


class BatchInsideAWorkflow(unittest.TestCase):
    """`batch` uses a person's or an agent's own access, and is unchanged on their machine. Inside a workflow its
    access may be the workflow's own token, so there it refuses on a line with a separate watch, in the timer's words."""

    def ask(self, rules_text, env):
        gh = WaitHub(rules_text)
        out, err, opener = io.StringIO(), io.StringIO(), Opener()
        with mock.patch("factory.connector.connect", return_value=(gh, config.parse(gh.rules))), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = waiting.main("batch", "api", False, {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t0ken", **env}, opener=opener, now=at(NOW))
        everything = out.getvalue() + err.getvalue()
        self.assertNotIn("t0ken", everything)
        self.assertNotIn(GIVEN, everything)
        return code, " ".join(err.getvalue().split()), [credential(r) for r in opener.requests]

    def test_on_a_persons_machine_it_is_unchanged(self):
        line = LINED.replace("    workflow: deploy.yml\n", WATCH_LINE) + "    batch: {}\n"
        self.assertEqual(self.ask(line, {})[0::2], (0, ["own"]))
        self.assertEqual(self.ask(line, {waiting.TIMER_TOKEN: GIVEN})[0::2], (0, ["own"]))     # its own access, as before

    def test_inside_a_workflow_a_watched_line_is_refused_in_the_timers_words(self):
        line = LINED.replace("    workflow: deploy.yml\n", WATCH_LINE) + "    batch: {}\n"
        code, err, sent = self.ask(line, {"GITHUB_ACTIONS": "true"})
        self.assertEqual((code, sent), (1, []))
        self.assertIn("would not be watched", err)
        self.assertIn("line api (this line), whose watch runs in a workflow of its own (release-watch.yml)", err)
        self.assertIn(" ".join(waiting.BATCH_WAYS_FORWARD.split()), err)
        self.assertIn("run `batch` from your own machine", err)
        self.assertNotIn("from an agent or a person", err)      # not the advice that was just refused
        self.assertEqual(self.ask(line, {"GITHUB_ACTIONS": "true", waiting.TIMER_TOKEN: "t0ken"})[0::2], (1, []))
        self.assertEqual(self.ask(line, {"GITHUB_ACTIONS": "true", waiting.TIMER_TOKEN: GIVEN})[0::2], (0, ["given"]))
        self.assertEqual(self.ask(LINED + "    batch: {}\n", {"GITHUB_ACTIONS": "true"})[0::2], (0, ["own"]))


SHA = "0123456789abcdef0123456789abcdef01234567"


def wired(path, line="api"):
    return (ROOT / path).read_text().replace("COMMIT", SHA).replace("CHANGE-line-id", line)


NEW_WATCH = wired("starter/factory-release-watch.yml")                 # started by the release itself (0.91.0)
OLD_WATCH = "name: release-watch\non:\n  workflow_run:\n    workflows: [release]\n    types: [completed]\njobs: {}\n"
NEW_RELEASE = wired("starter/factory-release.yml")                     # with its start-watch job for line api


def releasing_both(api_watch="release-watch.yml", docs_watch="docs-watch.yml"):
    """The release starter with a start-watch job for each of two lines."""
    text = NEW_RELEASE
    start = text[text.index("  start-watch:\n"):]
    return text + "\n" + start.replace("  start-watch:\n", "  start-watch-docs:\n").replace("line: api", "line: docs").replace(f"watch: {api_watch}", f"watch: {docs_watch}")


class WiredHub(TimerHub):
    """The workflow files at the releasing branch's tip, as `release_starts_watch` reads them, each read counted."""

    def __init__(self, rules_text, workflows, **over):
        super().__init__(rules_text, **over)
        self.workflows, self.read = workflows, []

    def raw_file(self, path, ref):
        if path.startswith(".github/workflows/"):
            self.read.append((path, ref))
            said = self.workflows.get(path)
            if said is None or isinstance(said, Exception):
                raise said or http(404)
            return said
        return super().raw_file(path, ref)


class NewWiring(Unwatched):
    """From 0.91.0 a line's release can start its own watch (docs/WATCH.md), and a release started with the workflow's
    own token is then watched. The timer lets such a start through only when EVERY watched line of the release workflow
    is shown to be wired so; otherwise it refuses as before, naming the line and three ways forward."""

    def wired_hub(self, rules_text, workflows):
        gh = WiredHub(rules_text, workflows)
        gh.compares[f"compare/{HEAD}...{HEAD}"] = {"status": "identical", "files": [], "commits": [], "total_commits": 0}
        return gh

    def test_a_watched_line_on_the_new_wiring_is_started_once_with_the_workflows_own_token(self):
        gh = self.wired_hub(watched(), {".github/workflows/release-watch.yml": NEW_WATCH, ".github/workflows/deploy.yml": NEW_RELEASE})
        opener, texts = self.ticking(gh, dict(ENV))
        self.assertEqual([credential(r) for r in opener.requests], ["own"], texts)
        self.assertEqual(json.loads(opener.requests[0].data), {"ref": "main", "inputs": {"release": "batch"}})
        self.assertEqual(gh.sent, [])
        # Read only on the tick that would otherwise refuse, each file once: the later ticks find the release run and send nothing.
        self.assertEqual(sorted(gh.read), [(".github/workflows/deploy.yml", "main"), (".github/workflows/release-watch.yml", "main")])

    def test_a_watched_line_on_the_old_wiring_is_not_started_and_a_person_is_told_the_three_ways_once(self):
        gh = self.wired_hub(watched(), {".github/workflows/release-watch.yml": OLD_WATCH, ".github/workflows/deploy.yml": NEW_RELEASE})
        opener, texts = self.ticking(gh, dict(ENV))
        self.assert_told_once(gh, opener, texts)
        words = " ".join(gh.sent[0][2]["body"].split())
        self.assertIn("release-watch.yml) that its release does not start itself", words)
        self.assertIn("move each line named to the wiring in which the release starts its own watch", words)
        self.assertIn("docs/WATCH.md", words)

    def test_a_release_workflow_without_the_start_watch_job_or_its_condition_is_not_started(self):
        for release_text in (NEW_RELEASE[:NEW_RELEASE.index("  # THE FACTORY'S, for a line whose watch")],
                             NEW_RELEASE.replace("    if: ${{ !cancelled() && needs.production.result == 'success' }}\n", "")):
            gh = self.wired_hub(watched(), {".github/workflows/release-watch.yml": NEW_WATCH, ".github/workflows/deploy.yml": release_text})
            opener, texts = self.ticking(gh, dict(ENV))
            self.assert_told_once(gh, opener, texts)

    def test_what_cannot_be_read_is_not_started(self):
        for workflows in ({".github/workflows/release-watch.yml": NEW_WATCH}, {".github/workflows/deploy.yml": NEW_RELEASE},
                          {".github/workflows/release-watch.yml": http(500), ".github/workflows/deploy.yml": NEW_RELEASE},
                          {".github/workflows/release-watch.yml": NEW_WATCH, ".github/workflows/deploy.yml": "jobs: [\n"}):
            gh = self.wired_hub(watched(), workflows)
            opener, texts = self.ticking(gh, dict(ENV))
            self.assert_told_once(gh, opener, texts)

    def test_two_lines_sharing_the_workflow_one_on_each_wiring_are_not_started(self):
        rules = shared(api_block="", docs=docs_line(watch="    watch: docs-watch.yml\n"))
        # api on the new wiring; docs's watch still waits for workflow_run.
        workflows = {".github/workflows/release-watch.yml": NEW_WATCH, ".github/workflows/docs-watch.yml": OLD_WATCH,
                     ".github/workflows/deploy.yml": releasing_both()}
        gh = self.wired_hub(rules, workflows)
        gh.jobs[77] = BOTH_RELEASED
        opener, texts = self.ticking(gh, dict(ENV))
        self.assertEqual(opener.requests, [], texts)
        (method, path, body), = gh.sent
        words = " ".join(body["body"].split())
        self.assertIn("line docs (this line), whose watch runs in a workflow of its own (docs-watch.yml) that its release does not start itself", words)
        self.assertNotIn("line api,", words)                   # api's release starts its watch: not a reason
        # Both on the new wiring: started, with the workflow's own token.
        workflows[".github/workflows/docs-watch.yml"] = wired("starter/factory-release-watch.yml", "docs")
        gh = self.wired_hub(rules, workflows)
        gh.jobs[77] = BOTH_RELEASED
        opener, texts = self.ticking(gh, dict(ENV), times=1)
        self.assertEqual([credential(r) for r in opener.requests], ["own"], texts)
        self.assertEqual(gh.sent, [])

    def test_a_supplied_token_starts_with_that_token_whatever_the_wiring_and_reads_nothing(self):
        for watch_text in (NEW_WATCH, OLD_WATCH):
            gh = self.wired_hub(watched(), {".github/workflows/release-watch.yml": watch_text, ".github/workflows/deploy.yml": NEW_RELEASE})
            opener, texts = self.ticking(gh, {**ENV, waiting.TIMER_TOKEN: GIVEN, "GITHUB_ACTIONS": "true"})
            self.assertEqual([credential(r) for r in opener.requests], ["given"], texts)
            self.assertEqual(gh.read, [])

    def test_nothing_is_read_when_nothing_is_due(self):
        gh = self.wired_hub(watched("    batch: {at_most: 5}\n"), {".github/workflows/release-watch.yml": NEW_WATCH, ".github/workflows/deploy.yml": NEW_RELEASE})
        opener, texts = self.ticking(gh, dict(ENV), times=1)
        self.assertEqual((opener.requests, gh.read), ([], []), texts)

    def test_batch_inside_a_workflow_starts_a_line_on_the_new_wiring_and_refuses_one_on_the_old(self):
        line = LINED.replace("    workflow: deploy.yml\n", WATCH_LINE) + "    batch: {}\n"
        for watch_text, want in ((NEW_WATCH, (0, ["own"])), (OLD_WATCH, (1, []))):
            gh = WiredHub(line, {".github/workflows/release-watch.yml": watch_text, ".github/workflows/deploy.yml": NEW_RELEASE})
            out, err, opener = io.StringIO(), io.StringIO(), Opener()
            with mock.patch("factory.connector.connect", return_value=(gh, config.parse(gh.rules))), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = waiting.main("batch", "api", False, {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t0ken", "GITHUB_ACTIONS": "true"},
                                    opener=opener, now=at(NOW))
            self.assertNotIn("t0ken", out.getvalue() + err.getvalue())
            self.assertEqual((code, [credential(r) for r in opener.requests]), want, err.getvalue())
            if code:
                self.assertIn("move each line named to the wiring in which the release starts its own watch", " ".join(err.getvalue().split()))


class Workflow(unittest.TestCase):
    def test_the_reusable_timer_asks_only_for_what_it_needs(self):
        text = (ROOT / ".github" / "workflows" / "release-timer.yml").read_text()
        for part in ("workflow_call:", "  contents: read\n", "  actions: write", "  issues: write", "python3 -m factory.release timer"):
            self.assertIn(part, text)
        self.assertNotIn("\n  schedule:", text)       # the schedule is the project's own workflow's
        self.assertNotIn("pull-requests", text)

    def test_the_timers_token_is_optional_and_reaches_only_the_step_that_starts_the_release(self):
        text = (ROOT / ".github" / "workflows" / "release-timer.yml").read_text()
        self.assertIn("    secrets:\n      timer_token:\n", text)
        self.assertIn("        required: false\n\npermissions:", text)
        self.assertEqual(text.count("secrets.timer_token"), 1)
        self.assertIn("          FACTORY_TIMER_TOKEN: ${{ secrets.timer_token }}", text)
        for part in ("one scheduled run in six", "7 to 9 hours apart", "cannot be kept by GitHub's schedule alone", "gh workflow run"):
            self.assertIn(part, " ".join(text.replace("#", " ").split()))


class Leftovers(unittest.TestCase):
    def test_only_a_positive_whole_number_is_a_run_under_way(self):
        from test_batch import merge, settings
        for under in (0, -3, True, 2.0, "5", None):
            facts = merge(waiting=8, **{"event": batch.ASKED})
            facts["under_way"] = under
            self.assertNotEqual(batch.answer(settings(), facts, at(NOW))["code"], batch.IN_PROGRESS, under)
        facts = merge(waiting=8)
        facts["under_way"] = 12
        self.assertEqual(batch.answer(settings(), facts, at(NOW))["code"], batch.IN_PROGRESS)

    def test_batch_says_only_what_is_known_when_github_cannot_be_reached(self):
        from test_batch_start import AskForABatch
        code, out, err, opener = AskForABatch.run_command(self, "batch", WaitHub(), opener=Opener(fail=urllib.error.URLError("down")))
        self.assertEqual((code, len(opener.requests)), (1, 1))
        self.assertIn("it is not known whether this was done", err)
        self.assertNotIn("Not started", err)
        code, out, err, opener = AskForABatch.run_command(self, "batch", WaitHub(), opener=Opener(fail=http(403)))
        self.assertIn("Not started: GitHub refused", err)

    def test_the_guide_says_to_move_both_pins_together_and_names_the_limits(self):
        text = " ".join((ROOT / "docs" / "BATCHING.md").read_text().split())
        for part in ("30 most recent runs", "waiting for an approval", "A person's start still goes", "move both pins together",
                     "60 days", "workflow's own token", "Do not batch a line without the timer",
                     "would not be watched", "limited to this one repository", "Actions: read and write", "It expires.",
                     "starts the release with the workflow's own token instead", "one scheduled run in six", "7 to 9 hours apart",
                     "cannot be kept by GitHub's schedule alone", "gh workflow run <your timer workflow>", "A run started this way is an ordinary run",
                     "Keep GitHub's schedule as a fallback only", "do not depend on any clock"):
            self.assertIn(part, text)
        self.assertNotIn("hosted floor", text.lower())


if __name__ == "__main__":
    unittest.main()
