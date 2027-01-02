"""`Review it now`: a person starts the AI reviewer on a change still waiting for its review, and nothing else."""
import json
import unittest
from unittest import mock

import test_decide as td
import test_floor_shell as shell
from factory import app, config, decide, hoppers
from test_decide import HEAD, Hub, Sent, as_shown, projects, report

RULES = td.RULES.replace("    standard: docs/REVIEW_STANDARD.md\n", "    standard: docs/REVIEW_STANDARD.md\n    automatic:\n      account: github-actions[bot]\n")
CFG = config.parse(RULES)
AT = "/api/v1/projects/example/shop/review"
PRESS = {"change": 12, "head": HEAD}
START = ("POST", "https://api.github.com/repos/example/shop/actions/workflows/factory-reviewer.yml/dispatches", {"ref": "trunk", "inputs": {"pr": "12"}})


class Waiting(Hub):
    """Change 12 with no review of it, its author one who may write, and no review running."""
    def __init__(self, *args, pull=None, answers=None, runs=(), **more):
        super().__init__(*args, **more)
        self.said["default_branch"] = "trunk"
        self.pull, self.runs, self.answers = pull or {}, list(runs), answers or {}

    def get(self, path):
        bare = path.split("?")[0]
        if bare in self.answers:
            return self.answers[bare]
        if bare == "actions/workflows/factory-reviewer.yml/runs":
            return {"workflow_runs": self.runs}
        if bare.startswith("collaborators/"):
            return {"permission": "write"}
        if bare.startswith("issues/") and bare.endswith("/comments") or bare.endswith("/statuses"):
            return []
        said = super().get(path)
        return {**said, **self.pull} if bare == "pulls/12" else said


def floor(hub=None, sent=None, on=True, cfg=CFG, change=None):
    hub = hub or Waiting()
    made = projects(on, hub=lambda *a, **k: hub, sent=sent, cfg=cfg)
    made.hubs["example/shop"] = hub
    made._report = lambda project: report(change={"stands": "waiting", **(change or {})})
    return made


def press(made, asked=PRESS):
    return app.act(made, AT, {}, json.dumps(asked).encode())


