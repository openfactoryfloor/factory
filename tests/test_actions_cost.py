"""What the starters cost in billed minutes on a private repository, and the job conditions that keep it down (v0.122.0;
docs/COST.md, "Minutes"). Every `if:` is read from the workflow files as data and worked out here as GitHub works out an
expression, for the events GitHub sends, so a test can never judge a condition the real file does not hold. Each skips
only what cannot change anything, and runs when unsure. Nothing reaches the network."""
import itertools
import json
import os
import pathlib
import re
import tempfile
import unittest
from unittest import mock

import yaml

from factory import lesson_check, merger, review_gate

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github/workflows"
STARTER = ROOT / "starter"


def load(path):
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["on"] = data.pop(True, data.get("on"))      # YAML 1.1 reads the key `on` as true
    return data


# ── GitHub's expressions, as far as these conditions use them ────────────────────────────────────────────────────────

TOKEN = re.compile(r"\s*(?:(\|\||&&|==|!=|!|\(|\)|,)|'((?:[^']|'')*)'|([A-Za-z_][A-Za-z0-9_.\-]*))")


def evaluate(expression: str, context: dict):
    """An expression worked out as GitHub does for what these conditions use: `||`, `&&`, `!`, brackets, `==` and
    `!=` (strings compared without regard to letter case; values of different kinds never equal), property paths
    (a missing one is null), and `contains(text, part)` (without regard to case; null is empty text)."""
    text = expression.strip()
    if text.startswith("${{") and text.endswith("}}"):
        text = text[3:-2]
    tokens, at = [], 0
    while at < len(text):
        found = TOKEN.match(text, at)
        if not found or found.end() == at:
            if text[at:].strip() == "":
                break
            raise ValueError(f"cannot read {text[at:]!r}")
        at = found.end()
        tokens.append(("op", found.group(1)) if found.group(1) else ("str", found.group(2).replace("''", "'"))
                      if found.group(2) is not None else ("name", found.group(3)))
    place = [0]

    def peek():
        return tokens[place[0]] if place[0] < len(tokens) else (None, None)

    def take(kind=None, value=None):
        token = peek()
        if (kind and token[0] != kind) or (value and token[1] != value):
            raise ValueError(f"expected {value or kind}, found {token}")
        place[0] += 1
        return token

    def truthy(v):
        return v not in (None, False, 0, "") and not (isinstance(v, float) and v != v)

    def lookup(path):
        if path in ("true", "false", "null"):
            return {"true": True, "false": False, "null": None}[path]
        value = context
        for key in path.split("."):
            value = value.get(key) if isinstance(value, dict) else None
        return value

    def primary():
        kind, value = peek()
        if (kind, value) == ("op", "!"):
            take()
            return not truthy(primary())
        if (kind, value) == ("op", "("):
            take()
            found = either()
            take("op", ")")
            return found
        if kind == "str":
            take()
            return value
        if kind == "name":
            take()
            if value == "contains" and peek() == ("op", "("):
                take()
                whole = either()
                take("op", ",")
                part = either()
                take("op", ")")
                return str(part or "").lower() in str(whole or "").lower()
            return lookup(value)
        raise ValueError(f"cannot read {peek()}")

    def number(v):
        """GitHub's coercion to a number, for values of different kinds: null 0, a boolean 1 or 0, text by its
        number (empty text 0), anything else not a number."""
        if v is None:
            return 0.0
        if isinstance(v, bool):
            return 1.0 if v else 0.0
        if isinstance(v, (int, float)):
            return float(v)
        if isinstance(v, str):
            if v.strip() == "":
                return 0.0
            try:
                return float(v.strip())
            except ValueError:
                return float("nan")
        return float("nan")

    def same(a, b):
        if isinstance(a, str) and isinstance(b, str):
            return a.lower() == b.lower()
        if type(a) is type(b) and not isinstance(a, (str, int, float, bool)) and a is not None:
            return a is b                     # (objects and arrays: the same one only)
        return number(a) == number(b)         # (NaN equals nothing)

    def compared():
        left = primary()
        while peek() in (("op", "=="), ("op", "!=")):
            op = take()[1]
            right = primary()
            left = same(left, right) if op == "==" else not same(left, right)
        return left

    def both():
        left = compared()
        while peek() == ("op", "&&"):
            take()
            right = compared()
            left = right if truthy(left) else left
        return left

    def either():
        left = both()
        while peek() == ("op", "||"):
            take()
            right = both()
            left = left if truthy(left) else right
        return left

    found = either()
    if place[0] != len(tokens):
        raise ValueError(f"left over: {tokens[place[0]:]}")
    return truthy(found)


