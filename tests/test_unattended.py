"""Unattended mode (docs/UNATTENDED.md): people out of the loop, every station still running."""
import datetime
import os
import pathlib
import tempfile
import unittest
import urllib.error
import urllib.parse
from unittest import mock

from factory import config, describe, events, hoppers, release, release_gate as rg, review_gate, risk, status

ROOT = pathlib.Path(__file__).resolve().parent.parent
HEAD = "a" * 40
LAST = "b" * 40
BOT = "github-actions[bot]"
KEY = "k" * 40
REPO = "example/shop"
SENTENCE = config.ACKNOWLEDGEMENT
BASE = f"""
spec: factory/0.1
intake:
  - station: qa
    uses: independent-review
    standard: docs/REVIEW_STANDARD.md
    automatic: {{account: '{BOT}', passes: [code]}}
risk:
  - area: payments
    why: moves money
    paths: [api/billing/**]
lines:
  - id: api
    feeds: [api/**, migrations/**]
    stations:
      - gate:
          unattended: true
          hold_when:
            - risk: high
            - changed: [migrations/**]
            - changed_unless_removed: [api/schema/**]
            - changed_release_path: true
            - open_action: release-failed
          release_path: [scripts/release/**]
"""
BLOCK = f"""dangerously_unattended:
  acknowledged_by: alice
  acknowledged_on: 2026-12-01
  acknowledgement: "{SENTENCE}"
"""
ON = BASE + BLOCK


def block(**over):
    fields = {"acknowledged_by": "alice", "acknowledged_on": "2026-12-01", "acknowledgement": f'"{SENTENCE}"', **over}
    return "dangerously_unattended:\n" + "".join(f"  {k}: {v}\n" for k, v in fields.items() if v is not None)


class FactoryFile(unittest.TestCase):
    def test_absent_is_off(self):
        self.assertIsNone(config.parse(BASE)["unattended"])

    def test_a_whole_acknowledgement_turns_it_on(self):
        self.assertEqual(config.parse(ON)["unattended"], {"acknowledged_by": "alice", "acknowledged_on": "2026-12-01"})
        self.assertEqual(config.parse(BASE + block(acknowledged_on="'2026-12-01'"))["unattended"]["acknowledged_on"], "2026-12-01")

    def test_anything_less_is_refused_in_plain_words(self):
        bad = {
            "a missing login": block(acknowledged_by=None),
            "a bot's login": block(acknowledged_by="'github-actions[bot]'"),
            "a login that is not one": block(acknowledged_by="'a b'"),
            "a missing day": block(acknowledged_on=None),
            "a day of the wrong shape": block(acknowledged_on="'1 Dec 2026'"),
            "a day in the future": block(acknowledged_on="2099-01-01"),
            "a missing sentence": block(acknowledgement=None),
            "another sentence": block(acknowledgement='"I accept."'),
            "the sentence with a word changed": block(acknowledgement='"' + SENTENCE.replace("accept", "take") + '"'),
            "the sentence without its full stop": block(acknowledgement='"' + SENTENCE[:-1] + '"'),
            "a key it does not know": block(expires_on="2027-01-01"),
            "nothing under it": "dangerously_unattended:\n",
            "a word, not a mapping": "dangerously_unattended: yes\n",
        }
        for why, text in bad.items():
            with self.subTest(why=why), self.assertRaises(config.ConfigError) as caught:
                config.parse(BASE + text)
            if why in ("another sentence", "the sentence with a word changed", "a missing sentence"):
                self.assertIn(SENTENCE, str(caught.exception))

    def test_it_needs_an_automatic_reviewer(self):
        without = BASE.replace(f"    automatic: {{account: '{BOT}', passes: [code]}}\n", "")
        with self.assertRaises(config.ConfigError) as caught:
            config.parse(without + BLOCK)
        self.assertIn("automatic reviewer", str(caught.exception))
        with self.assertRaises(config.ConfigError):
            config.parse("spec: factory/0.1\n" + BLOCK)

    def test_today_anywhere_in_the_world_is_not_the_future(self):
        tomorrow_utc = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=10)).date().isoformat()
        self.assertEqual(config.parse(BASE + block(acknowledged_on=tomorrow_utc))["unattended"]["acknowledged_on"], tomorrow_utc)

    def test_this_repository_does_not_turn_it_on(self):
        self.assertIsNone(config.parse((ROOT / "factory.yml").read_text())["unattended"])
        self.assertNotIn("dangerously_unattended:", (ROOT / "starter" / "factory.yml").read_text().replace("# dangerously_unattended", ""))


