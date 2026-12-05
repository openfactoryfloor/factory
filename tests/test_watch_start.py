"""The release starts its own watch (`workflow_dispatch`), so that every release is watched however it was started:
GitHub starts no `workflow_run` workflow for a run a workflow's own token started. The job that starts it can do
nothing else; a release whose watch cannot be started ends red and tells a person; a watch started by anyone with
any run id proves what it was given before it does anything; and two watches on one release become one."""
import contextlib
import datetime
import io
import os
import pathlib
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

import yaml

from factory import release, watch
from tests.test_release import GO, HEAD, HELD, LAST, OTHER, WORKFLOW, Command, run_of
from tests.test_watch import Clock, N, W, looks
from tests.test_watch_apart import LINE, Apart, done

ROOT = pathlib.Path(__file__).resolve().parents[1]
SHA = "0123456789abcdef0123456789abcdef01234567"
NOW = datetime.datetime(2026, 1, 15, 12, 0, 0, tzinfo=datetime.timezone.utc)
BEGAN, ENDED = "2026-01-15T11:50:00Z", "2026-01-15T11:58:00Z"     # the release run (77): started, finished
WATCH_PATH = ".github/workflows/release-watch.yml"


def load(path):
    data = yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))
    data["on"] = data.pop(True, data.get("on"))      # YAML 1.1 reads the key `on` as true
    return data


def released(ident=77, at=ENDED, began=BEGAN, **over):
    return done(ident=ident, at=at, run_started_at=began, **over)


def watch_run(ident, number, of=77, event="workflow_dispatch", branch="main", status="in_progress", conclusion=None, made="2026-01-15T11:57:00Z", updated=None):
    return {"id": ident, "run_number": number, "display_title": watch.RUN_NAME + str(of), "event": event, "head_branch": branch,
            "status": status, "conclusion": conclusion, "created_at": made, "updated_at": updated or made}


OWN = watch_run(500, 10)        # this watch: started by the release's last job, while the release run was still going


class Hub(Apart):
    """`one[id]` may be a list: what GitHub says of that run each time it is asked, the last repeated."""

    def get(self, path):
        if path.startswith("actions/runs/") and "/jobs" not in path:
            self.asked.append(path)
            said = self.one[int(path.split("/")[2])]
            if isinstance(said, list):
                return said.pop(0) if len(said) > 1 else said[0]
            return said
        return super().get(path)


def env_for(tmp, **over):
    return {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t", "GITHUB_SHA": HEAD, "GITHUB_RUN_ID": "500",
            "GITHUB_STEP_SUMMARY": os.path.join(tmp, "sum"), "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
            "GITHUB_WORKFLOW_REF": "example/shop/" + WATCH_PATH + "@refs/heads/main", **over}


def started(look, release_run="77", runs=None, jobs=None, watches=None, one=None, now=NOW, **over):
    """A watch started by `workflow_dispatch` for run `release_run`. Returns (exit code, the hub, what it said, looks)."""
    first = released()
    gh = Hub(runs=[first] if runs is None else runs, jobs={77: GO} if jobs is None else jobs, watches=[OWN] if watches is None else watches)
    gh.without_this_run = True                       # the watch's own run is not one of the release workflow's
    gh.one = {77: first} if one is None else one
    clock = Clock()
    with tempfile.TemporaryDirectory() as tmp:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), mock.patch.dict(watch.EXTRA, clear=True):
            code = watch.main(["--line", "api", "--check", "check-live", "--undo", "undo-it", "--release-run", release_run],
                              env_for(tmp, **over), look, clock, clock.sleep, gh, now=lambda: now)
    return code, gh, out.getvalue(), look.calls


class Proved(unittest.TestCase):
    def test_the_newest_recent_release_is_watched_and_its_notice_names_it(self):
        code, gh, said, calls = started(looks(W))
        self.assertEqual((code, gh.sent), (0, []))
        self.assertTrue(calls)
        self.assertIn(f"::notice title={watch.NOTICE}::line=api outcome=well run=77", said)

    def test_gone_wrong_is_undone_as_before(self):
        code, gh, said, calls = started(looks(N, N, W, W))
        self.assertEqual((code, calls), (1, ["check-live", "check-live", "undo-it", "check-live"]))
        self.assertIn(f"After `{LAST[:7]}` was released", gh.sent[0][2]["body"])

    def test_it_waits_for_the_release_run_that_started_it_to_finish(self):
        going = released(status="in_progress", conclusion=None)
        code, gh, said, calls = started(looks(W), one={77: [going, going, released()]})
        self.assertEqual(code, 0)
        self.assertIn("outcome=well run=77", said)

    def test_a_release_run_that_never_finishes_is_not_watched_and_the_run_is_red(self):
        code, gh, said, calls = started(looks(W), one={77: [released(status="in_progress", conclusion=None)]})
        self.assertEqual((code, calls, gh.sent), (1, [], []))
        self.assertIn("NOTHING IS BEING WATCHED", said)
        self.assertNotIn("::notice", said)


