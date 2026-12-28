"""Batched releases (docs/BATCHING.md): the settings, the answer to "should a release start now?", the command that
asks it, and that a run which waited is never taken for a release."""
import contextlib
import datetime
import io
import os
import pathlib
import tempfile
import unittest
import urllib.error
from unittest import mock

from factory import batch, config, events, release, release_gate as rg, risk
import made_up_http as httperror

ROOT = pathlib.Path(__file__).resolve().parent.parent
UTC = datetime.timezone.utc
LAST, C1, C2, HEAD = "a" * 40, "1" * 40, "2" * 40, "b" * 40
WORKFLOW = ".github/workflows/deploy.yml"
BASE = """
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
"""


def rules(block: str) -> str:
    """The base file with `block` (already indented under the line) added to the line."""
    return BASE + block


def line_of(block: str) -> dict:
    return rg.lines(config.parse(rules(block)))[0]


def settings(**over) -> dict:
    return {**config.BATCH_DEFAULTS, **over}


def at(text: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))


def merge(waiting=1, oldest="2026-12-04T09:00:00Z", level=risk.CODE, runs_since=2, **over) -> dict:
    return {"event": rg.MERGE, "trouble": None, "waiting": waiting, "oldest": at(oldest) if oldest else None, "level": level, "runs_since": runs_since, **over}


WEEKDAYS = {"days": ["mon", "tue", "wed", "thu", "fri"], "from": 8 * 60, "to": 18 * 60, "timezone": "Europe/London"}
NOW = at("2026-12-04T10:00:00Z")          # a Friday, 10:00 in London (GMT)


def codes(answer) -> list[str]:
    return [r["code"] for r in answer["reasons"]]


# ── the settings ────────────────────────────────────────────────────────────────────────────────────────────────

class Settings(unittest.TestCase):
    def refused(self, block: str, words: str):
        with self.assertRaises(rg.GateError) as caught:
            line_of(block)
        self.assertIn(words, str(caught.exception))

    def test_a_line_without_the_block_has_no_batch_and_reads_as_it_always_did(self):
        line = line_of("")
        self.assertIsNone(line["batch"])
        self.assertEqual(set(line), {"id", "feeds", "gate", "workflow", "watch", "release_input", "batch"})

    def test_an_empty_block_takes_every_default(self):
        self.assertEqual(line_of("    batch: {}\n")["batch"], {"at_most": 8, "no_longer_than": 4, "alone": "high", "staging": "together", "hours": None})

    def test_every_setting_given_is_read(self):
        found = line_of("""    batch:
      at_most: 3
      no_longer_than: 24
      alone: code
      staging: each
      hours:
        days: [fri, mon]
        from: "08:30"
        to: "24:00"
        timezone: Europe/London
""")["batch"]
        self.assertEqual(found, {"at_most": 3, "no_longer_than": 24, "alone": "code", "staging": "each",
                                 "hours": {"days": ["mon", "fri"], "from": 510, "to": 1440, "timezone": "Europe/London"}})

    def test_the_key_with_nothing_after_it_is_refused_not_taken_as_absent(self):
        self.refused("    batch:\n", "must be a mapping")

    def test_a_block_that_is_not_a_mapping_is_refused(self):
        for value in ("true", "8", "[at_most]", "on"):
            self.refused(f"    batch: {value}\n", "must be a mapping")

    def test_an_unknown_key_is_refused(self):
        self.refused("    batch: {at_most: 3, at_least: 2}\n", "does not know: at_least")
        self.refused("    batch: {At_most: 3}\n", "does not know: At_most")

    def test_numbers_must_be_whole_positive_and_bounded(self):
        for key, most in (("at_most", config.BATCH_MOST), ("no_longer_than", config.BATCH_LONGEST)):
            for value in ("0", "-1", "2.5", "true", "false", '"8"', str(most + 1), "null"):
                self.refused(f"    batch: {{{key}: {value}}}\n", f"{key} must be a whole number from 1 to {most}")
            self.assertEqual(line_of(f"    batch: {{{key}: 1}}\n")["batch"][key], 1)
            self.assertEqual(line_of(f"    batch: {{{key}: {most}}}\n")["batch"][key], most)

    def test_a_batch_can_never_gather_more_changes_than_the_gate_looks_back_through(self):
        self.assertLess(config.BATCH_MOST, batch.WINDOW)
        self.assertLess(batch.WINDOW, release.MAX_RUNS)
        self.assertEqual(batch.GATE_RUNS, release.MAX_RUNS)

    def test_alone_takes_the_levels_of_risk_the_factory_has_above_none(self):
        for value in ("code", "high"):
            self.assertEqual(line_of(f"    batch: {{alone: {value}}}\n")["batch"]["alone"], value)
        for value in ("none", "High", "medium", "[high]", "true", "null"):
            self.refused(f"    batch: {{alone: {value}}}\n", "alone must be a level of risk, code or high")

    def test_staging_is_together_or_each(self):
        for value in ("together", "each"):
            self.assertEqual(line_of(f"    batch: {{staging: {value}}}\n")["batch"]["staging"], value)
        for value in ("Each", "always", "true", "null"):
            self.refused(f"    batch: {{staging: {value}}}\n", "staging must be `together`")

    def hours(self, **over) -> str:
        given = {"days": "[mon, tue]", "from": '"08:00"', "to": '"18:00"', "timezone": "Europe/London", **over}
        return "    batch:\n      hours:\n" + "".join(f"        {k}: {v}\n" for k, v in given.items() if v is not None)

    def test_hours_need_every_part(self):
        for key in ("days", "from", "to", "timezone"):
            self.refused(self.hours(**{key: None}), f"needs `{key}`")
        self.refused("    batch: {hours: weekdays}\n", "hours must be a mapping")
        self.refused(self.hours(weekends="[sat]"), "does not know: weekends")

    def test_days_are_named_each_once(self):
        for days in ("[]", "[monday]", "[Mon]", "[mon, mon]", "mon", "[1]"):
            self.refused(self.hours(days=days), "days must be a list of days, each once")
        self.assertEqual(line_of(self.hours(days="[sun, sat, mon]"))["batch"]["hours"]["days"], ["mon", "sat", "sun"])

    def test_a_time_must_be_quoted_and_real(self):
        # Unquoted, YAML reads 18:00 as the number 1080: the message says so.
        self.refused(self.hours(to="18:00"), "YAML reads it as a number")
        for value in ('"8:00"', '"25:00"', '"12:60"', '"noon"', '"08:00:00"', "8"):
            self.refused(self.hours(to=value), "must be a time of day in quotes")
        self.refused(self.hours(**{"from": '"24:00"'}), "from must be a time of day")
        self.assertEqual(line_of(self.hours(**{"from": '"00:00"', "to": '"24:00"'}))["batch"]["hours"]["to"], 1440)

    def test_a_window_with_no_length_is_refused(self):
        self.refused(self.hours(**{"from": '"09:00"', "to": '"09:00"'}), "the same time")

    def test_a_window_that_crosses_midnight_is_refused_and_says_so(self):
        self.refused(self.hours(**{"from": '"22:00"', "to": '"06:00"'}), "crosses midnight is not read")

    def test_an_unknown_time_zone_is_refused(self):
        for zone in ("Europe/Londinium", "GMT+1", "london", "/etc/localtime", "../../etc/passwd", '""', "localtime", "1"):
            self.refused(self.hours(timezone=zone), "timezone must be a time zone's name")
        for zone in ("UTC", "America/Argentina/Buenos_Aires", "Asia/Kolkata"):
            self.assertEqual(line_of(self.hours(timezone=zone))["batch"]["hours"]["timezone"], zone)