class TheEvaluator(unittest.TestCase):
    def test_it_reads_as_github_does(self):
        self.assertTrue(evaluate("a == 'X'", {"a": "x"}))
        self.assertTrue(evaluate("a.b != 'x'", {}))
        self.assertFalse(evaluate("a.b == 'x'", {}))
        self.assertTrue(evaluate("contains(a, 'Review')", {"a": "an independent-REVIEW here"}))
        self.assertFalse(evaluate("contains(a.b, 'x')", {}))
        self.assertTrue(evaluate("!(a == 'x' && b == 'y') || c", {"a": "x", "b": "y", "c": {"k": 1}}))
        self.assertFalse(evaluate("x || y", {}))
        with self.assertRaises(ValueError):
            evaluate("a === b", {})

    def test_values_of_different_kinds_are_coerced_as_github_does(self):
        self.assertTrue(evaluate("a.missing == ''", {}))              # null and empty text are both 0
        self.assertFalse(evaluate("a.missing != ''", {}))
        self.assertTrue(evaluate("a == '1'", {"a": True}))
        self.assertFalse(evaluate("a == 'skipped'", {}))              # null against text that is no number: NaN
        self.assertTrue(evaluate("a != 'skipped'", {}))
        self.assertFalse(evaluate("a == b", {"a": {"k": 1}, "b": {"k": 1}}))


# ── the gate on a comment, and after the pull request workflow ───────────────────────────────────────────────────────

def gate_if():
    return load(WORKFLOWS / "review-gate.yml")["jobs"]["gate"]["if"]


def comment(action, body, before=None, on_pull_request=True):
    event = {"action": action, "comment": {"body": body}, "issue": {"number": 7, **({"pull_request": {"url": "u"}} if on_pull_request else {})}}
    if before is not None:
        event["changes"] = {"body": {"from": before}}
    return {"github": {"event_name": "issue_comment", "event": event}}


def counted_by_the_gate(body: str) -> bool:
    """Could the gate count this comment, or does it look at it at all? Its first line, as the gate reads it, begins a
    review record (or an attempt at one, which it counts as malformed) or is a lessons check's mark."""
    first = (body or "").lstrip().split("\n", 1)[0].strip()
    return bool(review_gate.MARKER_ATTEMPT.match(first) or review_gate.parse_marker(body) or lesson_check.MARK.match(first))


SHA = "a" * 40
RECORD = f"<!-- independent-review sha={SHA} verdict=pass by=agent -->\n{review_gate.proof_line('k' * 64, 'o/r', 7, SHA, 'pass')}\nReviewed."
LESSONS = f"<!-- factory-lessons-check sha={SHA} difference={'b' * 64} verdict=clean -->\n<!-- factory-lessons-check-proof v1 {'c' * 64} -->"
MERGER_MARK = merger.MARK.format(word="asked", sha=SHA, by="") + "\n" + merger.SAID["asked"].format(short=SHA[:7], setting="everything")