class Refused(unittest.TestCase):
    """Each of these does nothing: no look, no undo, no issue, no notice that the record would read."""

    def nothing(self, code, gh, said, calls, want):
        self.assertEqual((code, calls, gh.sent), (want, [], []), said)
        self.assertNotIn("::notice", said)

    def test_a_run_that_is_not_a_plain_number(self):
        for bad in ("abc", "0123", "-1", "77 ", "", "1e5", "7" * 21, "77;rm"):
            code, gh, said, calls = started(looks(W), release_run=bad)
            self.nothing(code, gh, said, calls, 2)
            self.assertFalse(gh.asked, bad)

    def test_a_run_that_released_nothing_or_is_not_this_lines_release(self):
        nothing = [GO[0], {**GO[1], "steps": [{"name": release.NOTHING_STEP, "conclusion": "success"}]}]
        for run, jobs in ((released(), HELD), (released(), nothing), (released(conclusion="failure"), GO), (released(head_branch="other"), GO),
                          (released(event="pull_request"), GO), (released(path=".github/workflows/other.yml"), GO),
                          (released(repository={"full_name": "someone/else"}), GO)):
            code, gh, said, calls = started(looks(W), runs=[run], jobs={77: jobs}, one={77: run})
            self.nothing(code, gh, said, calls, 0)

    def test_an_older_release(self):
        later = released(ident=78, sha=HEAD, at="2026-01-15T11:59:00Z", began="2026-01-15T11:58:30Z")
        code, gh, said, calls = started(looks(W), runs=[released(), later], jobs={77: GO, 78: GO})
        self.nothing(code, gh, said, calls, 0)
        self.assertIn("not line api's newest release", said)
        # An older run started again after it is a later release too: the gate reads "last" by start.
        again = released(ident=70, sha=HEAD, at="2026-01-15T11:59:00Z", began="2026-01-15T11:58:30Z")
        self.nothing(*started(looks(W), runs=[released(), again], jobs={77: GO, 70: GO}), 0)
        # A later run that did not release, or has not finished, leaves this the newest.
        for run, jobs in ((later, HELD), ({**later, "status": "in_progress", "conclusion": None}, GO)):
            self.assertEqual(started(looks(W), runs=[released(), run], jobs={77: GO, 78: jobs})[0], 0)
            self.assertTrue(started(looks(W), runs=[released(), run], jobs={77: GO, 78: jobs})[3])

    def test_a_release_too_old_to_watch_now_is_red(self):
        code, gh, said, calls = started(looks(W), now=NOW + datetime.timedelta(minutes=watch.RECENT))
        self.nothing(code, gh, said, calls, 1)
        self.assertIn("NOTHING IS BEING WATCHED", said)
        self.assertEqual(started(looks(W), now=NOW + datetime.timedelta(minutes=watch.RECENT - 3))[0], 0)

    def test_a_watch_not_on_the_releasing_branch(self):
        code, gh, said, calls = started(looks(W), GITHUB_REF="refs/heads/someones-branch",
                                        GITHUB_WORKFLOW_REF="example/shop/" + WATCH_PATH + "@refs/heads/someones-branch")
        self.nothing(code, gh, said, calls, 0)
        self.assertFalse([p for p in gh.asked if p.startswith("actions/")])

    def test_a_workflow_the_line_does_not_name_as_its_watch(self):
        code, gh, said, calls = started(looks(W), GITHUB_WORKFLOW_REF="example/shop/.github/workflows/other.yml@refs/heads/main")
        self.nothing(code, gh, said, calls, 2)

    def test_a_watch_workflow_without_the_run_name_cannot_tell_a_second_watch_and_is_red(self):
        code, gh, said, calls = started(looks(W), watches=[{**OWN, "display_title": "release-watch"}])
        self.nothing(code, gh, said, calls, 1)
        self.assertIn("run-name", said)

    def test_what_cannot_be_read_is_red(self):
        for gh_fault in ({"watches": ValueError("x")}, {"watches": []}):
            self.nothing(*started(looks(W), **gh_fault), 1)