# ── the review gate ──────────────────────────────────────────────────────────────────────────────────────────────
HIGH = {"review": "high", "files": 1, "areas": ["payments"], "code": ["api/billing/x.py"],
        "reasons": [{"area": "payments", "file": "api/billing/x.py", "rule": "api/billing/**", "why": "moves money"}]}
CODE_ONLY = {"account": BOT, "passes": ["code"]}
BOTH = {"account": BOT, "passes": ["code", "high"]}


def note(verdict, n, association):
    return {"id": n, "created_at": f"2026-01-15T10:{n:02d}:00Z", "body": f"<!-- independent-review sha={HEAD} verdict={verdict} -->\nbody",
            "author_association": association}


class Decide(unittest.TestCase):
    def test_off_an_automatic_pass_on_high_risk_waits_for_a_person_as_before(self):
        self.assertEqual(review_gate.decide(HIGH, HEAD, [note("pass", 1, review_gate.AUTOMATIC)], automatic=CODE_ONLY),
                         review_gate.decide(HIGH, HEAD, [note("pass", 1, review_gate.AUTOMATIC)], automatic=CODE_ONLY, unattended=None))
        self.assertEqual(review_gate.decide(HIGH, HEAD, [note("pass", 1, review_gate.AUTOMATIC)], automatic=CODE_ONLY)[0], "failure")

    def test_on_the_automatic_pass_counts_alone_and_says_so(self):
        state, said = review_gate.decide(HIGH, HEAD, [note("pass", 1, review_gate.AUTOMATIC)], automatic=CODE_ONLY, unattended=review_gate.LIFTED)
        self.assertEqual(state, "success")
        self.assertTrue(said.startswith(review_gate.ALONE + ": unattended mode is on"))
        self.assertLessEqual(len(said), review_gate.DESCRIPTION_LIMIT)
        self.assertEqual(events.decision(state, said)[:2], (events.PASSED, "review.pass_unattended"))

    def test_on_findings_still_send_it_back_and_a_persons_findings_still_stand(self):
        for comments in ([note("findings", 1, review_gate.AUTOMATIC)], [note("findings", 1, "COLLABORATOR"), note("pass", 2, review_gate.AUTOMATIC)],
                         [note("pass", 1, review_gate.AUTOMATIC), note("findings", 2, review_gate.AUTOMATIC)]):
            self.assertEqual(review_gate.decide(HIGH, HEAD, comments, automatic=CODE_ONLY, unattended=review_gate.LIFTED)[0], "failure")

    def test_on_nothing_recorded_is_nothing_passed(self):
        self.assertEqual(review_gate.decide(HIGH, HEAD, [], automatic=CODE_ONLY, unattended=review_gate.LIFTED)[0], "failure")

    def test_a_person_passing_is_an_ordinary_pass(self):
        state, said = review_gate.decide(HIGH, HEAD, [note("pass", 1, "COLLABORATOR")], automatic=CODE_ONLY, unattended=review_gate.LIFTED)
        self.assertEqual((state, said.startswith("Review record for ")), ("success", True))

    def test_a_change_to_the_block_needs_a_person_whatever_passes_says(self):
        state, said = review_gate.decide(HIGH, HEAD, [note("pass", 1, review_gate.AUTOMATIC)], automatic=BOTH, unattended=review_gate.PERSON_ALWAYS)
        self.assertEqual(state, "failure")
        self.assertIn("unattended mode always needs a person", said)
        self.assertEqual(events.decision(state, said)[1], "review.person_needed")
        self.assertEqual(review_gate.decide(HIGH, HEAD, [note("pass", 1, "COLLABORATOR")], automatic=BOTH, unattended=review_gate.PERSON_ALWAYS)[0], "success")


