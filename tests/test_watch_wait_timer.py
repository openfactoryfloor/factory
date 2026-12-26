"""The watch that waits behind a wait timer (v0.124.0; docs/WATCH.md, "Waiting without holding a machine";
starter/factory-release-watch-wait-timer.yml). A first job proves the release and looks; a chain of legs, each behind a
GitHub environment's wait timer, looks once each; a last job tells a person when the legs did not all run. The watch's
answer lands where the default's does, it is never shorter than it says, and it is never told as well without having
looked. Against the made-up GitHub of the other watch tests; nothing reaches the network."""
import contextlib
import datetime
import io
import json
import math
import os
import pathlib
import shlex
import tempfile
import unittest
from unittest import mock

import yaml

from factory import watch
from tests.test_release import GO, LAST
from tests.test_watch import Clock, N, U, W, looks
from tests.test_watch_start import NOW, OWN, Hub, env_for, released

ROOT = pathlib.Path(__file__).resolve().parents[1]
STARTER = ROOT / "starter/factory-release-watch-wait-timer.yml"
PLAIN = ROOT / "starter/factory-release-watch.yml"
OF = {"id": 77, "number": 77, "head": LAST, "at": "2026-01-15T11:58:00Z", "url": "https://github.test/runs/77"}     # as the made-up GitHub has it
BEGAN = NOW.timestamp()
ARGS = ["--line", "api", "--check", "check-live", "--undo", "undo-it", "--release-run", "77", "--minutes", "30", "--every", "5", "--legs", "6"]


def load(path):
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["on"] = data.pop(True, data.get("on"))      # YAML 1.1 reads the key `on` as true
    return data


def state(of=OF, began=BEGAN):
    return json.dumps({"of": of, "began": began}, sort_keys=True)


class Run(Hub):
    """The made-up GitHub, also serving this watch run's own jobs and the notices on them."""

    def __init__(self, *a, own_jobs=None, notes=None, **k):
        super().__init__(*a, **k)
        self.own_jobs, self.notes = own_jobs or [], notes or {}

    def get(self, path):
        if path.startswith("actions/runs/500/jobs"):
            return {"jobs": self.own_jobs}
        if path.startswith("check-runs/"):
            return self.notes.get(int(path.split("/")[1]), [])
        return super().get(path)


def go(look, extra=(), args=ARGS, at=NOW, gh=None):
    """One job of the watch. Returns (exit code, the hub, what it said, the looks, what it handed on, the sleeps)."""
    first = released()
    gh = gh or Run(runs=[first], jobs={77: GO}, watches=[OWN])
    gh.without_this_run = True
    gh.one = {77: first}
    clock = Clock()
    with tempfile.TemporaryDirectory() as tmp:
        output = os.path.join(tmp, "out")
        open(output, "w").close()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), mock.patch.dict(watch.EXTRA, clear=True):
            code = watch.main([*args, *extra], env_for(tmp, GITHUB_OUTPUT=output), look, clock, clock.sleep, gh, now=lambda: at)
        handed = open(output).read()
    return code, gh, out.getvalue(), look.calls, handed, clock