class Twice(unittest.TestCase):
    """Two watches for one release: the one numbered later stands down, green."""

    def test_a_second_watch_stands_down(self):
        for first in (watch_run(400, 9), watch_run(400, 9, status="completed", conclusion="success", updated="2026-01-15T11:59:00Z"),
                      watch_run(400, 9, status="completed", conclusion="failure", updated="2026-01-15T11:59:00Z"),
                      watch_run(400, 9, event="workflow_run")):
            code, gh, said, calls = started(looks(N, N, W, W), watches=[first, OWN])
            self.assertEqual((code, calls, gh.sent), (0, [], []), first)
            self.assertIn("This one stands down", said)
            self.assertNotIn("::notice", said)

    def test_runs_that_are_not_a_watch_of_this_release_do_not_count(self):
        for other in (watch_run(400, 9, of=76),                                  # another release's
                      watch_run(600, 11),                                       # numbered after this one: it stands down, not this
                      watch_run(400, 9, branch="someones-branch"),              # another branch's copy of the file
                      watch_run(400, 9, event="push"),
                      watch_run(400, 9, made="2026-01-15T11:40:00Z"),           # an earlier attempt of the release run
                      watch_run(400, 9, status="completed", conclusion="cancelled", updated="2026-01-15T11:59:00Z"),
                      watch_run(400, 9, status="completed", conclusion="success", updated="2026-01-15T11:52:00Z"),   # ended before the release did
                      {**watch_run(400, 9), "display_title": "watch after release run 77 "}):
            code, gh, said, calls = started(looks(W), watches=[other, OWN])
            self.assertEqual(code, 0, other)
            self.assertTrue(calls, other)

    def test_the_old_wiring_watch_stands_down_for_one_the_release_started(self):
        # Half-moved: the release starts the watch, and the watch workflow still also starts on `workflow_run`. The
        # run the release started is always numbered first: it was made before the release run finished.
        late = {**watch_run(600, 11, event="workflow_run"), "display_title": "release-watch"}
        code, gh, said, calls = started(looks(W), watches=[OWN, late], GITHUB_RUN_ID="600", GITHUB_EVENT_NAME="workflow_run")
        self.assertEqual((code, calls), (0, []))
        self.assertIn("This one stands down", said)
        # With no watch started by the release, the old wiring watches exactly as before.
        code, gh, said, calls = started(looks(W), watches=[late], GITHUB_RUN_ID="600", GITHUB_EVENT_NAME="workflow_run")
        self.assertEqual(code, 0)
        self.assertIn("outcome=well run=77", said)
        # And when the list cannot be read, it watches, as it did before there was anything to read.
        code, gh, said, calls = started(looks(W), watches=ValueError("x"), GITHUB_RUN_ID="600", GITHUB_EVENT_NAME="workflow_run")
        self.assertIn("outcome=well run=77", said)

    def test_the_old_wiring_does_not_hold_a_too_old_or_older_release_against_itself(self):
        # Started by GitHub when the release finished: none of the proofs for a watch started by hand are asked.
        later = released(ident=78, sha=HEAD, at="2026-01-15T11:59:00Z", began="2026-01-15T11:58:30Z")
        code, gh, said, calls = started(looks(W), runs=[released(), later], jobs={77: GO, 78: GO}, now=NOW + datetime.timedelta(days=3),
                                        GITHUB_EVENT_NAME="workflow_run", GITHUB_REF="refs/heads/main", GITHUB_WORKFLOW_REF="")
        self.assertEqual(code, 0)
        self.assertIn("outcome=well run=77", said)


# --- the release workflow's side ---

def start_workflow():
    return load(ROOT / ".github/workflows/release-watch-start.yml")


def run_start(env_over, curl_exit=0):
    """Runs the start job's one step as GitHub would, with a stand-in `curl` that writes down what it was asked."""
    step, = start_workflow()["jobs"]["start"]["steps"]
    with tempfile.TemporaryDirectory() as tmp:
        fake = pathlib.Path(tmp, "curl")
        fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >> "{tmp}/asked"\nprintf -- "--\\n" >> "{tmp}/asked"\nexit {curl_exit}\n')
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        env = {"PATH": f"{tmp}:{os.environ['PATH']}", "GH_TOKEN": "t0ken", "WATCH": "release-watch.yml", "GITHUB_REF": "refs/heads/main",
               "GITHUB_RUN_ID": "77", "GITHUB_REPOSITORY": "example/shop", "GITHUB_API_URL": "https://api.github.test", **env_over}
        done_ = subprocess.run(["bash", "-e", "-c", step["run"]], env=env, capture_output=True, text=True)
        asked = pathlib.Path(tmp, "asked").read_text() if pathlib.Path(tmp, "asked").exists() else ""
    return done_.returncode, [a for a in asked.split("--\n") if a]