class Hub:
    """The API, for evaluate_one: a pull request's files, its comments, permissions and the factory file at each ref."""
    repo, reviewer_key = REPO, KEY

    def __init__(self, files, comments=(), files_at=None, permissions=None):
        self.files, self.comments = files, list(comments)
        self.files_at = files_at or {}
        self.permissions = {"alice": "write", "bob": "write", **(permissions or {})}
        self.read = []

    def get(self, path):
        if path.startswith("commits/"):
            return {"commit": {"committer": {"date": "2026-01-15T09:00:00Z"}}}
        if path.startswith("collaborators/"):
            login = urllib.parse.unquote(path.split("/")[1])
            if login not in self.permissions:
                raise urllib.error.HTTPError("u", 404, "Not Found", None, None)
            return {"permission": self.permissions[login]}
        raise AssertionError(path)

    def pages(self, path, limit):
        return [dict(f) for f in self.files] if path.endswith("/files") else list(self.comments)

    def raw_file(self, path, ref):
        self.read.append((path, ref))
        if ref not in self.files_at:
            raise urllib.error.HTTPError("u", 404, "Not Found", None, None)
        return self.files_at[ref]


def signed(verdict="pass", n=1):
    body = f"<!-- independent-review sha={HEAD} verdict={verdict} -->\n{review_gate.proof_line(KEY, REPO, 7, HEAD, verdict)}\nbody"
    return {"id": n, "created_at": f"2026-01-15T10:{n:02d}:00Z", "body": body, "author_association": "NONE", "user": {"login": BOT, "type": "Bot"}}


def pr(author="alice", head_repo=REPO, ref="feature"):
    return {"number": 7, "user": {"login": author, "type": "User" if not author.endswith("[bot]") else "Bot"},
            "head": {"sha": HEAD, "ref": ref, "repo": {"full_name": head_repo} if head_repo else None}, "base": {"ref": "main", "sha": LAST}}


BILLING = [{"filename": "api/billing/x.py", "status": "modified"}]
RULES_FILE = [{"filename": "factory.yml", "status": "modified"}]


def judged(rules, files=BILLING, comments=(signed(),), head_file=None, **kw):
    gh = Hub(files, comments, {HEAD: head_file} if head_file is not None else {}, kw.pop("permissions", None))
    found = review_gate.evaluate_one(gh, pr(**kw), config.parse(rules))
    return found, gh


