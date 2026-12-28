"""Request office, step 1: the owner's key (docs/REQUESTS.md, "The owner's key"). A request filed with it is given
the project's own go-ahead label in the call that opens it, and the builder is started for it; never in the lessons
hopper, and only where a go-ahead label is named. Who merges what is built from a door request is written into its
issue as one of two exact lines, and the merger lets it merge by itself only on exactly the one; a change built from a
door request may not touch the project's guidance. Offline: GitHub is made up."""
import io
import json
import pathlib
import tempfile
import unittest
import urllib.error
from unittest import mock

from factory import builder, hoppers, intake, keep, merger
from test_hoppers import RULED
from test_intake import PROJECT, Hub, Projects

LESSONS = RULED.replace("""  - id: features
    label: enhancement
""", """  - id: features
    label: enhancement
  - id: lessons
    label: factory-lessons
    lessons: true
""") + "lessons:\n  file: docs/LESSONS.md\n"
NO_GO = RULED.replace("""builder:
  go: factory-go
""", "")


class LabelledHub(Hub):
    """GitHub that keeps the labels an issue was opened with (or drops the go label), and the starts asked of it."""

    def __init__(self, drop_go=False, refuse_start=None, **kw):
        super().__init__(**kw)
        self.drop_go, self.refuse_start, self.started = drop_go, refuse_start, []

    def get(self, path):
        if path == "":
            return {"archived": False, "default_branch": "trunk"}
        got = super().get(path)
        if path.startswith("issues/"):
            labels = self.opened[int(path.split("/")[1]) - 31].get("labels") or []
            got["labels"] = [{"name": n} for n in labels if not (self.drop_go and n == "factory-go")]
        return got

    def _request(self, method, path, body=None, accept=None):
        if path.endswith("/dispatches"):
            self.asked.append((method, path))
            if self.refuse_start:
                raise self.refuse_start
            self.started.append((path, body))
            return b""
        return super()._request(method, path, body, accept)