class StartJob(unittest.TestCase):
    def test_the_release_starter_starts_the_watch_after_production_whatever_started_the_release(self):
        jobs = load(ROOT / "starter/factory-release.yml")["jobs"]
        job = jobs["start-watch"]
        self.assertEqual(job["needs"], "production")
        # Every kind of start (a merge, a person, a batch, the timer), whatever was skipped before production: GitHub's
        # default condition would skip this job whenever any earlier job was skipped.
        self.assertEqual(job["if"], "${{ !cancelled() && needs.production.result == 'success' }}")
        self.assertTrue(watch.starts_if(job["if"]))
        self.assertTrue(job["uses"].startswith("openfactoryfloor/factory/.github/workflows/release-watch-start.yml@"))
        self.assertEqual(job["with"]["watch"], "release-watch.yml")
        self.assertEqual(job["permissions"], {"actions": "write", "contents": "read", "issues": "write"})
        # Production gains nothing, and nothing that holds its credentials starts a workflow.
        self.assertEqual(jobs["production"]["permissions"], {"contents": "read", "issues": "write"})
        self.assertNotIn("dispatches", str(jobs["production"]))

    def test_the_job_that_starts_the_watch_has_actions_write_and_nothing_else(self):
        start = start_workflow()["jobs"]["start"]
        self.assertEqual(start["permissions"], {"actions": "write"})
        self.assertNotIn("if", start)
        self.assertNotIn("needs", start)
        step, = start["steps"]
        self.assertNotIn("uses", step)                   # no checkout, no action: the request and nothing else
        self.assertNotIn("${{", step["run"])             # what it sends comes in through its environment
        self.assertEqual(set(step["env"]), {"GH_TOKEN", "WATCH"})

    def test_each_kind_of_start_sends_one_start_of_the_watch_on_the_releasing_branch_with_this_run(self):
        for event in ("push", "workflow_dispatch"):
            code, asked = run_start({"GITHUB_EVENT_NAME": event})
            self.assertEqual(code, 0)
            self.assertEqual(len(asked), 1)
            self.assertIn("https://api.github.test/repos/example/shop/actions/workflows/release-watch.yml/dispatches", asked[0])
            self.assertIn('{"ref": "main", "inputs": {"release_run": "77"}}', asked[0])
            self.assertIn("POST", asked[0])

    def test_a_start_github_refuses_fails_the_job(self):
        code, asked = run_start({}, curl_exit=22)
        self.assertNotEqual(code, 0)
        self.assertEqual(len(asked), 1)

    def test_what_it_would_send_is_checked_first(self):
        for over in ({"WATCH": "../x.yml"}, {"WATCH": "x.yml; true"}, {"WATCH": "release-watch"}, {"WATCH": ""},
                     {"GITHUB_REF": "refs/tags/v1"}, {"GITHUB_REF": 'refs/heads/a"b'}, {"GITHUB_RUN_ID": "7a"}):
            code, asked = run_start(over)
            self.assertEqual((code != 0, asked), (True, []), over)

    def test_when_it_cannot_start_the_watch_a_person_is_told_and_the_run_ends_red(self):
        tell = start_workflow()["jobs"]["not-started"]
        self.assertEqual((tell["needs"], tell["if"]), ("start", "always() && needs.start.result != 'success'"))
        self.assertEqual(tell["permissions"], {"contents": "read", "issues": "write"})
        runs = [s.get("run", "") for s in tell["steps"]]
        self.assertIn('python3 -m factory.release failed --line "$LINE" --kind watch-failed', runs)
        # The run is red already: the start job failed. The record then names that job as the one that broke.
        from factory import events
        jobs = [{"name": "start-watch / " + watch.start_job("api"), "conclusion": "failure"}, {"name": "start-watch / factory-release-watch-not-started (api)", "conclusion": "success"}]
        self.assertTrue(events.failed_at(jobs) is None or events.failed_at(jobs).startswith("factory-release-watch-start"))
        self.assertEqual(release.WATCH_NOT_STARTED, watch.KIND)

    def test_the_watch_starter_starts_by_dispatch_only_and_is_named_by_the_release_run(self):
        data = load(ROOT / "starter/factory-release-watch.yml")
        self.assertEqual(list(data["on"]), ["workflow_dispatch"])
        self.assertEqual(data["on"]["workflow_dispatch"]["inputs"]["release_run"]["required"], True)
        self.assertEqual(data["run-name"], watch.RUN_NAME + "${{ inputs.release_run }}")
        step = data["jobs"]["watch"]["steps"][-1]
        self.assertEqual(step["env"]["RELEASE_RUN"], "${{ inputs.release_run }}")
        self.assertNotIn("workflow_run", str(data))