class Evaluate(unittest.TestCase):
    def test_off_a_high_risk_change_waits_for_a_person_exactly_as_before(self):
        found, gh = judged(BASE)
        self.assertEqual(found["state"], "failure")
        self.assertIn("also needs a person's review", found["description"])
        self.assertEqual(gh.read, [])                                  # nothing more is read
        self.assertNotIn("unattended mode", found["tier"]["areas"])

    def test_on_a_signed_automatic_pass_merges_a_high_risk_change(self):
        found, _ = judged(ON)
        self.assertEqual(found["state"], "success")
        self.assertTrue(found["description"].startswith(review_gate.ALONE))

    def test_on_what_the_automatic_reviewer_did_not_sign_still_waits(self):
        unsigned = {**signed(), "body": signed()["body"].replace(signed()["body"].split("\n")[1], "")}
        self.assertEqual(judged(ON, comments=[unsigned])[0]["state"], "failure")
        self.assertEqual(judged(ON, comments=[])[0]["state"], "failure")

    def test_on_a_fork_an_outsider_and_a_bot_still_wait_for_a_person(self):
        for kw in ({"head_repo": "someone/shop"}, {"head_repo": None}, {"author": "carol"}, {"author": "dependabot[bot]"},
                   {"author": "reader", "permissions": {"reader": "read"}}):
            with self.subTest(**{k: str(v) for k, v in kw.items()}):
                found, _ = judged(ON, **kw)
                self.assertEqual(found["state"], "failure")
                self.assertIn("also needs a person's review", found["description"])

    def test_on_a_change_the_builder_built_is_the_projects_own(self):
        found, _ = judged(ON, author=BOT, ref="factory/item-12")
        self.assertEqual(found["state"], "success")

    def test_switching_it_on_needs_a_person_even_when_the_reviewer_may_pass_high_risk(self):
        both = BASE.replace("passes: [code]", "passes: [code, high]")
        found, gh = judged(both, RULES_FILE, head_file=both + BLOCK)
        self.assertEqual(found["state"], "failure")
        self.assertIn("unattended mode", found["tier"]["areas"])
        self.assertIn("always needs a person", found["description"])
        self.assertEqual(gh.read, [("factory.yml", HEAD)])
        # Without the block the same pass counts, as it always has.
        self.assertEqual(judged(both, RULES_FILE, head_file=both + "# a comment\n")[0]["state"], "success")

    def test_rewriting_the_acknowledgement_needs_a_person(self):
        for changed in (ON.replace("acknowledged_by: alice", "acknowledged_by: bob"), ON.replace("2026-12-01", "2026-12-02")):
            found, _ = judged(ON, RULES_FILE, head_file=changed)
            self.assertEqual(found["state"], "failure")
            self.assertIn("always needs a person", found["description"])

    def test_a_change_of_layout_only_is_no_change_to_the_block(self):
        same = BASE + f"dangerously_unattended: {{acknowledged_by: alice, acknowledged_on: 2026-12-01, acknowledgement: \"{SENTENCE}\"}}\n"
        found, _ = judged(ON, RULES_FILE, head_file=same + "# other\n")
        self.assertEqual(found["state"], "success")                   # an ordinary factory file change, passed alone

    def test_turning_it_off_is_an_ordinary_high_risk_change(self):
        found, _ = judged(ON, RULES_FILE, head_file=BASE)
        self.assertEqual(found["state"], "success")
        self.assertNotIn("unattended mode", found["tier"]["areas"])
        off, _ = judged(ON, [{"filename": "factory.yml", "status": "removed"}])
        self.assertNotIn("unattended mode", off["tier"]["areas"])

    def test_what_cannot_be_told_needs_a_person(self):
        for head in ("{not: [yaml", "- a list\n", None):
            with self.subTest(head=head):
                found, _ = judged(ON, RULES_FILE, head_file=head)          # None: GitHub does not give the file
                self.assertEqual(found["state"], "failure")
                self.assertIn("unattended mode", found["tier"]["areas"])

    def test_moving_the_factory_file_away_is_turning_it_off(self):
        found, _ = judged(ON, [{"filename": "old-factory.yml", "previous_filename": "factory.yml", "status": "renamed"}])
        self.assertNotIn("unattended mode", found["tier"]["areas"])

    def test_the_gate_prints_the_warning_every_run(self):
        self.assertIsNone(review_gate.warning(config.parse(BASE)))
        said = review_gate.warning(config.parse(ON))
        self.assertIn("UNATTENDED MODE IS ON", said)
        self.assertIn("alice", said)


# ── the release gate ─────────────────────────────────────────────────────────────────────────────────────────────
def changed(name, status="modified", **more):
    return {"filename": name, "status": status, **more}


def facts(*files, **over):
    return {"event": "merge", "switched_off": False, "last": LAST, "last_is_ancestor": True, "files": list(files), "truncated": False,
            "open_actions": [], "workflow": ".github/workflows/release.yml", **over}


def gate(*files, rules=ON, tier=None, **over):
    cfg = config.parse(rules)
    return rg.decide(rg.lines(cfg)[0], cfg, facts(*files, **over), tier)


def codes(answer):
    return [r["code"] for r in answer["reasons"]]