# ── the answer ──────────────────────────────────────────────────────────────────────────────────────────────────

class Answer(unittest.TestCase):
    def ask(self, facts, now=NOW, **over):
        return batch.answer(settings(**over), facts, now)

    def test_a_line_without_the_block_releases_every_merge_as_before(self):
        for facts in (merge(), merge(waiting=0), {"event": rg.PERSON}, {"event": "schedule"}, None):
            said = batch.answer(None, facts, NOW)
            self.assertEqual((said["staging"], said["release"], said["code"]), (True, True, batch.OFF))

    def test_a_persons_start_sends_what_waits_whatever_the_hour(self):
        sunday_night = at("2026-12-06T23:30:00Z")
        said = self.ask({"event": rg.PERSON}, now=sunday_night, hours=WEEKDAYS, staging="together")
        self.assertEqual((said["staging"], said["release"], said["code"]), (True, True, batch.PERSON))

    def test_any_other_start_is_left_to_the_gate_as_today(self):
        for event in ("schedule", "a start by hand, but not by a person (bot)", ""):
            said = self.ask({"event": event}, hours=WEEKDAYS)
            self.assertEqual((said["staging"], said["release"], said["code"]), (True, True, batch.NOT_MERGE), event)

    def test_an_ordinary_merge_waits(self):
        said = self.ask(merge(waiting=3, oldest="2026-12-04T08:30:00Z"))
        self.assertEqual((said["staging"], said["release"], codes(said)), (False, False, [batch.WAITING]))
        self.assertIn("3 changes wait", said["reasons"][0]["text"])
        self.assertIn("1.5 hours", said["reasons"][0]["text"])

    def test_a_release_starts_at_exactly_at_most_and_not_one_before(self):
        self.assertFalse(self.ask(merge(waiting=7), at_most=8)["release"])
        said = self.ask(merge(waiting=8), at_most=8)
        self.assertEqual((said["staging"], said["release"], codes(said)), (True, True, [batch.DUE_COUNT]))
        self.assertTrue(self.ask(merge(waiting=9), at_most=8)["release"])
        self.assertTrue(self.ask(merge(waiting=1), at_most=1)["release"])

    def test_a_release_starts_when_the_oldest_has_waited_exactly_no_longer_than(self):
        self.assertFalse(self.ask(merge(oldest="2026-12-04T06:00:01Z"), no_longer_than=4)["release"])
        said = self.ask(merge(oldest="2026-12-04T06:00:00Z"), no_longer_than=4)
        self.assertEqual((said["release"], codes(said)), (True, [batch.DUE_AGE]))

    def test_a_change_at_the_alone_level_or_above_goes_now(self):
        said = self.ask(merge(level=risk.HIGH), alone="high")
        self.assertEqual((said["release"], codes(said)), (True, [batch.DUE_ALONE]))
        self.assertFalse(self.ask(merge(level=risk.CODE), alone="high")["release"])
        self.assertTrue(self.ask(merge(level=risk.CODE), alone="code")["release"])
        self.assertTrue(self.ask(merge(level=risk.HIGH), alone="code")["release"])
        self.assertFalse(self.ask(merge(level=risk.NONE), alone="code")["release"])

    def test_every_reason_a_batch_is_due_is_given(self):
        said = self.ask(merge(waiting=8, oldest="2026-12-04T01:00:00Z", level=risk.HIGH, runs_since=batch.WINDOW))
        self.assertEqual(codes(said), [batch.DUE_COUNT, batch.DUE_AGE, batch.DUE_ALONE, batch.DUE_WINDOW])

    def test_a_release_starts_before_the_last_release_falls_out_of_the_gates_view(self):
        self.assertFalse(self.ask(merge(runs_since=batch.WINDOW - 1))["release"])
        said = self.ask(merge(runs_since=batch.WINDOW))
        self.assertEqual((said["release"], codes(said)), (True, [batch.DUE_WINDOW]))
        # ...even when nothing on the line waits: the gate then says there is nothing to release, which is a release point.
        self.assertTrue(self.ask(merge(waiting=0, oldest=None, level=risk.NONE, runs_since=batch.WINDOW))["release"])

    def test_nothing_waiting_waits_and_says_so(self):
        said = self.ask(merge(waiting=0, oldest=None, level=risk.NONE))
        self.assertEqual((said["staging"], said["release"], codes(said)), (False, False, [batch.NOTHING_WAITING]))

    def test_staging_each_sends_every_merge_to_staging_and_holds_the_release(self):
        for facts in (merge(), merge(waiting=0, oldest=None, level=risk.NONE)):
            said = self.ask(facts, staging="each")
            self.assertEqual((said["staging"], said["release"]), (True, False))
        self.assertEqual((lambda s: (s["staging"], s["release"]))(self.ask(merge(waiting=8), staging="each")), (True, True))

    def test_staging_together_goes_only_with_the_release(self):
        for facts in (merge(), merge(waiting=8)):
            said = self.ask(facts, staging="together")
            self.assertEqual(said["staging"], said["release"])

    def test_a_due_batch_outside_the_hours_waits_for_them(self):
        saturday = at("2026-12-05T10:00:00Z")
        said = self.ask(merge(waiting=8, oldest="2026-12-05T09:00:00Z"), now=saturday, hours=WEEKDAYS)
        self.assertEqual((said["staging"], said["release"], codes(said)), (False, False, [batch.OUTSIDE_HOURS, batch.DUE_COUNT]))
        self.assertEqual(self.ask(merge(waiting=8), now=saturday, hours=WEEKDAYS, staging="each")["staging"], True)
        self.assertTrue(self.ask(merge(waiting=8), now=NOW, hours=WEEKDAYS)["release"])

    def test_the_hours_start_at_from_and_end_just_before_to(self):
        cases = (("2026-12-04T07:59:59Z", False), ("2026-12-04T08:00:00Z", True), ("2026-12-04T17:59:59Z", True), ("2026-12-04T18:00:00Z", False))
        for when, inside in cases:
            self.assertEqual(batch.in_hours(WEEKDAYS, at(when)), inside, when)
            self.assertEqual(self.ask(merge(waiting=8, oldest="2026-12-04T07:00:00Z"), now=at(when), hours=WEEKDAYS)["release"], inside, when)

    def test_a_window_to_the_end_of_the_day_ends_at_midnight(self):
        late = {**WEEKDAYS, "from": 20 * 60, "to": 24 * 60}
        self.assertTrue(batch.in_hours(late, at("2026-12-04T23:59:59Z")))           # Friday
        self.assertFalse(batch.in_hours(late, at("2026-12-05T00:00:00Z")))          # Saturday, not listed

    def test_the_hours_are_the_zones_own_wall_clock_in_summer_and_winter(self):
        # 08:00 in London is 07:00 UTC in summer (BST) and 08:00 UTC in winter (GMT).
        self.assertTrue(batch.in_hours(WEEKDAYS, at("2026-07-01T07:00:00Z")))
        self.assertFalse(batch.in_hours(WEEKDAYS, at("2026-07-01T06:59:00Z")))
        self.assertFalse(batch.in_hours(WEEKDAYS, at("2026-12-04T07:30:00Z")))
        # The clocks go forward on Sunday 29 March 2026 at 01:00 UTC: Monday's window is in summer time.
        monday = {**WEEKDAYS, "days": ["mon"]}
        self.assertTrue(batch.in_hours(monday, at("2026-03-30T07:00:00Z")))
        # The hour that happens twice when the clocks go back (Sunday 25 October 2026, 01:00 to 02:00 local) is inside
        # a window that covers it, both times.
        small = {"days": ["sun"], "from": 60, "to": 120, "timezone": "Europe/London"}
        self.assertTrue(batch.in_hours(small, at("2026-10-25T00:30:00Z")))          # 01:30 BST
        self.assertTrue(batch.in_hours(small, at("2026-10-25T01:30:00Z")))          # 01:30 GMT
        # The hour that never happens when the clocks go forward is never inside.
        gone = {"days": ["sun"], "from": 60, "to": 120, "timezone": "Europe/London"}
        self.assertFalse(batch.in_hours(gone, at("2026-03-29T00:59:00Z")))          # 00:59 GMT
        self.assertFalse(batch.in_hours(gone, at("2026-03-29T01:00:00Z")))          # 02:00 BST

    def test_the_day_is_the_zones_day(self):
        # 23:30 UTC on a Friday is already Saturday in Auckland.
        friday = {"days": ["fri"], "from": 0, "to": 1440, "timezone": "Pacific/Auckland"}
        self.assertFalse(batch.in_hours(friday, at("2026-12-04T23:30:00Z")))
        self.assertTrue(batch.in_hours(friday, at("2026-12-04T01:00:00Z")))

    def test_hours_that_cannot_be_told_start_the_release(self):
        with mock.patch("zoneinfo.ZoneInfo", side_effect=OSError("no zone data")):
            said = self.ask(merge(waiting=8), hours=WEEKDAYS)
        self.assertEqual((said["staging"], said["release"], said["code"]), (True, True, batch.UNKNOWN))
        with self.assertRaises(ValueError):
            batch.in_hours(WEEKDAYS, datetime.datetime(2026, 12, 4, 10))            # a time with no zone
        self.assertEqual(self.ask(merge(), now=datetime.datetime(2026, 12, 4, 10))["code"], batch.UNKNOWN)

    def test_what_cannot_be_worked_out_starts_the_release_whatever_the_hour(self):
        saturday = at("2026-12-05T10:00:00Z")
        for facts in (merge(trouble="there is no record of the last release on this line"), merge(waiting=None), merge(waiting=-1), merge(waiting=True),
                      merge(level=None), merge(level="medium"), merge(runs_since=None), merge(oldest=None),
                      {**merge(), "oldest": datetime.datetime(2026, 12, 4, 9)}, {**merge(), "oldest": "2026-12-04T09:00:00Z"},
                      merge(oldest="2026-12-05T11:00:00Z"), {"event": None}, "not facts"):
            for over in ({}, {"hours": WEEKDAYS}, {"staging": "each"}):
                said = self.ask(facts, now=saturday, **over)
                self.assertEqual((said["staging"], said["release"], said["code"]), (True, True, batch.UNKNOWN), (facts, over))
        self.assertIn("no record of the last release", self.ask(merge(trouble="there is no record of the last release on this line"))["reasons"][0]["text"])

    def test_a_change_dated_a_little_ahead_of_this_clock_is_taken_as_just_merged(self):
        said = self.ask(merge(oldest="2026-12-04T10:05:00Z"))
        self.assertEqual((said["release"], said["code"]), (False, batch.WAITING))

    def test_a_fault_in_the_answer_starts_the_release(self):
        said = batch.answer({"at_most": "eight"}, merge(), NOW)
        self.assertEqual((said["release"], said["code"]), (True, batch.UNKNOWN))
        self.assertIn("fault to report", said["reasons"][0]["text"])

    def test_how_risky_what_waits_is(self):
        def tier(review, *reasons):
            return {"review": review, "reasons": [{"area": a, "file": f} for a, f in reasons]}
        every = ["api/billing/x.py", "web/billing/y.py", "api/z.py"]
        self.assertEqual(batch.placed_level(tier(risk.HIGH, ("payments", "api/billing/x.py")), every, ["api/billing/x.py", "api/z.py"]), risk.HIGH)
        # High risk that is only on another line is not this line's: what waits here is ordinary code.
        self.assertEqual(batch.placed_level(tier(risk.HIGH, ("payments", "web/billing/y.py")), every, ["api/z.py"]), risk.CODE)
        # A reason that names no changed file cannot be placed, and the rules are held on every line.
        self.assertEqual(batch.placed_level(tier(risk.HIGH, ("payments", "elsewhere.py")), every, []), risk.HIGH)
        self.assertEqual(batch.placed_level(tier(risk.HIGH, (risk.RULES_AREA, "factory.yml")), every + ["factory.yml"], []), risk.HIGH)
        self.assertEqual(batch.placed_level(tier(risk.HIGH), every, []), risk.HIGH)
        self.assertEqual(batch.placed_level(tier(risk.CODE), every, []), risk.NONE)
        self.assertEqual(batch.placed_level(tier(risk.NONE), every, ["api/z.py"]), risk.NONE)
        for bad in (None, {"review": "medium", "reasons": []}, {"review": risk.HIGH}, tier(risk.HIGH, ("", "api/z.py")), {"review": risk.HIGH, "reasons": ["x"]}):
            self.assertIsNone(batch.placed_level(bad, every, []), bad)