class NotStarted(Command):
    def test_the_issue_says_nothing_is_watching_and_holds_the_line(self):
        from tests.test_watch_apart import RULES
        gh = Apart()
        code, _, text = self.go(gh, "failed", ["--kind", "watch-failed"])
        self.assertEqual(code, 0)
        (method, path, body), = gh.sent
        self.assertEqual((method, path), ("POST", "issues"))
        self.assertIn("its watch could not be started", body["body"])
        self.assertTrue(body["body"].rstrip().endswith(release.wrong_mark("api", "watch-failed")))
        self.assertIn("watch-failed", release.open_actions(gh, "api"))
        self.assertIn("open_action: watch-failed", RULES)            # the rule WATCH.md asks every such line to have
        # The kind every other failure is given is told as before.
        gh = Apart()
        self.go(gh, "failed")
        self.assertIn("left things in", gh.sent[0][2]["body"])


class GateWaits(unittest.TestCase):
    """The gate ties nothing to anything by the `workflow_run` link: it waits while any run of the watch workflow is
    unfinished, while a release run whose gate said go is unfinished (the release starts its watch from that run's
    last job), and for two minutes after any release run finished. So a watch the release started is waited for
    exactly as one `workflow_run` started."""

    def test_a_watch_the_release_started_is_waited_for(self):
        for event in ("workflow_dispatch", "workflow_run"):
            gh = Apart(watches=[{**watch_run(400, 9, event=event), "status": "queued"}], runs=[done()])
            self.assertTrue(release.watch_going(gh, LINE, "88", NOW), event)
        # While the release run is still starting its watch, it is unfinished with its gate's go: waited for.
        starting = done(ident=80, status="in_progress", conclusion=None)
        self.assertTrue(release.watch_going(Apart(runs=[done(), starting], jobs={77: GO, 80: GO[:2]}), LINE, "88", NOW))

    def test_when_it_cannot_tell_it_holds(self):
        why = release.wait_for_watch(Apart(watches=ValueError("x"), runs=[done()]), LINE, "88", 5, lambda: NOW, lambda s: None)
        self.assertIn("could not be found out", why)


IF_LINE = "    if: ${{ !cancelled() && needs.production.result == 'success' }}\n"


class Condition(unittest.TestCase):
    def test_only_the_condition_that_runs_after_any_skipped_job_is_taken(self):
        for good in ("${{ !cancelled() && needs.production.result == 'success' }}", "!cancelled() && needs.production.result == 'success'",
                     "${{!cancelled()  &&  needs.production.result == 'success'}}", "  !cancelled() &&\n needs.production.result == 'success' "):
            self.assertTrue(watch.starts_if(good), good)
        for bad in (None, "", "always()", "success()", "${{ always() }}", "needs.production.result == 'success'",
                    "!cancelled()", "!cancelled() && needs.production.result == 'success' && false",
                    "!cancelled() || needs.production.result == 'success'", "!cancelled() && needs.staging.result == 'success'",
                    "${{ !cancelled() && needs.production.result == 'success' }} extra", True):
            self.assertFalse(watch.starts_if(bad), bad)

    def test_the_starter_with_the_condition_and_without_its_wrapper_is_read_as_starting_its_watch(self):
        case = StartsItself()
        files = case.files()
        bare = files[".github/workflows/deploy.yml"].replace(IF_LINE, "    if: \"!cancelled() && needs.production.result == 'success'\"\n")
        self.assertIn("if: \"!cancelled()", bare)
        self.assertTrue(case.ask({**files, ".github/workflows/deploy.yml": bare})[0])