class ReleaseGate(unittest.TestCase):
    def test_judgement_holds_are_lifted_and_said(self):
        for files in ([changed("api/billing/x.py")], [changed("migrations/0001.sql")], [changed("api/schema/a.json", "added")],
                      [changed("api/x.py"), changed("scripts/release/go.sh")]):
            with self.subTest(files=[f["filename"] for f in files]):
                self.assertEqual(gate(*files, rules=BASE)["outcome"], rg.HOLD)              # off: held, as before
                answer = gate(*files)
                self.assertEqual((answer["outcome"], answer["unattended"]), (rg.RELEASE, True))
                self.assertEqual(codes(answer)[0], rg.UNATTENDED_RELEASE)
                self.assertIn("released without a person: unattended mode is on; without it this would have been held because", answer["reasons"][0]["text"])
                self.assertTrue(all(c == rg.LIFTED for c in codes(answer)[1:]))

    def test_a_line_that_waits_for_a_person_does_not_wait(self):
        waits = ON.replace("unattended: true", "unattended: false")
        self.assertEqual(codes(gate(changed("api/x.py"), rules=BASE.replace("unattended: true", "unattended: false"))), ["unattended.off"])
        answer = gate(changed("api/x.py"), rules=waits)
        self.assertEqual((answer["outcome"], answer["unattended"]), (rg.RELEASE, True))

    def test_nothing_to_release_is_still_nothing(self):
        answer = gate(changed("README.md"), rules=ON.replace("unattended: true", "unattended: false"))
        self.assertEqual(answer["outcome"], rg.NOTHING)

    def test_an_ordinary_release_is_ordinary(self):
        answer = gate(changed("api/x.py"))
        self.assertEqual((answer["outcome"], codes(answer), answer["unattended"]), (rg.RELEASE, ["rules.passed"], False))

    def test_cannot_tell_and_went_wrong_still_hold(self):
        cases = {
            "the rules changed": ((changed("factory.yml"),), {}, "changed.rules"),
            "a workflow changed": ((changed(".github/workflows/deploy.yml"),), {}, "changed.workflow"),
            "a local action changed": ((changed(".github/actions/setup/action.yml"),), {}, "changed.workflow"),
            "an open went-wrong issue": ((changed("api/x.py"),), {"open_actions": ["release-failed"]}, "action.open"),
            "no record of the last release": ((changed("api/x.py"),), {"last": None}, "last.unknown"),
            "history that cannot be told": ((changed("api/x.py"),), {"last_is_ancestor": None}, "last.not_in_history"),
            "a list cut short": ((changed("api/x.py"),), {"truncated": True}, "changes.unknown"),
            "changes not known": ((), {"files": None}, "changes.unknown"),
            "the switch is off": ((changed("api/x.py"),), {"switched_off": True}, "switch.off"),
            "the switch says something odd": ((changed("api/x.py"),), {"switched_off": None}, "switch.off"),
            "actions unreadable": ((changed("api/x.py"),), {"open_actions": None}, "actions.unknown"),
        }
        for why, (files, over, code) in cases.items():
            with self.subTest(why=why):
                answer = gate(*files, **over)
                self.assertEqual(answer["outcome"], rg.HOLD)
                self.assertIn(code, codes(answer))
                self.assertFalse(answer["unattended"])

    def test_a_hold_that_stands_tells_the_person_what_else_would_have_held(self):
        answer = gate(changed("api/billing/x.py"), changed(".github/workflows/deploy.yml"))
        self.assertEqual(answer["outcome"], rg.HOLD)
        texts = [r["text"] for r in answer["reasons"] if r["code"] == "risk.high"]
        self.assertTrue(texts and all("unattended mode is on" in t for t in texts))

    def test_a_level_of_risk_that_cannot_be_placed_still_holds(self):
        unplaced = {"review": "high", "files": 1, "areas": ["the judge failed"], "code": [],
                    "reasons": [{"area": "the judge failed", "file": "(the whole change)", "rule": "-", "why": "-"}]}
        answer = gate(changed("api/x.py"), tier=unplaced)
        self.assertEqual((answer["outcome"], codes(answer)), (rg.HOLD, ["risk.high"]))
        named_none = {"review": "high", "files": 1, "areas": [], "code": [], "reasons": []}
        self.assertEqual(gate(changed("api/x.py"), tier=named_none)["outcome"], rg.HOLD)

    def test_a_persons_start_is_unchanged(self):
        answer = gate(changed("factory.yml"), event="person")
        self.assertEqual((answer["outcome"], codes(answer), answer["unattended"]), (rg.RELEASE, ["person.started"], False))

    def test_off_every_answer_is_what_it_was(self):
        for files, over in (((changed("api/billing/x.py"),), {}), ((changed("migrations/1.sql"), changed("factory.yml")), {}),
                            ((changed("api/x.py"),), {"open_actions": ["release-failed"]}), ((changed("api/x.py"),), {})):
            off = gate(*files, rules=BASE, **over)
            self.assertFalse(off["unattended"])
            self.assertNotIn(rg.LIFTED, codes(off))
            self.assertNotIn(rg.UNATTENDED_RELEASE, codes(off))

    def test_the_release_writes_unattended_only_beside_go(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "out")
            release.write_output({"GITHUB_OUTPUT": out}, True, "release", True)
            release.write_output({"GITHUB_OUTPUT": out}, False, "hold", True)
            release.write_output({"GITHUB_OUTPUT": out}, True, "release", False)
            with open(out) as fh:
                self.assertEqual(fh.read(), "go=true\noutcome=release\nunattended=true\ngo=false\noutcome=hold\ngo=true\noutcome=release\n")

    def test_the_reusable_workflow_marks_such_a_release_for_the_record(self):
        text = (ROOT / ".github" / "workflows" / "release-gate.yml").read_text()
        self.assertIn(f"name: {release.UNATTENDED_STEP}", text)
        self.assertIn("unattended: ${{ steps.decide.outputs.unattended }}", text)
        self.assertIn("if: needs.gate.outputs.go == 'true' && needs.gate.outputs.unattended == 'true'", text)