# ── the command ─────────────────────────────────────────────────────────────────────────────────────────────────

GATE = {"name": "gate / " + release.GATE_JOB, "conclusion": "success"}
GO = [GATE, {"name": "gate / " + release.go_job("api"), "conclusion": "success"}, {"name": "production", "conclusion": "success"}]


def waited_jobs(staging="skipped", line="api", gate="one"):
    """The jobs of a run that the start ended at "wait", as GitHub lists them. The skipped call of the gate's workflow
    is one job named as the caller's (`gate="one"`), or its jobs listed as skipped (`gate="each"`)."""
    start = {"name": "start / " + release.start_job(line), "conclusion": "success",
             "steps": [{"name": "Should a release start now?", "conclusion": "success"}, {"name": release.WAIT_STEP, "conclusion": "success"}]}
    called = [{"name": "gate", "conclusion": "skipped"}] if gate == "one" else \
        [{"name": "gate / " + release.GATE_JOB, "conclusion": "skipped"}, {"name": "gate / " + release.GO_JOB + " (${{ inputs.line }})", "conclusion": "skipped"}]
    return [start, {"name": "staging", "conclusion": staging}, *called, {"name": "production", "conclusion": "skipped"}]


def run_of(sha, ident, when="2026-12-01T00:00:00Z", **over):
    return {"id": ident, "run_number": ident, "repository": {"full_name": "example/shop"}, "path": WORKFLOW, "head_branch": "main", "event": "push",
            "head_sha": sha, "status": "completed", "conclusion": "success", "run_started_at": when, **over}