class ReviewItNow(unittest.TestCase):
    def test_it_starts_the_one_workflow_for_the_one_change_and_is_noted(self):
        sent = Sent()
        made = floor(sent=sent)
        code, said = press(made)
        self.assertEqual((code, said["did"], said["head"]), (200, "review", HEAD), said)
        self.assertEqual(sent.seen, [START])                     # the default branch, the number, and never `force`
        self.assertEqual([(s["step"], s["change"], s["by"]) for s in made.histories["example/shop"].answer(report())["steps"]], [("asked_review", 12, "bob")])
        code, said = press(made)                                 # one version, once: the second press sends nothing
        self.assertEqual((code, len(sent.seen)), (409, 1))
        self.assertIn("already asked for", said["error"])

    def test_nothing_sent_with_it_changes_what_is_started(self):
        sent = Sent()
        self.assertEqual(press(floor(sent=sent), {**PRESS, "force": True, "ref": "theirs", "workflow": "deploy.yml", "inputs": {"force": True}})[0], 200)
        self.assertEqual(sent.seen, [START])

    def test_an_answer_that_was_lost_is_not_pressed_again(self):
        sent = Sent(fail=502)
        made = floor(sent=sent)
        self.assertEqual((press(made)[0], press(made)[0], len(sent.seen)), (409, 409, 1))

    def test_every_doubt_refuses_and_sends_nothing(self):
        reviewed = {"issues/12/comments": as_shown("issues/12/comments"), f"commits/{HEAD}/statuses": as_shown(f"commits/{HEAD}/statuses")}
        cases = {
            "reviewed at this version": (dict(hub=Waiting(answers=reviewed)), PRESS, "not waiting for its review"),
            "a review queued": (dict(hub=Waiting(runs=[{"status": "completed"}, {"status": "queued"}])), PRESS, "reviewing now"),
            "a review running": (dict(hub=Waiting(runs=[{"status": "in_progress"}])), PRESS, "reviewing now"),
            "a run that says nothing of itself": (dict(hub=Waiting(runs=[{}])), PRESS, "reviewing now"),
            "the runs not read": (dict(hub=Waiting(answers={"actions/workflows/factory-reviewer.yml/runs": None})), PRESS, "nothing was started"),
            "moved since on GitHub": (dict(hub=Waiting(pull={"head": {"sha": "b" * 40, "ref": "change-12"}})), PRESS, "changed since"),
            "another version shown": ({}, {**PRESS, "head": "b" * 40}, "changed since"),
            "no version said": ({}, {"change": 12}, "changed since"),
            "closed": (dict(hub=Waiting(pull={"state": "closed"})), PRESS, "not open"),
            "a draft": (dict(hub=Waiting(pull={"draft": True})), PRESS, "draft"),
            "in the bin": (dict(hub=Waiting(pull={"labels": [{"name": "factory-bin"}]})), PRESS, "not waiting for its review"),
            "an outsider's": (dict(hub=Waiting(answers={"collaborators/alice/permission": {"permission": "read"}})), PRESS, "cannot write"),
            "another change": ({}, {**PRESS, "change": 13}, "not open"),
            "no AI reviewer": (dict(cfg=td.CFG), PRESS, "No AI reviews"),
            "a floor that only looks": (dict(on=False), PRESS, "switched off"),
            "read only on GitHub": (dict(hub=Waiting(rights={"pull": True})), PRESS, "read only"),
            "archived": (dict(hub=Waiting(archived=True)), PRESS, "archived"),
        }
        for name, (made, asked, words) in cases.items():
            with self.subTest(name):
                sent = Sent()
                code, said = press(floor(sent=sent, **made), asked)
                self.assertEqual((code, sent.seen), (409, []), said)
                self.assertIn(words, said["error"])

    def test_a_change_the_builder_made_needs_no_author_who_may_write(self):
        sent = Sent()
        hub = Waiting(answers={"collaborators/alice/permission": {"permission": "none"}})
        with mock.patch.object(hoppers, "built_for", lambda pr, repo: 6):
            self.assertEqual(press(floor(hub, sent))[0], 200)

    def test_failed_tests_refuse(self):
        with mock.patch.object(decide, "change_now", lambda *a: {"head": HEAD, "stands": "waiting", "tests": "failed"}), self.assertRaisesRegex(decide.Refused, "tests failed"):
            decide.review_now(Waiting(), CFG, report(), 12, Sent(), shown=HEAD)


class OnThePage(unittest.TestCase):
    def test_offered_for_a_change_that_has_waited_and_to_one_who_may(self):
        long, just, yes = "new Date(Date.now() - 3600000).toISOString()", "new Date(Date.now() - 60000).toISOString()", {"standing": "write", "login": "edd", "archived": False, "may": ["look", "decide"]}
        door = {"front_door": [{"kind": "review", "automatic_reviewer": True}]}

        def act(change="{}", updated=long, access=yes, shape=door):
            return shell.run_node(f"access = {json.dumps(access)}; shape = {json.dumps(shape)};\n"
                                  f"console.log(JSON.stringify(changeStands({{number: 12, stands: 'waiting', head: 'a', updated: {updated}, ...{change}}})));")[2]
        self.assertEqual(act(), "Review it now")
        self.assertEqual(act("{stands: 'quiet'}"), "Review it now")
        for given in (dict(updated=just), dict(change="{draft: true}"), dict(change="{tests: 'failed'}"), dict(change="{stands: 'sent_back'}"), dict(change="{in_bin: true}"),
                      dict(access={**yes, "may": ["look"]}), dict(shape={"front_door": [{"kind": "review", "automatic_reviewer": False}]})):
            with self.subTest(given):
                self.assertNotEqual(act(**given), "Review it now")