class StartsItself(unittest.TestCase):
    """`release_starts_watch`: for the batching timer, whether a release it starts with its own token is watched."""

    def files(self, **over):
        files = {".github/workflows/release-watch.yml": (ROOT / "starter/factory-release-watch.yml").read_text(),
                 ".github/workflows/deploy.yml": (ROOT / "starter/factory-release.yml").read_text()}
        files = {k: v.replace("COMMIT", SHA).replace("CHANGE-line-id", "api") for k, v in files.items()}
        files.update(over)
        return files

    def ask(self, files, line=LINE, branch="main"):
        class Reader:
            asked = []

            def raw_file(self, path, ref):
                self.asked.append((path, ref))
                if isinstance(files.get(path), Exception):
                    raise files[path]
                if path not in files:
                    raise OSError("404")
                return files[path]
        reader = Reader()
        return watch.release_starts_watch(reader, line, branch), reader.asked

    def test_the_starters_together_start_the_watch(self):
        said, asked = self.ask(self.files())
        self.assertTrue(said)
        self.assertEqual({ref for _, ref in asked}, {"main"})          # the releasing branch's head
        self.assertTrue(self.ask(self.files(), branch="release/one")[0])
        self.assertEqual(self.ask(self.files(), branch="release/one")[1][0][1], "release%2Fone")

    def test_anything_else_is_no(self):
        files = self.files()
        watch_text, release_text = files[".github/workflows/release-watch.yml"], files[".github/workflows/deploy.yml"]
        old_watch = watch_text.replace("on:\n  workflow_dispatch:\n    inputs:\n      release_run:",
                                       "on:\n  workflow_run:\n    workflows: [release]\n    types: [completed]\n  unused:\n    inputs:\n      release_run:")
        no_job = release_text[:release_text.index("  # THE FACTORY'S, for a line whose watch")]
        for name, over in (("a watch on workflow_run only", {".github/workflows/release-watch.yml": old_watch}),
                           ("no run-name", {".github/workflows/release-watch.yml": watch_text.replace("run-name: watch after release run ${{ inputs.release_run }}", "")}),
                           ("no release_run input", {".github/workflows/release-watch.yml": watch_text.replace("      release_run:", "      other:")}),
                           ("a release without the job", {".github/workflows/deploy.yml": no_job}),
                           ("no if: GitHub skips it after any skipped job", {".github/workflows/deploy.yml": release_text.replace(IF_LINE, "")}),
                           ("another condition", {".github/workflows/deploy.yml": release_text.replace(IF_LINE, "    if: github.event_name == 'push'\n")}),
                           ("always()", {".github/workflows/deploy.yml": release_text.replace(IF_LINE, "    if: always()\n")}),
                           ("the right condition and more", {".github/workflows/deploy.yml": release_text.replace(IF_LINE, IF_LINE.replace(" }}", " && false }}"))}),
                           ("not after production", {".github/workflows/deploy.yml": release_text.replace("  start-watch:\n    needs: production\n", "  start-watch:\n    needs: gate\n")}),
                           ("another watch", {".github/workflows/deploy.yml": release_text.replace("watch: release-watch.yml ", "watch: other.yml ")}),
                           ("another line", {".github/workflows/deploy.yml": release_text.replace("line: api", "line: web")}),
                           ("not YAML", {".github/workflows/deploy.yml": "jobs: [\n"}),
                           ("unreadable", {".github/workflows/release-watch.yml": OSError("net")})):
            self.assertFalse(self.ask({**files, **over})[0], name)
        self.assertFalse(self.ask(files, line={"id": "api", "workflow": "deploy.yml", "watch": None})[0])
        self.assertFalse(self.ask(files, line={"id": "api", "workflow": None, "watch": "release-watch.yml"})[0])


class Record(unittest.TestCase):
    def test_a_watch_the_release_started_is_read_back_by_the_record(self):
        from tests.test_watch_apart import Record as Old, watch_run as finished_watch
        case = Old("test_a_release_undone_by_a_watch_of_its_own_is_released_then_undone")
        from tests import test_release_events as tre
        found, _ = case.events([tre.run(1, tre.A)], {1: [tre.gate(1), tre.go(1)]}, [finished_watch(50, event="workflow_dispatch")],
                               {50: "line=api outcome=undone run=1001"})
        self.assertEqual([e["type"] for e in found], ["shipment.started", "shipment.landed", "shipment.rolled_back"])


if __name__ == "__main__":
    unittest.main()


# --- the second net: the next gate holds when the last release's start-watch job did not run though it should have ---

def filled(path):
    return (ROOT / path).read_text().replace("COMMIT", SHA).replace("CHANGE-line-id", "api")


NEW_WATCH, NEW_RELEASE = filled("starter/factory-release-watch.yml"), filled("starter/factory-release.yml")
STARTED = {"name": "start-watch / " + watch.start_job("api"), "conclusion": "success"}
SKIPPED_START = {"name": "start-watch", "conclusion": "skipped"}              # a calling job GitHub skipped
NOTHING = [GO[0], {**GO[1], "steps": [{"name": release.NOTHING_STEP, "conclusion": "success"}]}, {"name": "production", "conclusion": "skipped"}, SKIPPED_START]
RELEASED = [*GO, STARTED]                                                    # production succeeded, the watch was started
UNSTARTED = [*GO, SKIPPED_START]                                             # production succeeded, start-watch skipped
OWN_SKIP = [*GO[:2], {"name": "production", "conclusion": "skipped"}, SKIPPED_START]   # the gate said go; the project's own `if:` skipped production


def history(*kinds, sha=LAST):
    """Runs 70, 71, ... of the release workflow, oldest first, each with its jobs; all at `sha` unless a pair says."""
    runs, jobs = [], {}
    for n, kind in enumerate(kinds):
        kind, at = kind if isinstance(kind, tuple) else (kind, sha)
        ident = 70 + n
        runs.append(run_of(sha=at, ident=ident, when=f"2026-01-0{1 + n // 10}T00:0{n % 10}:00Z", html_url=f"https://github.test/runs/{ident}", updated_at="2026-01-15T10:00:00Z"))
        jobs[ident] = kind
    return runs, jobs