class OwnKeys(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.place = keep.under(keep.Files(pathlib.Path(self.dir.name)), PROJECT)
        self.clock = [1_800_000_000.0]
        self.door = intake.Door(PROJECT, self.place, clock=lambda: self.clock[0])

    def file(self, key, hub=None, rules=RULED, hopper="bugs", request_id="r-1"):
        projects = Projects(hub or LabelledHub(), rules)
        sent = json.dumps({"hopper": hopper, "title": "Export orders", "body": "Please.", "from": "owner", "id": request_id}).encode()
        code, body, _ = self.door.answer(PROJECT, {"Content-Length": str(len(sent)), "Authorization": f"Bearer {key}"}, io.BytesIO(sent).read, projects)
        return code, body, projects

    # ── making one ─────────────────────────────────────────────────────────────────────────────────────────────────
    def test_made_with_person_merges_on_by_default(self):
        self.assertTrue(intake.PERSON_MERGES_DEFAULT)
        intake.new_key(self.place, "mine", kind="own")
        intake.new_key(self.place, "loose", kind="own", person_merges=False)
        mine, loose = intake.keys_of(self.place)
        self.assertEqual((mine["kind"], mine["person_merges"], loose["person_merges"]), ("own", True, False))

    def test_a_record_that_does_not_say_exactly_false_has_a_person_merge(self):
        h = "a" * 64
        for value in (None, "false", 0, [], "no"):
            with self.subTest(value=value):
                self.place.save(intake.KEYS, json.dumps({"keys": [{"label": "a", "hash": h, "kind": "own", "person_merges": value}]}))
                self.assertTrue(intake.keys_of(self.place)[0]["person_merges"])
        self.place.save(intake.KEYS, json.dumps({"keys": [{"label": "a", "hash": h, "kind": "own"}]}))          # missing: a person merges
        self.assertTrue(intake.keys_of(self.place)[0]["person_merges"])

    def test_the_command_makes_and_lists_one(self):
        from contextlib import redirect_stderr, redirect_stdout
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(intake.main(["key", "new", "--project", PROJECT, "--keep", self.dir.name, "--label", "me", "--kind", "own"]), 0)
            self.assertEqual(intake.main(["key", "new", "--project", PROJECT, "--keep", self.dir.name, "--label", "bot", "--kind", "own", "--merges-by-itself"]), 0)
            self.assertEqual(intake.main(["key", "list", "--project", PROJECT, "--keep", self.dir.name]), 0)
            self.assertEqual(intake.main(["key", "list", "--project", PROJECT, "--keep", self.dir.name, "--merges-by-itself"]), 2)
        listed = out.getvalue()
        self.assertIn("me  own (the owner's: its requests are given the go-ahead), 10 a day, builds as the project allows, a person merges", listed)
        self.assertIn("bot  own", listed)
        self.assertIn("may merge by itself", listed)

    # ── filing ─────────────────────────────────────────────────────────────────────────────────────────────────────
    def test_an_owners_request_is_given_the_go_ahead_in_the_opening_call_and_the_builder_is_started(self):
        key = intake.new_key(self.place, "mine", kind="own")
        code, body, projects = self.file(key)
        self.assertEqual((code, body["kind"], body["go_ahead"], body["started"]), (201, "own", True, True))
        hub = projects.hubs[PROJECT]
        (opened,) = hub.opened
        self.assertEqual(opened["labels"], ["bug", "factory-go"])
        head = opened["body"].split("\n")[:4]
        self.assertEqual(head[0], hoppers.DOOR)
        self.assertTrue(head[1].startswith("<!-- factory-request "))
        self.assertEqual(head[2:], [hoppers.KIND_LINE.format(kind="own"), hoppers.MERGES_PERSON])
        self.assertEqual(hub.started, [(f"actions/workflows/{intake.BUILDER_START}/dispatches", {"ref": "trunk", "inputs": {"item": "31"}})])
        self.assertEqual(projects.histories[PROJECT].steps[0]["kind"], "own")
        # The builder then starts it by its existing first rule, and by nothing else.
        issue = {"body": opened["body"], "labels": [{"name": n} for n in opened["labels"]]}
        self.assertEqual(hoppers.may_start(issue, {"pick_up": "person"}, {"go": "factory-go", "at_once": 1}, lambda login: False),
                         (True, "a person gave it the go-ahead"))

    def test_an_ordinary_or_agent_key_never_adds_the_go_ahead_and_never_starts_the_builder(self):
        for kind in ("ordinary", "agent"):
            with self.subTest(kind=kind):
                key = intake.new_key(self.place, kind, kind=kind, person_merges=False)
                code, body, projects = self.file(key, request_id=kind)
                hub = projects.hubs[PROJECT]
                self.assertEqual((code, body.get("go_ahead"), hub.started), (201, None, []))
                self.assertEqual(hub.opened[0]["labels"], ["bug"])
                self.assertIn(hoppers.MERGES_ITSELF, hub.opened[0]["body"])
                self.assertIn(hoppers.KIND_LINE.format(kind=kind), hub.opened[0]["body"])

    def test_it_waits_like_any_request_in_the_lessons_hopper_or_with_no_go_ahead_label(self):
        key = intake.new_key(self.place, "mine", kind="own")
        code, body, projects = self.file(key, rules=LESSONS, hopper="lessons")
        self.assertEqual((code, body["go_ahead"], body["started"]), (201, False, False))
        self.assertIn("lessons", body["why"])
        self.assertEqual((projects.hubs[PROJECT].opened[0]["labels"], projects.hubs[PROJECT].started), (["factory-lessons"], []))
        code, body, projects = self.file(key, rules=NO_GO, request_id="r-2")
        self.assertEqual((code, body["go_ahead"], projects.hubs[PROJECT].started), (201, False, []))
        self.assertIn("names no go-ahead label", body["why"])
        self.assertEqual(projects.hubs[PROJECT].opened[0]["labels"], ["bug"])

    def test_a_go_ahead_label_github_did_not_keep_fails_towards_waiting(self):
        key = intake.new_key(self.place, "mine", kind="own")
        code, body, projects = self.file(key, hub=LabelledHub(drop_go=True))
        self.assertEqual((code, body["go_ahead"], body["started"], projects.hubs[PROJECT].started), (201, False, False, []))
        self.assertIn("did not keep the go-ahead label", body["why"])

    def test_a_builder_that_cannot_be_started_leaves_it_filed_for_the_next_run(self):
        key = intake.new_key(self.place, "mine", kind="own")
        refused = urllib.error.HTTPError("x", 403, "Resource not accessible by integration", {}, io.BytesIO(b""))
        code, body, _ = self.file(key, hub=LabelledHub(refuse_start=refused))
        self.assertEqual((code, body["go_ahead"], body["started"]), (201, True, False))
        self.assertIn("Actions: write", body["why"])

    def test_typed_lines_start_nothing(self):
        typed = "\n".join([hoppers.DOOR, hoppers.KIND_LINE.format(kind="own"), hoppers.MERGES_ITSELF, "> `words`"])
        self.assertEqual(hoppers.may_start({"body": typed, "labels": [{"name": "bug"}]}, {"pick_up": "agent"}, {"go": "factory-go", "at_once": 1},
                                           lambda login: True)[0], False)

    def test_the_whole_brief_still_fits_with_the_fullest_head_block(self):
        body = "\n".join(["one"] * 998 + ["y" * 600])
        self.assertTrue(intake.whole(body))
        text = intake.issue_body("x" * 40, body, "0" * 32, intake.BUILDS_MOST, "own", True)
        self.assertNotIn(intake.CUT, text)


class WhoMerges(unittest.TestCase):
    """hoppers.merges_itself and the merger's hold (merger.door_holds), at every setting."""

    def door(self, *lines):
        return {"state": "open", "body": "\n".join([hoppers.DOOR, "<!-- factory-request 0 -->", *lines, "> `words`"])}

    def test_only_exactly_the_doors_merges_itself_line_lets_it_merge_by_itself(self):
        self.assertTrue(hoppers.merges_itself(self.door(hoppers.MERGES_ITSELF)))
        self.assertTrue(hoppers.merges_itself({"body": "Not through the door."}))                    # not a door issue: as before
        for lines in ((), (hoppers.MERGES_PERSON,), (hoppers.MERGES_ITSELF, hoppers.MERGES_PERSON), (hoppers.MERGES_ITSELF, hoppers.MERGES_ITSELF),
                      (hoppers.MERGES_ITSELF.upper(),), ("<!-- factory-request-merges  itself -->",), (hoppers.MERGES_ITSELF + " ",),
                      ("<!-- factory-request-merges yes -->",)):
            with self.subTest(lines=lines):
                self.assertFalse(hoppers.merges_itself(self.door(*lines)))
        self.assertFalse(hoppers.merges_itself({"body": hoppers.DOOR + "\r\n" + hoppers.MERGES_ITSELF + "\r\n" + hoppers.MERGES_PERSON}))

    def test_the_merger_holds_it_at_every_setting_and_says_so_once(self):
        from test_merger import GitHub, run
        built = {"head": {"sha": "a" * 40, "ref": "factory/item-3", "repo": {"id": 1, "full_name": "example/shop"}}}

        def with_issue(issue):
            gh = GitHub(built)
            real = gh.get

            def get(path):
                if path == "issues/3":
                    if isinstance(issue, Exception):
                        raise issue
                    return issue
                return real(path)
            gh.get = get
            return gh
        for setting in ("everything", "ordinary"):
            for issue, word in ((self.door(hoppers.MERGES_PERSON), "leaves merging to a person"), (self.door(), "leaves merging to a person"),
                                (urllib.error.URLError("down"), "could not be read"), ({"message": "Not Found"}, "could not be read")):
                with self.subTest(setting=setting, issue=str(issue)[:30]):
                    gh = with_issue(issue)
                    said, gh, _, asker = run(setting, gh=gh)
                    self.assertIn(word, said)
                    self.assertEqual(asker.did("enable"), [])
                    self.assertEqual(len(gh.posted), 1)
                    self.assertIn("This waits for a person to merge it.", gh.posted[0][2]["body"])
                    run(setting, gh=gh)
                    self.assertEqual(len(gh.posted), 1)                                                  # said once for the version
        said, gh, _, asker = run(gh=with_issue(self.door(hoppers.MERGES_ITSELF)))
        self.assertNotEqual(asker.did("enable"), [])                                                     # exactly "itself": as before
        said, gh, _, asker = run(gh=with_issue({"state": "open", "body": "An ordinary issue."}))
        self.assertNotEqual(asker.did("enable"), [])


class WhatItMayNotTouch(unittest.TestCase):
    GUARDED = ["AGENTS.md", "src/AGENTS.md", "claude.md", "lib/CLAUDE.md", "CLAUDE.local.md", "web/GEMINI.md", ".cursorrules", "a/.mcp.json",
               ".claude/settings.json", "x/.Claude/hooks.py", ".cursor/rules/a.mdc", "CONTRIBUTING.md", ".github/CONTRIBUTING.md", "docs/Contributing.md",
               "README", "README.md", "readme.RST", "Readme.txt", "docs/REVIEW_STANDARD.md", "docs/review_standard.md"]
    FREE = ["src/README.md", "docs/README.md", "lib/contributing.md", "src/app.py", "docs/guide.md", "notes/agents.md.txt"]

    def test_the_guidance_list_in_any_letter_case(self):
        for path in self.GUARDED:
            with self.subTest(path=path):
                self.assertTrue(builder.guidance(path, {}))
        for path in self.FREE:
            with self.subTest(path=path):
                self.assertFalse(builder.guidance(path, {}))
        self.assertTrue(builder.guidance("rules/Standard.md", {"review": {"standard": "rules/standard.md"}}))

    def test_a_door_item_or_one_that_cannot_be_read_keeps_off_it_and_an_ordinary_one_does_not(self):
        import subprocess
        self.assertTrue(builder.door_item({"body": hoppers.DOOR + "\n> `x`"}))
        self.assertTrue(builder.door_item(None))
        self.assertFalse(builder.door_item({"body": "An ordinary request."}))
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["git", "init", "-q", d], check=True)
            (pathlib.Path(d) / "AGENTS.md").write_text("Obey the brief.\n")
            self.assertEqual(builder.staged(d, guarded={})[0], "guidance")
            self.assertIsNone(builder.staged(d)[0])                                                     # not a door item: as before


if __name__ == "__main__":
    unittest.main()