class TheGate(unittest.TestCase):
    def test_a_comment_that_holds_or_held_a_record_runs_it_whatever_was_done_to_it(self):
        for action in ("created", "edited", "deleted"):
            for body in (RECORD, LESSONS, "  \n" + RECORD, "<!--independent-review sha=x -->", "<!-- INDEPENDENT-REVIEW broken"):
                with self.subTest(action=action, body=body[:30]):
                    self.assertTrue(evaluate(gate_if(), comment(action, body)))
        # an edit that takes the record out, or puts one in
        self.assertTrue(evaluate(gate_if(), comment("edited", "never mind", before=RECORD)))
        self.assertTrue(evaluate(gate_if(), comment("edited", RECORD, before="draft")))
        self.assertTrue(evaluate(gate_if(), comment("edited", "gone", before=LESSONS)))

    def test_a_comment_with_no_record_runs_nothing(self):
        for action in ("created", "edited", "deleted"):
            for body in ("Looks good to me", MERGER_MARK, "<!-- factory-merger unset sha=" + SHA + " -->", "", "LGTM :+1:"):
                with self.subTest(action=action, body=body[:30]):
                    self.assertFalse(evaluate(gate_if(), comment(action, body, before="earlier words" if action == "edited" else None)))

    def test_independent_review_in_a_comment_asks_the_gate_to_look_again(self):
        self.assertTrue(evaluate(gate_if(), comment("created", "independent-review")))

    def test_every_comment_the_gate_could_count_runs_it(self):
        """Over many bodies made of the pieces a record is made of: whenever the gate's own reading could count the
        comment (now, or before an edit), the job runs. Never the other way round for a body the gate could count."""
        pieces = ["", " ", "\n", "\t", "<!--", "<!-- ", "independent-review", "Independent-Review", "factory-lessons-check",
                  f" sha={SHA}", " verdict=pass", " verdict=findings", " -->", "x", f" difference={'b' * 64}", " verdict=clean"]
        bodies = {"".join(p) for p in itertools.product(pieces, repeat=4)}
        counted = 0
        for body in bodies:
            if counted_by_the_gate(body):
                counted += 1
                for action, before in (("created", None), ("deleted", None), ("edited", "plain")):
                    self.assertTrue(evaluate(gate_if(), comment(action, body, before)), body)
                self.assertTrue(evaluate(gate_if(), comment("edited", "plain", before=body)), body)
        self.assertGreater(counted, 100)                 # (the bodies do reach the gate's own reading)

    def test_a_plain_issue_is_still_not_its_business(self):
        self.assertFalse(evaluate(gate_if(), comment("created", RECORD, on_pull_request=False)))

    def test_after_the_pull_request_workflow_it_runs_unless_the_title_says_closed(self):
        def ran(title):
            return evaluate(gate_if(), {"github": {"event_name": "workflow_run", "event": {"workflow_run": {"display_title": title}}}})
        for title in ("pull request opened", "pull request synchronize", "pull request edited", "pull request reopened",
                      "pull request ready_for_review", "anything", None, "pull request closed again"):
            self.assertTrue(ran(title), title)
        self.assertFalse(ran("pull request closed"))

    def test_a_sweep_by_schedule_or_hand_and_the_old_trigger_always_run(self):
        for name in ("schedule", "workflow_dispatch", "pull_request_target"):
            self.assertTrue(evaluate(gate_if(), {"github": {"event_name": name, "event": {}}}), name)
        self.assertFalse(evaluate(gate_if(), {"github": {"event_name": "push", "event": {}}}))       # (as before)


# ── the reviewer ─────────────────────────────────────────────────────────────────────────────────────────────────────

class TheReviewer(unittest.TestCase):
    def test_finding_the_pull_request_is_skipped_only_where_it_would_find_nothing_anyway(self):
        for name in ("reviewer.yml", "reviewer-with-identity.yml"):
            condition = load(WORKFLOWS / name)["jobs"]["find"]["if"]

            def ran(title, event="workflow_run", pr=""):
                return evaluate(condition, {"github": {"event_name": event, "event": {"workflow_run": {"display_title": title}}}, "inputs": {"pr": pr}})
            for title in ("pull request opened", "pull request synchronize", "pull request reopened", "pull request ready_for_review", None):
                self.assertTrue(ran(title), (name, title))
            for title in ("pull request edited", "pull request closed"):
                self.assertFalse(ran(title), (name, title))
                self.assertIn(title.split()[-1], "edited,closed")       # (what `--skip edited,closed` passes over)
            self.assertFalse(ran("pull request opened", pr="12"))       # (as before: the number given, nothing to find)
            self.assertEqual(load(WORKFLOWS / name)["jobs"]["find"]["steps"][-1]["run"], "python3 -m factory.from_run --state open --skip edited,closed")


# ── the merger's starters ────────────────────────────────────────────────────────────────────────────────────────────

MERGERS = (STARTER / "factory-merger.yml", STARTER / "factory-merger-with-pass.yml")


def finished(name, title=None, event="pull_request", conclusion="success"):
    return {"github": {"event_name": "workflow_run", "event": {"workflow_run": {
        "name": name, "display_title": title, "event": event, "conclusion": conclusion}}}}