class TheFirstJob(unittest.TestCase):
    def test_well_it_hands_on_what_it_proved_and_tells_nothing_yet(self):
        code, gh, said, calls, handed, _ = go(looks(W))
        self.assertEqual((code, calls, gh.sent), (0, ["check-live"], []))
        self.assertNotIn("::notice", said)                                  # the watch has not ended
        lines = dict(line.split("=", 1) for line in handed.splitlines())
        self.assertEqual(lines["go"], "yes")
        self.assertEqual(watch.handed_on(lines["state"]), {"of": OF, "began": BEGAN})

    def test_gone_wrong_at_once_ends_it_there_exactly_as_the_default_does(self):
        code, gh, said, calls, handed, _ = go(looks(N, N, W, W))
        self.assertEqual((code, calls), (1, ["check-live", "check-live", "undo-it", "check-live"]))
        self.assertNotIn("go=yes", handed)
        self.assertIn(f"::notice title={watch.NOTICE}::line=api outcome=undone run=77", said)
        self.assertIn(f"After `{LAST[:7]}` was released", gh.sent[0][2]["body"])

    def test_a_doubt_is_followed_up_on_the_same_machine(self):
        code, gh, said, calls, handed, clock = go(looks(N, W))
        self.assertEqual((code, calls), (0, ["check-live", "check-live"]))
        self.assertIn("go=yes", handed)

    def test_legs_that_do_not_agree_with_the_minutes_refuse_to_start(self):
        for extra in (["--legs", "5"], ["--legs", "7"], ["--every", "10"]):
            args = [a for a in ARGS]
            for flag, value in zip(extra[::2], extra[1::2]):
                args[args.index(flag) + 1] = value
            code, gh, said, calls, handed, _ = go(looks(W), args=args)
            with self.subTest(extra=extra):
                self.assertEqual((code, calls, handed), (2, [], ""))
                self.assertIn("NOTHING IS BEING WATCHED", said)
        without_run = [a for a in ARGS if a not in ("--release-run", "77")]
        self.assertEqual(go(looks(W), args=without_run)[0], 2)
        self.assertEqual(go(looks(W), extra=["--leg", "2"])[0], 2)          # a leg needs what the first job handed on


class ALeg(unittest.TestCase):
    def leg(self, k, look, at=None, given=None):
        at = at or datetime.datetime.fromtimestamp(BEGAN + k * 300 + 60, datetime.timezone.utc)     # on time: a timer of 5 minutes, and a minute's set-up
        return go(look, ["--leg", str(k), "--state", given if given is not None else state()], at=at)

    def test_a_leg_before_the_last_looks_once_and_tells_nothing(self):
        code, gh, said, calls, handed, clock = self.leg(3, looks(W))
        self.assertEqual((code, calls, gh.sent), (0, ["check-live"], []))
        self.assertNotIn("::notice", said)
        self.assertNotIn("::warning", said)
        self.assertEqual(watch.EXTRA, {})                                   # (cleared after the job; it was set during it)

    def test_the_last_leg_well_ends_the_watch_well_with_the_default_notice(self):
        code, gh, said, calls, handed, _ = self.leg(6, looks(W), at=datetime.datetime.fromtimestamp(BEGAN + 1800 + 30, datetime.timezone.utc))
        self.assertEqual((code, gh.sent), (0, []))
        self.assertIn(f"::notice title={watch.NOTICE}::line=api outcome=well run=77", said)

    def test_a_leg_that_finds_it_wrong_undoes_once_and_tells_as_the_default_does(self):
        code, gh, said, calls, handed, _ = self.leg(4, looks(N, N, W, W))
        self.assertEqual((code, calls), (1, ["check-live", "check-live", "undo-it", "check-live"]))
        self.assertIn("outcome=undone run=77", said)
        self.assertEqual(len(gh.sent), 1)

    def test_could_not_tell_three_times_is_lost_as_before(self):
        code, gh, said, calls, handed, _ = self.leg(2, looks(U, U, U))
        self.assertEqual(code, 1)
        self.assertIn("outcome=lost run=77", said)

    def test_a_leg_started_early_says_so_loudly_and_waits_on_its_machine(self):
        """No timer (a missing environment is made by GitHub with none): the leg starts a minute after the one before."""
        early = datetime.datetime.fromtimestamp(BEGAN + 2 * 60, datetime.timezone.utc)
        with mock.patch.object(watch, "wait_for_leg", wraps=watch.wait_for_leg) as wait:
            code, gh, said, calls, handed, clock = self.leg(2, looks(W), at=early)
        self.assertEqual(code, 0)
        self.assertIn(f"::warning title={watch.TOP_UP}::", said)
        self.assertIn("no wait timer", said)
        due, every = wait.call_args[0][0], wait.call_args[0][1]
        self.assertEqual((due, every), (BEGAN + 600, 5))
        self.assertTrue(any(abs(s - 480) < 1 for s in clock.slept), clock.slept)       # it waited the eight minutes left, on its machine

    def test_the_last_leg_never_ends_it_well_before_the_watchs_minutes(self):
        sleeps = []
        watch.wait_for_leg(watch.leg_time(BEGAN, 6, 6, 5, 30), 5, lambda: BEGAN + 6 * 60, sleeps.append)
        self.assertEqual(sleeps, [1800 - 360])
        self.assertEqual(watch.leg_time(BEGAN, 6, 6, 5, 28), BEGAN + 28 * 60)      # (28 minutes: the last look at 28, not 30)
        self.assertEqual(watch.leg_time(BEGAN, 2, 6, 5, 30), BEGAN + 600)

    def test_a_leg_started_much_later_says_so(self):
        late = datetime.datetime.fromtimestamp(BEGAN + 2 * 300 + 15 * 60, datetime.timezone.utc)
        code, gh, said, calls, handed, _ = self.leg(2, looks(W), at=late)
        self.assertEqual(code, 0)
        self.assertIn("further apart than the watch says", said)

    def test_what_the_first_job_handed_on_must_be_exactly_its_shape(self):
        for given in ("", "not json", "{}", json.dumps({"of": OF}), state(of={**OF, "head": "x"}), state(of={**OF, "extra": 1}),
                      state(began="soon"), state(began=5)):
            with self.subTest(given=given[:40]):
                self.assertIsNone(watch.handed_on(given))
        code, gh, said, calls, handed, _ = self.leg(3, looks(W), given="{}")
        self.assertEqual((code, calls), (1, []))
        self.assertIn("NOTHING MORE IS BEING WATCHED", said)