class SecondNet(Command):
    def decide(self, kinds, watch_file=NEW_WATCH, release_file=NEW_RELEASE, **env):
        from tests.test_release import changed
        runs, jobs = history(*kinds)
        gh = Apart(files=[changed("api/orders.py")], runs=runs, jobs=jobs, watch_file=watch_file, release_file=release_file)
        code, said, text = self.go(gh, **env)
        return said, text, gh

    def healthy(self, kinds, noted=False, **more):
        said, text, gh = self.decide(kinds, **more)
        self.assertEqual("note: whether the last release's watch was started" in text, noted, text)
        self.assertEqual(said, {"go": "true", "outcome": "release"}, (kinds, text))
        self.assertNotIn("did not run", text)
        self.assertNotIn("nothing to start", text)
        return text

    def test_a_healthy_line_is_never_held_by_it(self):
        self.healthy([RELEASED])
        self.healthy([NOTHING])                                  # nothing-to-release is the only release point
        for after in (1, 2, 5):                                  # a watched release, then runs with nothing on the line
            self.healthy([RELEASED] + [NOTHING] * after)
        self.healthy([OWN_SKIP])                                 # the project's own `if:` skipped production
        self.healthy([RELEASED, OWN_SKIP, NOTHING])
        person = [*RELEASED]                                     # a person's release and a batch release show the same jobs
        batch = [GO[0], {**GO[1], "steps": [{"name": release.BATCH_STEP, "conclusion": "success"}]}, GO[2], STARTED]
        self.healthy([person])
        self.healthy([batch, NOTHING])

    def test_a_release_on_the_old_wiring_then_nothing_on_the_new_is_not_held(self):
        from tests.test_watch_apart import OLD_WATCH
        old, new = OTHER, LAST
        runs, jobs = history(([*GO], old), (NOTHING, new), (NOTHING, new))
        from tests.test_release import changed
        gh = Apart(files=[changed("api/orders.py")], runs=runs, jobs=jobs, watch_file={old: OLD_WATCH, new: NEW_WATCH}, release_file=NEW_RELEASE)
        code, said, text = self.go(gh)
        self.assertEqual(said, {"go": "true", "outcome": "release"})
        self.assertIn(("raw", ".github/workflows/release-watch.yml", old), gh.asked)        # it asked about the release, not the nothing runs

    def test_a_release_whose_start_watch_did_not_run_holds_and_names_its_run(self):
        for kinds in ([UNSTARTED], [UNSTARTED, NOTHING, NOTHING], [[*GO]]):    # skipped, or not listed at all
            said, text, gh = self.decide(kinds)
            self.assertEqual(said, {"go": "false", "outcome": "hold"}, kinds)
            body = gh.sent[0][2]["body"]
            self.assertIn("its start-watch job did not run", body)
            self.assertIn("https://github.test/runs/70", body)

    def test_a_release_workflow_with_no_start_watch_beside_a_watch_only_started_by_hand_holds(self):
        bare = NEW_RELEASE[:NEW_RELEASE.index("  # THE FACTORY'S, for a line whose watch")]
        said, text, gh = self.decide([[*GO]], release_file=bare)
        self.assertEqual(said["outcome"], "hold")
        self.assertIn("no start-watch job", gh.sent[0][2]["body"])
        # The same with a watch that also starts on workflow_run: its old trigger may have started one. Not held.
        both = NEW_WATCH.replace("on:\n  workflow_dispatch:", "on:\n  workflow_run:\n    workflows: [release]\n    types: [completed]\n  workflow_dispatch:")
        self.healthy([[*GO]], release_file=bare, watch_file=both)

    def test_what_cannot_be_told_is_a_note_and_never_a_hold(self):
        from tests.test_release import http
        cases = ({"release_file": http(500)}, {"release_file": "jobs: [\n"}, {"watch_file": http(500)},
                 {"release_file": NEW_RELEASE.replace("  production:\n", "  production:\n    name: ship ${{ inputs.release }}\n")},
                 {"release_file": NEW_RELEASE.replace("      line: api\n      watch: release-watch.yml", "      line: ${{ vars.LINE }}\n      watch: release-watch.yml")})
        for more in cases:
            text = self.healthy([UNSTARTED], noted=True, **more)
            self.assertIn("note: whether the last release's watch was started could not be", text)

    def test_a_release_made_where_the_watch_did_not_exist_is_not_asked_about(self):
        self.healthy([UNSTARTED], watch_file=None)

    def test_a_persons_start_is_not_held_by_it(self):
        from tests.test_release import changed
        runs, jobs = history(UNSTARTED)
        gh = Apart(files=[changed("api/orders.py")], runs=runs, jobs=jobs, watch_file=NEW_WATCH, release_file=NEW_RELEASE)
        self.assertEqual(self.go(gh, EVENT="workflow_dispatch", TYPED="release")[1]["go"], "true")