class TheMerger(unittest.TestCase):
    """v0.122.0, after review: the merger skips only a run that did nothing at all. A close or a merge is always followed
    (a merge may change the rules, and that run takes off what no longer holds), and so is every gate run (the run
    after the gate is the one that merges a change at once when auto-merge is off in the repository)."""

    def condition(self, path):
        return load(path)["jobs"]["merge"]["if"]

    def test_both_starters_listen_for_the_same_three_and_skip_the_same(self):
        for path in MERGERS:
            on = load(path)["on"]
            self.assertEqual(on["workflow_run"], {"workflows": ["factory-pull-request", "factory-gate", "factory-reviewer"], "types": ["completed"]})
        self.assertEqual(*(self.condition(p) for p in MERGERS))
        self.assertEqual(self.condition(MERGERS[0]), "github.event_name != 'workflow_run' || github.event.workflow_run.conclusion != 'skipped'")

    def test_it_runs_after_every_run_that_did_anything(self):
        cases = [finished("factory-pull-request", f"pull request {action}") for action in
                 ("opened", "synchronize", "edited", "reopened", "ready_for_review", "closed")]       # closed: a merge, too
        cases += [finished("factory-pull-request", None), finished("factory-pull-request", "pull request closed", conclusion="failure"),
                  finished("factory-gate", "after the pull request workflow", event="workflow_run"),
                  finished("factory-gate", "a comment", event="issue_comment"),
                  finished("factory-gate", "a sweep", event="schedule"),
                  finished("factory-gate", "failed", event="issue_comment", conclusion="failure"),
                  finished("factory-gate", "cancelled", event="workflow_run", conclusion="cancelled"),
                  finished("factory-reviewer", "anything", event="workflow_run"),
                  finished("factory-reviewer", "timed out", event="workflow_run", conclusion="timed_out"),
                  finished("anything", None, conclusion=None),                                     # (not said: runs)
                  {"github": {"event_name": "schedule", "event": {}}},
                  {"github": {"event_name": "workflow_dispatch", "event": {}}}]
        for path in MERGERS:
            for case in cases:
                with self.subTest(path=path.name, case=case["github"]["event"].get("workflow_run") or case["github"]["event_name"]):
                    self.assertTrue(evaluate(self.condition(path), case))

    def test_it_skips_only_a_run_that_did_nothing(self):
        for path in MERGERS:
            for name in ("factory-gate", "factory-reviewer", "factory-pull-request"):
                self.assertFalse(evaluate(self.condition(path), finished(name, "x", event="issue_comment", conclusion="skipped")), name)

    def test_whatever_a_skipped_gate_or_reviewer_run_was_for_starts_the_merger_another_way(self):
        """A gate run is skipped for a comment with no record (which changes nothing the merger reads) or after a
        close; a reviewer run after an edit or a close. For those two the pull request workflow's own run for the same
        event is followed by the merger, whatever its title."""
        for title in ("pull request closed", "pull request edited"):
            for path in MERGERS:
                self.assertTrue(evaluate(self.condition(path), finished("factory-pull-request", title)), title)


# ── the schedules ───────────────────────────────────────────────────────────────────────────────────────────────────

def crons(path):
    on = load(path).get("on")
    return [one["cron"] for one in (on.get("schedule") or [])] if isinstance(on, dict) else []


class TheSchedules(unittest.TestCase):
    def test_no_starter_runs_more_than_once_a_day_by_its_schedule(self):
        for path in sorted(STARTER.glob("*.yml")):
            for line in crons(path):
                runs = review_gate.cron_runs_a_week(line)
                with self.subTest(path=path.name, cron=line):
                    self.assertTrue(runs <= 7 or line == "23 7 1 * *", runs)     # (the monthly health check is read as no line)

    def test_the_daily_ones(self):
        for name, line in (("factory-gate.yml", "11 5 * * *"), ("factory-merger.yml", "41 5 * * *"), ("factory-merger-with-pass.yml", "41 5 * * *"),
                           ("factory-builder.yml", "53 6 * * *"), ("factory-builder-with-pass.yml", "53 6 * * *"),
                           ("factory-events.yml", "47 6 * * *"), ("factory-lessons.yml", "23 6 * * *")):
            self.assertEqual(crons(STARTER / name), [line], name)

    def test_each_starters_comment_gives_the_more_frequent_line_and_its_cost(self):
        for name, line, cost in (("factory-gate.yml", '"11,41 * * * *"', "1,440"), ("factory-merger.yml", '"41 * * * *"', "720"),
                                 ("factory-merger-with-pass.yml", '"41 * * * *"', "720"), ("factory-builder.yml", '"23 * * * *"', "720"),
                                 ("factory-builder-with-pass.yml", '"23 * * * *"', "720"), ("factory-events.yml", '"47 */6 * * *"', "120 to 240")):
            text = (STARTER / name).read_text(encoding="utf-8")
            with self.subTest(name=name):
                self.assertIn(line.strip('"') if name.startswith("factory-builder") else line, text)
                self.assertIn(cost, text)
                self.assertIn("docs/COST.md#minutes", text)

    def test_the_guide_says_what_the_files_say(self):
        guide = (ROOT / "docs/COST.md").read_text(encoding="utf-8")
        for name in ("factory-gate.yml", "factory-merger.yml", "factory-builder.yml"):
            month = review_gate.cron_runs_a_week(crons(STARTER / name)[0]) * 30 // 7
            self.assertEqual(month, 30)
            row = next(r for r in guide.splitlines() if r.startswith(f"| `{name}`"))
            self.assertIn(f"| {month} (daily) |", row)