class TheLastJob(unittest.TestCase):
    def ended(self, own_jobs, notes, given=None):
        gh = Run(runs=[released()], jobs={}, watches=[OWN], own_jobs=own_jobs, notes=notes)
        return go(looks(), ["--legs-ended", "--state", given if given is not None else state()], gh=gh)

    def test_when_a_look_ended_the_watch_it_has_told_and_nothing_more_is_done(self):
        jobs = [{"id": 1, "name": "watch", "conclusion": "success"}, {"id": 4, "name": "looks (3)", "conclusion": "failure"},
                {"id": 5, "name": "looks (4)", "conclusion": "cancelled"}]
        notes = {4: [{"title": watch.NOTICE, "message": "line=api outcome=undone run=77"}]}
        code, gh, said, calls, handed, _ = self.ended(jobs, notes)
        self.assertEqual((code, gh.sent), (0, []))

    def test_a_look_that_did_not_run_to_the_end_is_told_as_a_watch_that_failed_never_well(self):
        for jobs, notes in (([{"id": 4, "name": "looks (3)", "conclusion": "failure"}], {}),                  # crashed, no notice
                            ([{"id": 4, "name": "looks (3)", "conclusion": "cancelled"}], {}),                # out of time
                            ([{"id": 4, "name": "looks (1)", "conclusion": "failure"}],
                             {4: [{"title": watch.NOTICE, "message": "line=docs outcome=undone"}]}),         # another line's notice
                            ([], {})):                                                                      # never started
            with self.subTest(jobs=jobs):
                code, gh, said, calls, handed, _ = self.ended(jobs, notes)
                self.assertEqual(code, 1)
                self.assertIn(f"::notice title={watch.NOTICE}::line=api outcome=lost run=77", said)
                self.assertNotIn("outcome=well", said)
                self.assertEqual(len(gh.sent), 1)
                self.assertIn("did not all run to the end", gh.sent[0][2]["body"])
                self.assertIn("Nothing was undone", gh.sent[0][2]["body"])

    def test_with_what_was_handed_on_lost_it_still_tells(self):
        code, gh, said, calls, handed, _ = self.ended([], {}, given="")
        self.assertEqual(code, 1)
        self.assertIn("outcome=lost", said)
        self.assertEqual(len(gh.sent), 1)