def commit(sha, parent, date):
    return {"sha": sha, "parents": [{"sha": parent}], "commit": {"committer": {"date": date}}}


class StartHub:
    """GitHub, as `start` sees it: LAST was released in run 77; C1, C2 and HEAD were merged since, in that order."""
    repo = "example/shop"

    def __init__(self, rules_text, runs=None, jobs=None, files=None, dates=None, this_number=None):
        self.rules, self.this_number = rules_text, this_number
        self.runs = [run_of(LAST, 77)] if runs is None else runs
        self.jobs = {77: GO} if jobs is None else jobs
        files = files or {C1: ["api/a.py"], C2: ["README.md"], HEAD: ["api/b.py"]}
        dates = dates or {C1: "2026-12-04T08:00:00Z", C2: "2026-12-04T09:00:00Z", HEAD: "2026-12-04T09:59:00Z"}
        chain = [(C1, LAST), (C2, C1), (HEAD, C2)]
        every = [n for sha, _ in chain for n in files[sha]]
        self.compares = {f"compare/{LAST}...{HEAD}": {"status": "ahead", "files": [{"filename": n, "status": "modified"} for n in dict.fromkeys(every)],
                                                     "commits": [commit(s, p, dates[s]) for s, p in chain], "total_commits": 3}}
        for sha, parent in chain:
            self.compares[f"compare/{parent}...{sha}"] = {"status": "ahead", "files": [{"filename": n, "status": "modified"} for n in files[sha]]}
        self.asked = []

    def raw_file(self, path, ref):
        assert (path, ref) == ("factory.yml", HEAD), (path, ref)
        return self.rules

    def get(self, path):
        self.asked.append(path)
        if path.startswith("actions/workflows/"):
            assert path.startswith("actions/workflows/deploy.yml/runs?per_page="), path
            if isinstance(self.runs, Exception):
                raise self.runs
            return {"workflow_runs": [{"id": 88, "run_number": self.this_number or max(r["run_number"] for r in self.runs) + 1, "status": "in_progress", "conclusion": None,
                                       "head_branch": "main"}] + self.runs}
        if path.startswith("actions/runs/"):
            return {"jobs": self.jobs.get(int(path.split("/")[2]), [])}
        if path in self.compares:
            found = self.compares[path]
            if isinstance(found, Exception):
                raise found
            return found
        raise AssertionError(path)

    def _request(self, *a, **k):
        raise AssertionError("start writes nothing to GitHub")