class TwoLines(unittest.TestCase):
    """Two lines released by one workflow, each with its own production and start-watch jobs."""

    RELEASE = """
name: release
on: {push: {branches: [main]}}
jobs:
  production-api: {runs-on: x, steps: [{run: x}]}
  production-web: {runs-on: x, steps: [{run: x}]}
  start-watch-api:
    needs: production-api
    if: ${{ !cancelled() && needs.production-api.result == 'success' }}
    uses: openfactoryfloor/factory/.github/workflows/release-watch-start.yml@%s
    with: {factory_ref: x, line: api, watch: release-watch.yml}
  start-watch-web:
    needs: production-web
    if: ${{ !cancelled() && needs.production-web.result == 'success' }}
    uses: openfactoryfloor/factory/.github/workflows/release-watch-start.yml@%s
    with: {factory_ref: x, line: web, watch: release-watch.yml}
""" % (SHA, SHA)

    def ask(self, line_id, jobs):
        gate = lambda ln: {"name": f"gate-{ln} / " + release.GATE_JOB, "conclusion": "success"}       # noqa: E731
        go = lambda ln, nothing=False: {"name": f"gate-{ln} / " + release.go_job(ln), "conclusion": "success",          # noqa: E731
                                        "steps": [{"name": release.NOTHING_STEP, "conclusion": "success"}] if nothing else []}
        both = [gate("api"), go("api"), gate("web"), go("web", nothing=True), *jobs]
        runs, _ = history(both)
        gh = Apart(runs=runs, jobs={70: both}, watch_file=NEW_WATCH, release_file=self.RELEASE)
        gh.without_this_run = True
        return watch.unwatched(gh, {"id": line_id, "workflow": "deploy.yml", "watch": "release-watch.yml"}, "main", WORKFLOW, None)

    def test_one_released_and_the_other_had_nothing(self):
        released_api = [{"name": "production-api", "conclusion": "success"}, {"name": "production-web", "conclusion": "skipped"},
                        {"name": "start-watch-api / " + watch.start_job("api"), "conclusion": "success"}, {"name": "start-watch-web", "conclusion": "skipped"}]
        self.assertEqual(self.ask("api", released_api), (None, None))
        self.assertEqual(self.ask("web", released_api), (None, None))         # web's only release point is a nothing: passed over
        # api's start skipped though production-api succeeded: held, for api alone.
        broken = [*released_api[:2], {"name": "start-watch-api", "conclusion": "skipped"}, released_api[3]]
        self.assertIn("did not run", self.ask("api", broken)[0])
        self.assertEqual(self.ask("web", broken), (None, None))


class Newest(unittest.TestCase):
    """A hand-started watch reads every later run until it finds a release, however many released nothing."""

    def test_a_newer_release_behind_many_runs_that_released_nothing_is_found(self):
        newer = released(ident=78, sha=HEAD, at="2026-01-15T11:59:00Z", began="2026-01-15T11:58:10Z")
        quiet = [released(ident=n, sha=HEAD, at="2026-01-15T11:59:30Z", began=f"2026-01-15T11:59:{n - 70:02d}Z") for n in range(79, 110)]
        jobs = {77: GO, 78: GO, **{n: HELD for n in range(79, 110)}}
        code, gh, said, calls = started(looks(W), runs=[released(), newer, *quiet], jobs=jobs)
        self.assertEqual((code, calls), (0, []))
        self.assertIn("not line api's newest release", said)
        # Runs that did not succeed cost no reading.
        failed = [{**r, "conclusion": "failure"} for r in quiet]
        code, gh, said, calls = started(looks(W), runs=[released(), newer, *failed], jobs=jobs)
        self.assertFalse([p for p in gh.asked if any(f"actions/runs/{n}/jobs" in p for n in range(79, 110))])

    def test_a_release_no_longer_in_githubs_list_cannot_be_told_newest(self):
        later = [released(ident=n, sha=HEAD, at="2026-01-15T11:59:30Z", began="2026-01-15T11:59:00Z") for n in range(78, 90)]
        code, gh, said, calls = started(looks(W), runs=later, jobs={77: GO, **{n: HELD for n in range(78, 90)}})
        self.assertEqual((code, calls, gh.sent), (1, [], []))
        self.assertIn("too many runs", said)