def command(step: dict) -> list:
    return shlex.split(step["run"].replace("\n", " "))


class TheStarter(unittest.TestCase):
    def setUp(self):
        self.flow = load(STARTER)
        self.jobs = self.flow["jobs"]

    def test_it_is_started_and_named_as_the_default_so_the_release_and_the_timer_know_it(self):
        plain = load(PLAIN)
        self.assertEqual((self.flow["name"], self.flow["run-name"], self.flow["on"]), (plain["name"], plain["run-name"], plain["on"]))
        self.assertTrue(watch.dispatchable(self.flow))
        self.assertIn("inputs.release_run", self.flow["run-name"])

    def test_the_chain(self):
        looks_job, first, ended, tell = self.jobs["looks"], self.jobs["watch"], self.jobs["ended"], self.jobs["tell"]
        self.assertEqual(looks_job["environment"], "factory-watch-wait")
        self.assertNotIn("environment", first)                              # the first look at once
        self.assertEqual((looks_job["strategy"]["max-parallel"], looks_job["strategy"]["fail-fast"]), (1, True))
        self.assertEqual((looks_job["needs"], looks_job["if"]), ("watch", "needs.watch.outputs.go == 'yes'"))
        self.assertEqual(first["outputs"], {"go": "${{ steps.look.outputs.go }}", "state": "${{ steps.look.outputs.state }}"})
        self.assertEqual(ended["needs"], ["watch", "looks"])
        self.assertEqual(ended["if"], "${{ !cancelled() && needs.watch.outputs.go == 'yes' && needs.looks.result != 'success' }}")
        self.assertEqual(ended["permissions"]["checks"], "read")
        self.assertEqual(tell["needs"], ["watch", "looks", "ended"])
        for name in ("watch", "looks", "ended"):
            self.assertIn(f"needs.{name}.result == 'failure'", tell["if"])
        self.assertIn("github.triggering_actor == 'github-actions[bot]'", tell["if"])

    def test_the_numbers_agree_everywhere(self):
        said = {}
        for name in ("watch", "looks", "ended"):
            words = command(self.jobs[name]["steps"][-1])
            said[name] = {flag: words[words.index(flag) + 1] for flag in ("--minutes", "--every", "--legs", "--line")}
        self.assertEqual(said["watch"], said["looks"])
        self.assertEqual(said["watch"], said["ended"])
        minutes, every, legs = float(said["watch"]["--minutes"]), float(said["watch"]["--every"]), int(said["watch"]["--legs"])
        self.assertEqual(legs, math.ceil(minutes / every))
        self.assertEqual(self.jobs["looks"]["strategy"]["matrix"]["look"], list(range(1, legs + 1)))
        self.assertIn("--leg", command(self.jobs["looks"]["steps"][-1]))
        self.assertIn("--legs-ended", command(self.jobs["ended"]["steps"][-1]))
        self.assertIn('tick "Wait timer" and set it to 5 minutes', STARTER.read_text().replace("\n# ", " "))

    def test_the_comment_says_what_only_the_owner_can_do_and_where_it_cannot_be_done(self):
        text = STARTER.read_text()
        for words in ("Settings, Environments, New environment", "`factory-watch-wait`", "GitHub Free", "Pro, Team and Enterprise"):
            self.assertIn(words, text)

    def test_the_guide_gives_the_same_minutes(self):
        guide = (ROOT / "docs/COST.md").read_text()
        self.assertIn("| On its machine (`factory-release-watch.yml`, the default) | about 31 to 35 |", guide)
        self.assertIn("| Behind a wait timer (`factory-release-watch-wait-timer.yml`) | about 7 to 8 |", guide)
        self.assertIn("usually a second or two within that job's minute; at most about a minute", guide)
        self.assertIn("watch-wait-timer", (ROOT / "docs/SETUP_RELEASE.md").read_text())
        self.assertIn("## Waiting without holding a machine", (ROOT / "docs/WATCH.md").read_text())


if __name__ == "__main__":
    unittest.main()