class Record(unittest.TestCase):
    def test_a_release_let_go_by_the_mode_says_so(self):
        from test_release_events import Hub as Runs, export, gate as gate_job, go, run
        alone = {**go(1), "steps": [{"name": "Run echo", "conclusion": "success"}, {"name": release.UNATTENDED_STEP, "conclusion": "success"}]}
        plain = {**go(2), "steps": [{"name": "Run echo", "conclusion": "success"}, {"name": release.UNATTENDED_STEP, "conclusion": "skipped"}]}
        found = export(Runs([run(1, "a" * 40), run(2, "c" * 40)], {1: [gate_job(1), alone], 2: [gate_job(2), plain]}))
        started = [e for e in found if e["type"] == "shipment.started"]
        self.assertEqual([(e.get("reason") or {}).get("code") for e in started], ["gate.unattended", None])
        self.assertEqual(events.problems(started[0]), [])


# ── hoppers ──────────────────────────────────────────────────────────────────────────────────────────────────────
HOPPERS = """
hoppers:
  - id: ideas
    label: idea
  - id: people
    label: for-people
    pick_up: person
bin:
  label: factory-bin
"""


class Hoppers(unittest.TestCase):
    def test_off_a_hopper_that_does_not_say_waits_for_a_person(self):
        wanted = hoppers.settings(config.parse(BASE + HOPPERS))
        self.assertEqual([h["pick_up"] for h in wanted["hoppers"]], ["person", "person"])

    def test_on_a_hopper_that_does_not_say_lets_an_agent_start_but_one_that_says_person_still_waits(self):
        wanted = hoppers.settings(config.parse(ON + HOPPERS))
        self.assertEqual([(h["pick_up"], h.get("unattended")) for h in wanted["hoppers"]], [("agent", True), ("person", None)])
        builder = wanted["builder"]
        issue = {"number": 3, "user": {"login": "alice"}, "labels": [{"name": "idea"}]}
        self.assertEqual(hoppers.may_start(issue, wanted["hoppers"][0], builder, lambda login: login == "alice"),
                         (True, "its hopper lets an agent start: unattended mode is on"))
        self.assertEqual(hoppers.may_start(issue, wanted["hoppers"][1], builder, lambda login: True), (False, "its hopper waits for a person"))

    def test_on_a_request_from_someone_who_cannot_write_still_waits(self):
        wanted = hoppers.settings(config.parse(ON + HOPPERS))
        issue = {"number": 3, "user": {"login": "passer-by"}, "labels": [{"name": "idea"}]}
        self.assertEqual(hoppers.may_start(issue, wanted["hoppers"][0], wanted["builder"], lambda login: False),
                         (False, "it was not written by someone who may write to this repository"))

    def test_on_the_builder_needs_the_bins_label_and_is_told_why(self):
        with self.assertRaises(hoppers.HopperError) as caught:
            hoppers.settings(config.parse(ON + "hoppers:\n  - id: ideas\n    label: idea\n"))
        self.assertIn("unattended mode", str(caught.exception))
        hoppers.settings(config.parse(BASE + "hoppers:\n  - id: ideas\n    label: idea\n"))       # off: fine, as before