def env_for(folder, **over):
    return {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t0ken", "GITHUB_SHA": HEAD, "GITHUB_REF": "refs/heads/main", "EVENT": "push", "TYPED": "",
            "GITHUB_RUN_ID": "88", "GITHUB_ACTOR": "octocat", "GITHUB_WORKFLOW_REF": "example/shop/" + WORKFLOW + "@refs/heads/main",
            "GITHUB_OUTPUT": os.path.join(folder, "out"), "GITHUB_STEP_SUMMARY": os.path.join(folder, "summary"), **over}


class Start(unittest.TestCase):
    def go(self, gh, now="2026-12-04T10:00:00Z", **over):
        with tempfile.TemporaryDirectory() as folder:
            env = env_for(folder, **over)
            out = io.StringIO()
            clock = at(now)
            with mock.patch("factory.review_gate.GitHub", return_value=gh), mock.patch("factory.release.datetime") as dt, \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                dt.datetime.now.return_value = clock
                dt.datetime.fromisoformat = datetime.datetime.fromisoformat
                dt.timezone = datetime.timezone
                code = release.main(["start", "--line", "api"], env)
            with open(env["GITHUB_OUTPUT"]) as fh:
                written = fh.read()
        said = dict(line.split("=", 1) for line in written.splitlines()[-3:])
        self.assertNotIn("t0ken", out.getvalue())
        self.assertNotIn("go=", written)                 # `start` never writes the gate's answer
        return code, said, out.getvalue()

    def test_an_ordinary_merge_on_a_batching_line_waits_and_says_why(self):
        gh = StartHub(rules("    batch: {}\n"))
        code, said, text = self.go(gh)
        self.assertEqual((code, said), (0, {"staging": "false", "release": "false", "reason": batch.WAITING}))
        # Two of the three changes feed the line (the README does not); the oldest was merged at 08:00.
        self.assertIn("2 changes wait", text)
        self.assertIn("the oldest for 2.0 hours", text)
        self.assertIn("::notice title=factory-release-start::line=api release=false reason=batch.waiting", text)

    def test_the_batch_is_due_at_at_most(self):
        self.assertEqual(self.go(StartHub(rules("    batch: {at_most: 2}\n")))[1], {"staging": "true", "release": "true", "reason": batch.DUE_COUNT})
        self.assertEqual(self.go(StartHub(rules("    batch: {at_most: 3}\n")))[1]["release"], "false")

    def test_the_batch_is_due_when_the_oldest_has_waited_long_enough(self):
        self.assertEqual(self.go(StartHub(rules("    batch: {no_longer_than: 2}\n")))[1]["reason"], batch.DUE_AGE)

    def test_a_high_risk_change_on_the_line_goes_now(self):
        gh = StartHub(rules("    batch: {}\n"), files={C1: ["api/a.py"], C2: ["README.md"], HEAD: ["api/billing/charge.py"]})
        self.assertEqual(self.go(gh)[1], {"staging": "true", "release": "true", "reason": batch.DUE_ALONE})

    def test_a_change_to_the_rules_goes_now_so_that_a_person_is_asked_about_it(self):
        gh = StartHub(rules("    batch: {}\n"), files={C1: ["api/a.py"], C2: ["README.md"], HEAD: ["factory.yml"]})
        self.assertEqual(self.go(gh)[1]["reason"], batch.DUE_ALONE)

    def test_nothing_on_the_line_waits(self):
        gh = StartHub(rules("    batch: {}\n"), files={C1: ["web/a.py"], C2: ["README.md"], HEAD: ["web/b.py"]})
        self.assertEqual(self.go(gh)[1], {"staging": "false", "release": "false", "reason": batch.NOTHING_WAITING})
        self.assertFalse(any(p.startswith(f"compare/{LAST}...{C1}") for p in gh.asked))      # nothing is counted

    def test_counting_stops_once_the_batch_is_due(self):
        gh = StartHub(rules("    batch: {at_most: 1}\n"))
        self.assertEqual(self.go(gh)[1]["reason"], batch.DUE_COUNT)
        self.assertNotIn(f"compare/{C2}...{HEAD}", gh.asked)

    def test_a_persons_start_and_a_line_without_the_block_ask_github_nothing_more(self):
        for rules_text, over, reason in ((rules("    batch: {}\n"), {"EVENT": "workflow_dispatch", "TYPED": "release"}, batch.PERSON),
                                         (BASE, {}, batch.OFF)):
            gh = StartHub(rules_text, runs=httperror.HTTPError("u", 500, "x", {}, io.BytesIO(b"")))
            self.assertEqual(self.go(gh, now="2026-12-06T03:00:00Z", **over)[1], {"staging": "true", "release": "true", "reason": reason})
            self.assertEqual(gh.asked, [])

    def test_outside_the_hours_a_due_batch_waits(self):
        hours = '    batch:\n      at_most: 2\n      hours: {days: [mon, tue, wed, thu, fri], from: "08:00", to: "18:00", timezone: Europe/London}\n'
        self.assertEqual(self.go(StartHub(rules(hours)), now="2026-12-04T19:00:00Z")[1], {"staging": "false", "release": "false", "reason": batch.OUTSIDE_HOURS})
        self.assertEqual(self.go(StartHub(rules(hours)), now="2026-12-04T17:00:00Z")[1]["release"], "true")

    def test_what_cannot_be_worked_out_starts_the_release_for_the_gate_to_judge(self):
        broken = httperror.HTTPError("u", 502, "x", {}, io.BytesIO(b""))
        cases = {"no release in view": dict(runs=[run_of(LAST, 77)], jobs={77: []}),
                 "the runs cannot be read": dict(runs=broken),
                 "a run is missing": dict(runs=[run_of(LAST, 75)], jobs={75: GO}, this_number=77)}
        for case, over in cases.items():
            gh = StartHub(rules("    batch: {}\n"), **over)
            code, said, text = self.go(gh)
            self.assertEqual((code, said), (0, {"staging": "true", "release": "true", "reason": batch.UNKNOWN}), case)
        for name, value in ((f"compare/{LAST}...{HEAD}", broken), (f"compare/{C1}...{C2}", broken),
                            (f"compare/{LAST}...{HEAD}", {"status": "diverged", "files": []}),
                            (f"compare/{LAST}...{HEAD}", {"status": "ahead", "files": [{"filename": "api/x.py", "status": "modified"}] * 300})):
            gh = StartHub(rules("    batch: {}\n"))
            gh.compares[name] = value
            self.assertEqual(self.go(gh)[1]["reason"], batch.UNKNOWN, name)
        gh = StartHub(rules("    batch: {}\n"))
        gh.compares[f"compare/{LAST}...{HEAD}"]["total_commits"] = 300                 # the commits are cut short
        self.assertEqual(self.go(gh)[1]["reason"], batch.UNKNOWN)
        gh = StartHub(rules("    batch: {}\n"), dates={C1: "yesterday", C2: "2026-12-04T09:00:00Z", HEAD: "2026-12-04T09:59:00Z"})
        self.assertEqual(self.go(gh)[1]["reason"], batch.UNKNOWN)
        gh = StartHub(rules("    batch: {}\n"))
        gh.compares[f"compare/{LAST}...{HEAD}"]["commits"][1]["parents"] = [{"sha": OTHER}]     # the history does not lead back
        self.assertEqual(self.go(gh)[1]["reason"], batch.UNKNOWN)
        self.assertEqual(self.go(StartHub(rules("    batch: {}\n")), GITHUB_WORKFLOW_REF="")[1]["reason"], batch.UNKNOWN)

    def test_a_factory_file_that_cannot_be_read_starts_the_release_and_the_gate_then_refuses_it(self):
        code, said, text = self.go(StartHub(rules("    batch: {at_most: 0}\n")))
        self.assertEqual((code, said["release"], said["reason"]), (0, "true", batch.UNKNOWN))
        self.assertIn("at_most must be a whole number", text)

    def test_release_now_is_written_before_anything_that_can_fail(self):
        # Whatever stops the step part-way (here, reading the factory file), the answer already written is release.
        seen = []

        def stops(env, line_id, *rest):
            with open(env["GITHUB_OUTPUT"]) as fh:
                seen.append(fh.read())
            raise KeyboardInterrupt
        with tempfile.TemporaryDirectory() as folder, mock.patch("factory.release.setup", side_effect=stops):
            with self.assertRaises(KeyboardInterrupt):
                release.start(env_for(folder), "api")
        self.assertEqual(seen, [f"staging=true\nrelease=true\nreason={batch.UNKNOWN}\n"])

    def test_the_documented_wiring_skips_staging_and_the_gate_only_on_an_explicit_false(self):
        for name in ("docs/BATCHING.md", "docs/RELEASE.md", ".github/workflows/release-start.yml"):
            text = (ROOT / name).read_text()
            for output in ("staging", "release"):
                self.assertIn(f"if: needs.start.outputs.{output} != 'false'", text, name)
                self.assertNotIn(f"needs.start.outputs.{output} == 'true'", text, name)
            if name != ".github/workflows/release-start.yml":
                self.assertIn("if: needs.gate.outputs.go == 'true'", text, name)

    def test_a_bad_line_id_is_refused_without_an_answer(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(release.main(["start", "--line", "no such line!"], env_for(folder)), 2)


OTHER = "c" * 40


# ── a run that waited is never a release ────────────────────────────────────────────────────────────────────────

class WaitIsNotARelease(unittest.TestCase):
    def counts(self, jobs, **over):
        return release.was_release(run_of(LAST, 78, **over), jobs, "example/shop", "main", WORKFLOW, "api")

    def test_a_run_that_waited_is_not_a_release_however_github_lists_the_skipped_gate(self):
        for gate in ("one", "each"):
            self.assertFalse(self.counts(waited_jobs(gate=gate)), gate)
            # The same run without the wait step's mark is still not one: the gate never said go.
            self.assertFalse(self.counts([j for j in waited_jobs(gate=gate) if not j["name"].startswith("start /")]), gate)

    def test_a_run_that_sent_a_merge_to_staging_and_waited_is_not_a_release(self):
        self.assertFalse(self.counts(waited_jobs(staging="success")))

    def test_a_run_that_waited_is_not_a_release_even_with_a_go_job_in_it(self):
        # A release workflow that runs the gate whatever the start said: the attempt is ruled out all the same.
        self.assertTrue(self.counts(GO))
        self.assertFalse(self.counts(waited_jobs() + GO))
        # Another line's wait does not rule out this line's release.
        self.assertTrue(self.counts(waited_jobs(line="site") + GO))
        # A wait step that did not run (the start said release) does not rule it out.
        ran = waited_jobs()
        ran[0] = {**ran[0], "steps": [{"name": release.WAIT_STEP, "conclusion": "skipped"}]}
        self.assertTrue(self.counts(ran + GO))

    def test_a_later_attempt_that_waited_does_not_undo_an_earlier_release(self):
        first = [{**j, "run_attempt": 1} for j in GO]
        second = [{**j, "run_attempt": 2} for j in waited_jobs()]
        self.assertTrue(self.counts(first + second, run_attempt=2))
        # ...and an attempt that both waited and went is not the release.
        self.assertFalse(self.counts([{**j, "run_attempt": 1} for j in GO + waited_jobs()], run_attempt=1))

    def test_the_last_release_is_found_past_the_runs_that_waited_and_they_are_counted(self):
        runs = [run_of(OTHER, 80, when="2026-12-03T00:00:00Z"), run_of(OTHER, 79, when="2026-12-02T00:00:00Z"), run_of(OTHER, 78, when="2026-12-01T12:00:00Z"),
                run_of(LAST, 77)]
        gh = StartHub(BASE, runs=runs, jobs={80: waited_jobs(), 79: waited_jobs(staging="success"), 78: waited_jobs(gate="each"), 77: GO})
        self.assertEqual(release.last_release_and_since(gh, "api", "main", WORKFLOW, "88"), (LAST, 4))
        self.assertEqual(release.last_release(gh, "api", "main", WORKFLOW, "88"), LAST)
        # With no release behind them, runs that waited leave the last release not known: the gate holds for a person.
        gh = StartHub(BASE, runs=runs[:3], jobs={80: waited_jobs(), 79: waited_jobs(), 78: waited_jobs()})
        self.assertIsNone(release.last_release(gh, "api", "main", WORKFLOW, "88"))

    def test_the_gate_after_runs_that_waited_judges_everything_since_the_last_real_release(self):
        from test_release import Command, Hub, changed, run_of as gate_run
        hub = Hub(files=[changed("api/x.py")], runs=[gate_run(sha=OTHER, ident=79, when="2026-03-01T00:00:00Z"),
                                                     gate_run(sha=OTHER, ident=78, when="2026-02-01T00:00:00Z"), gate_run()],
                  jobs={79: waited_jobs(), 78: waited_jobs(gate="each"), 77: GO})
        code, said, text = Command.go(self, hub)       # the fake compares only against LAST: anything else fails
        self.assertEqual(said, {"go": "true", "outcome": "release"})

    def test_the_record_writes_nothing_for_a_run_that_waited_and_counts_on_from_the_last_release(self):
        from test_release_events import Hub as Runs, export, gate as gate_job, go as go_job, run, told
        a, c = "a" * 40, "c" * 40
        found = export(Runs([run(1, a), run(2, c), run(3, c)], {1: [gate_job(1), go_job(1)], 2: waited_jobs(), 3: waited_jobs(gate="each")}))
        self.assertEqual(told(found), [("shipment.started", "api-1", None, None), ("shipment.landed", "api-1", None, None)])


class Workflow(unittest.TestCase):
    def test_the_reusable_workflow_names_what_a_later_gate_reads(self):
        text = (ROOT / ".github" / "workflows" / "release-start.yml").read_text()
        self.assertIn(f"name: {release.START_JOB} (${{{{ inputs.line }}}})", text)
        self.assertIn(f"name: {release.WAIT_STEP}", text)
        self.assertIn("if: steps.start.outputs.release == 'false'", text)
        self.assertIn("run: python3 -m factory.release start --line \"$LINE\"", text)
        for name in ("staging", "release", "reason"):
            self.assertIn(f"{name}: ${{{{ steps.start.outputs.{name} }}}}", text)
        # Its job's name can never be read as the gate's or its go job's.
        self.assertFalse(release.start_job("api").endswith(release.GATE_JOB))
        self.assertNotIn(release.GO_JOB, release.start_job("api"))

    def test_the_guide_is_on_the_site(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("site_build_for_batching", ROOT / "site" / "build.py")
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        self.assertIn("batching", [g for _, names in build.GROUPS for g in names])
        self.assertTrue((ROOT / "docs" / "BATCHING.md").exists())


if __name__ == "__main__":
    unittest.main()