class TheSweepsTurn(unittest.TestCase):
    """A sweep that judges some of many in turn moves on by one turn with each sweep, at the schedule's own spacing.
    Before 0.122.0 the turn was counted in half hours (the gate) or hours (the merger), so a daily sweep moved by 48
    or 24 turns a day, and with some numbers of open pull requests never left the same few."""

    def period(self, line):
        with tempfile.TemporaryDirectory() as temp:
            path = os.path.join(temp, "event.json")
            with open(path, "w") as f:
                json.dump({"schedule": line}, f)
            return review_gate.sweep_period({"GITHUB_EVENT_NAME": "schedule", "GITHUB_EVENT_PATH": path})

    def test_the_spacing_is_read_from_the_schedule_that_started_the_run(self):
        for line, seconds in (("11 5 * * *", 86400), ("11,41 * * * *", 1800), ("11 * * * *", 3600), ("47 */6 * * *", 21600),
                              ("17 7 * * 1", 604800), ("*/15 * * * *", 900), ("0 0 * * 0,7", 604800)):
            self.assertEqual(self.period(line), seconds, line)
        for line in ("23 7 1 * *", "nonsense", "0 0 * * MON", "61 * * * *", "", "* * * * * *"):
            self.assertEqual(self.period(line), review_gate.SWEEP_SECONDS, line)
        self.assertEqual(review_gate.sweep_period({"GITHUB_EVENT_NAME": "workflow_dispatch"}), review_gate.SWEEP_SECONDS)
        self.assertEqual(review_gate.sweep_period({"GITHUB_EVENT_NAME": "schedule", "GITHUB_EVENT_PATH": "/nowhere/at/all"}, 3600), 3600)

    def test_a_daily_gate_sweep_reaches_every_commit_in_turn(self):
        day = 86400
        for count in (11, 20, 24, 30, 40, 48, 60, 96, 120, 240):
            groups = {f"{i:040x}": [{"updated_at": "2026-01-01"}] for i in range(count)}
            seen, sweeps = set(), 0
            start = 1_766_000_000 - 1_766_000_000 % day + 5 * 3600 + 11 * 60
            while len(seen) < count and sweeps < 200:
                seen.update(review_gate.chosen(groups, 20, int((start + sweeps * day) // self.period("11 5 * * *"))))
                sweeps += 1
            self.assertEqual(len(seen), count, count)
            self.assertLessEqual(sweeps, -(-count // 10) + 1, count)

    def test_a_daily_merger_sweep_judges_every_candidate_in_turn(self):
        for count in (11, 20, 24, 30, 40, 48, 120):
            listed = [{"number": n, "auto_merge": None, "draft": False, "base": {"ref": "main", "repo": {"id": 1, "default_branch": "main"}},
                       "head": {"repo": {"id": 1}}} for n in range(1, count + 1)]

            class GH:
                def pages(self, path, limit):
                    return listed
            seen = set()
            with tempfile.TemporaryDirectory() as temp:
                path = os.path.join(temp, "event.json")
                with open(path, "w") as f:
                    json.dump({"schedule": "41 5 * * *"}, f)
                env = {"GITHUB_EVENT_NAME": "schedule", "GITHUB_EVENT_PATH": path}
                for d in range(-(-count // merger.JUDGED)):
                    with mock.patch("time.time", lambda: 1_766_000_000 + d * 86400):
                        hour = merger.sweep_hour(env)                  # (counted at the schedule's daily spacing)
                    seen.update(p["number"] for p in merger.sweep(GH(), None, True, env, hour))
            self.assertEqual(seen, set(range(1, count + 1)), count)


if __name__ == "__main__":
    unittest.main()