# ── saying so ────────────────────────────────────────────────────────────────────────────────────────────────────
class Saying(unittest.TestCase):
    def test_the_description_says_who_and_when(self):
        self.assertIsNone(describe.describe(config.parse(BASE), REPO)["unattended"])
        self.assertEqual(describe.describe(config.parse(ON), REPO)["unattended"], {"acknowledged_by": "alice", "acknowledged_on": "2026-12-01"})
        hopper = describe.describe(config.parse(ON + HOPPERS), REPO)["hoppers"][0]
        self.assertEqual((hopper["pick_up"], hopper.get("unattended")), ("agent", True))

    def test_the_status_report_opens_with_it(self):
        report = {"repository": REPO, "as_of": "2026-12-04T10:00:00Z", "days": 7, "review_station": True, "open": [], "accepted": [], "closed": [],
                  "summary": {"accepted": 0, "accepted_first_time": 0, "send_backs": 0, "test_failures": 0, "tests_recorded": True, "median_minutes_to_accept": None},
                  "lines": [], "hoppers": None, "unattended": {"acknowledged_by": "alice", "acknowledged_on": "2026-12-01"}}
        text = status.render(report)
        self.assertTrue(text.splitlines()[2].startswith("UNATTENDED MODE IS ON, acknowledged by @alice on 2026-12-01."))
        self.assertIn("Nothing waits for a person", " ".join(text.split()))
        self.assertTrue(all(status.columns(line) <= status.WIDTH for line in text.splitlines()))
        self.assertNotIn("UNATTENDED", status.render({**report, "unattended": None}))

    def test_the_floor_has_a_band_that_is_drawn_from_the_shape_as_text(self):
        page = (ROOT / "factory" / "app_page.html").read_text()
        self.assertIn('<div id="unattended" class="unattended" role="alert" hidden>', page)
        self.assertIn('document.getElementById("unattended-said").textContent', page)
        self.assertNotIn(" style=", page)
        self.assertIn("border-bottom: 3px solid var(--stop)", page)

    def test_the_record_page_says_it_too(self):
        from factory import page
        passed = {"type": "station.finished", "time": "2026-12-04T10:00:00Z", "change": {"number": 7, "commit": HEAD}, "station": "qa",
                  "outcome": "pass", "actor": {"kind": "system"}, "reason": {"code": "review.pass_unattended", "text": "x"}}
        plain = {**passed, "change": {"number": 8, "commit": HEAD}, "reason": None}
        found = page.steps([passed, plain])
        self.assertEqual((found[7]["steps"][0].get("alone"), found[8]["steps"][0].get("alone")), (True, None))
        template = (ROOT / "factory" / "page_template.html").read_text()
        self.assertIn('<p class="unattended" id="unattended" role="alert" hidden></p>', template)
        self.assertIn("Passed by the automatic review alone: unattended mode is on", template)

    def test_the_guide_gives_the_sentence_word_for_word_and_is_published(self):
        guide = (ROOT / "docs" / "UNATTENDED.md").read_text()
        self.assertIn(SENTENCE, guide)
        self.assertIn("FACTORY_UNATTENDED_RELEASES", guide)
        site = (ROOT / "site" / "build.py").read_text()
        self.assertIn('"unattended"', site)


if __name__ == "__main__":
    unittest.main()
