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
import made_up_http as httperror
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
            got["user"] = {"login": "example-owner", "type": "User"}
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
        # The builder's own limits (builder.pick, read once a minute): nothing holds it unless a test says so.
        self.limit = mock.patch.object(builder, "pick", lambda *a, **k: {"why": "nothing waiting may be started", "said": {"stopped": "", "full": "", "held": {}}})
        self.limit.start()
        self.addCleanup(self.limit.stop)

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
        self.assertIn("me  own (the owner's: its requests are given the go-ahead), no day's allowance (the hour's applies), builds as the project allows, a person merges", listed)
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
        self.assertEqual(opened["body"].split("\n")[4], hoppers.KEY_LINE.format(key=intake.requester_key(intake.hashed(key))))
        # Started for no item in particular: the builder takes the fair next request, so this one jumps no queue.
        self.assertEqual(hub.started, [(f"actions/workflows/{intake.BUILDER_START}/dispatches", {"ref": "trunk"})])
        self.assertIn("takes requests in turn between requesters, so this one may not be the one it builds now", body["why"])
        self.assertEqual(projects.histories[PROJECT].steps[0]["kind"], "own")
        # The builder then starts it by its existing first rule, and by nothing else: while the account that opened it
        # (the server's own, which may write) may still write (0.127.0).
        issue = {"body": opened["body"], "labels": [{"name": n} for n in opened["labels"]], "user": {"login": "example-owner"}}
        writes = lambda login: login == "example-owner"      # noqa: E731
        self.assertEqual(hoppers.may_start(issue, {"pick_up": "person"}, {"go": "factory-go", "at_once": 1}, writes),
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
        unread = LabelledHub()
        unread.get = (lambda real: lambda path: (_ for _ in ()).throw(urllib.error.URLError("down")) if path.startswith("issues/") else real(path))(unread.get)
        code, body, projects = self.file(key, hub=unread, request_id="r-2")
        self.assertEqual((code, body["go_ahead"], body["started"], projects.hubs[PROJECT].started), (201, False, False, []))
        self.assertIn("could not be read back", body["why"])                                   # said as it is, not as a dropped label

    def test_a_builder_that_cannot_be_started_leaves_it_filed_for_the_next_run(self):
        key = intake.new_key(self.place, "mine", kind="own")
        refused = httperror.HTTPError("x", 403, "Resource not accessible by integration", {}, io.BytesIO(b""))
        code, body, _ = self.file(key, hub=LabelledHub(refuse_start=refused))
        self.assertEqual((code, body["go_ahead"], body["started"]), (201, True, False))
        self.assertIn("Actions: write", body["why"])

    def test_the_builder_is_not_started_when_it_would_start_nothing_new(self):
        key = intake.new_key(self.place, "mine", kind="own")
        mine = "example-owner#" + intake.requester_key(intake.hashed(key))
        said = "no new request of this requester's is started while 3 of their requests' built changes are in the bin (#60, #61, #62)"
        for limits, words in (({"stopped": "", "full": "", "held": {mine: said}}, "no new request of yours is started while 3 of your requests' built changes"),
                              ({"stopped": "no new item is started for anybody: 10", "full": "", "held": {}}, "for anybody"),
                              ({"stopped": "", "full": "1 item is in progress already", "held": {}}, "in progress already")):
            with self.subTest(words=words), mock.patch.object(builder, "pick", lambda *a, **k: {"why": "x", "said": limits}):
                self.clock[0] += intake.LIMIT_SECONDS + 1
                code, body, projects = self.file(key, request_id=f"w-{len(words)}")
                self.assertEqual((code, body["go_ahead"], body["started"], projects.hubs[PROJECT].started), (201, True, False, []))
                self.assertIn(words, body["why"])
        with mock.patch.object(builder, "pick", lambda *a, **k: {"why": "x", "said": {"stopped": "", "full": "", "held": {"alice": said}}}):
            self.clock[0] += intake.LIMIT_SECONDS + 1
            self.assertTrue(self.file(key, request_id="others-held")[1]["started"])       # somebody else's limit: not ours
        scans = []
        with mock.patch.object(builder, "pick", lambda *a, **k: scans.append(1) or {"why": "", "said": {"stopped": "", "full": "", "held": {}}}):
            self.clock[0] += intake.LIMIT_SECONDS + 1
            for n in range(3):                                                                    # three filed together: one reading
                self.assertTrue(self.file(key, request_id=f"t-{n}")[1]["started"])
        self.assertEqual(len(scans), 1)
        with mock.patch.object(builder, "pick", mock.Mock(side_effect=OSError("down"))):
            self.clock[0] += intake.LIMIT_SECONDS + 1
            code, body, projects = self.file(key, request_id="u-1")
        self.assertEqual((body["started"], projects.hubs[PROJECT].started), (False, []))

    def test_the_builders_limits_are_read_before_the_lock_so_nobody_else_waits_for_them(self):
        import threading
        import time
        key, other = intake.new_key(self.place, "mine", kind="own"), intake.new_key(self.place, "form")
        going, release = threading.Event(), threading.Event()

        def slow(*a, **k):
            going.set()
            release.wait(5)
            return {"why": "", "said": {"stopped": "", "full": "", "held": {}}}
        self.assertIsInstance(self.door.lock, type(threading.Lock()))                  # a plain lock again
        with mock.patch.object(builder, "pick", slow):
            self.clock[0] += intake.LIMIT_SECONDS + 1
            owner = threading.Thread(target=self.file, args=(key,), kwargs={"request_id": "slow"})
            owner.start()
            self.assertTrue(going.wait(5))                                              # the owner's filing is reading the limits
            started = time.monotonic()
            self.assertEqual(self.file(other, request_id="meanwhile")[0], 201)         # another key files meanwhile
            self.assertLess(time.monotonic() - started, 2)
            release.set()
            owner.join(5)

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

    def test_what_the_builder_recorded_on_the_pull_request_holds_whatever_the_issue_says_now(self):
        """0.127.0: the issue's opener can edit it (delete the door's mark, or change "person" to "itself"); the pull
        request's own record, which they cannot edit, is read first."""
        from test_merger import GitHub, run
        recorded = builder.describe({"item": 3, "summary": [], "untested": ""}, "alice", "person")
        self.assertEqual(recorded.strip().split("\n")[-2:], [hoppers.DOOR_RECORD.format(how="person"), hoppers.REQUESTER_MARK.format(who="alice")])
        built = {"head": {"sha": "a" * 40, "ref": "factory/item-3", "repo": {"id": 1, "full_name": "example/shop"}}, "body": recorded}
        for body in ("An ordinary issue: the mark deleted.", "\n".join([hoppers.DOOR, hoppers.MERGES_ITSELF, "> `words`"])):
            with self.subTest(body=body[:30]):
                gh = GitHub(built)
                real = gh.get
                gh.get = lambda path, real=real, body=body: {"state": "open", "body": body} if path == "issues/3" else real(path)
                said, gh, _, asker = run(gh=gh)
                self.assertIn("leaves merging to a person", said)
                self.assertEqual(asker.did("enable"), [])

    def test_the_record_is_found_where_the_requester_could_not_be_named(self):
        """F202B remark 4: an issue whose opener could not be named (hoppers.requester said "(not known)") still has its
        record found, and the change is held for a person."""
        from test_merger import GitHub, run
        body = builder.describe({"item": 3, "summary": [], "untested": ""}, hoppers.NOT_KNOWN, "person")
        self.assertEqual(hoppers.door_recorded({"body": body}), "person")
        self.assertNotIn("factory-requester", body)                                     # no mark that would not read back
        built = {"head": {"sha": "a" * 40, "ref": "factory/item-3", "repo": {"id": 1, "full_name": "example/shop"}}, "body": body}
        gh = GitHub(built)
        real = gh.get
        gh.get = lambda path: {"state": "open", "body": "the mark deleted"} if path == "issues/3" else real(path)
        said, gh, _, asker = run(gh=gh)
        self.assertIn("leaves merging to a person", said)
        self.assertEqual(asker.did("enable"), [])

    def test_the_record_is_read_from_its_fixed_place_only(self):
        person, itself, who = hoppers.DOOR_RECORD.format(how="person"), hoppers.DOOR_RECORD.format(how="itself"), hoppers.REQUESTER_MARK.format(who="alice")
        self.assertEqual(hoppers.door_recorded({"body": f"Fixes #3\n\n{person}\n{who}\n"}), "person")
        self.assertEqual(hoppers.door_recorded({"body": f"Fixes #3\n{itself}\n"}), "itself")
        for body in (f"{person}\nmore words\n{who}", f"> `{person}`\n{who}", f"{who}\n{person}x", "Fixes #3", "", None):
            with self.subTest(body=body):
                self.assertIsNone(hoppers.door_recorded({"body": body}))
        self.assertEqual(builder.door_record({"body": "\n".join([hoppers.DOOR, hoppers.MERGES_ITSELF])}), "itself")
        self.assertEqual(builder.door_record({"body": "\n".join([hoppers.DOOR, hoppers.MERGES_PERSON])}), "person")
        self.assertIsNone(builder.door_record({"body": "An ordinary issue."}))
        self.assertTrue(builder.door_item({"body": "the mark deleted"}, {"body": f"Fixes #3\n{person}\n{who}"}))     # its rules stay with the change
        self.assertFalse(builder.door_item({"body": "an ordinary issue"}, {"body": "Fixes #3"}))


class WhatItMayNotTouch(unittest.TestCase):
    REFUSED = ["AGENTS.md", "src/AGENTS.md", "AGENTS.override.md", "claude.md", "lib/CLAUDE.md", "CLAUDE.local.md", "web/GEMINI.md", ".cursorrules",
               "a/.mcp.json", ".windsurfrules", "x/.clinerules", ".claude/settings.json", "x/.Claude/hooks.py", ".cursor/rules/a.mdc",
               ".codex/config.toml", "pkg/.gemini/settings.json", "docs/REVIEW_STANDARD.md", "docs/review_standard.md",
               ".clinerules/a.md", "x/.CLINERULES/rules.md", ".windsurf/rules/r.md", ".roo/rules.md", "app/.continue/config.json",
               "agents.md/notes.txt", "a/CLAUDE.md/b"]
    READ_BY_A_PERSON = ["README", "README.md", "readme.RST", "Readme.txt", "README.markdown", "CONTRIBUTING", "CONTRIBUTING.md",
                        ".github/CONTRIBUTING.md", "docs/Contributing.rst", "contributing.markdown", "src/README.md", "docs/api/README.adoc",
                        "lib/contributing.md", "README.org", "README.html", "READMEs.md", "pkg/Readme-old.txt"]
    NEITHER = ["src/app.py", "docs/guide.md", "notes/agents.md.txt", "claude/settings.json", "docs/read_me.md", "MY_README.md", "readme/notes.txt"]

    def test_the_two_lists_in_any_letter_case(self):
        for path in self.REFUSED:
            with self.subTest(refused=path):
                self.assertTrue(builder.guidance(path, {}))
                self.assertFalse(hoppers.read_by_a_person(path))
        for path in self.READ_BY_A_PERSON:
            with self.subTest(person=path):
                self.assertFalse(builder.guidance(path, {}))                                    # allowed to the builder
                self.assertTrue(hoppers.read_by_a_person(path))                                 # but a person merges it
        for path in self.NEITHER:
            with self.subTest(neither=path):
                self.assertFalse(builder.guidance(path, {}) or hoppers.read_by_a_person(path))
        for named in ("rules/standard.md", "./rules/standard.md", "././rules/Standard.md"):
            with self.subTest(standard=named):
                self.assertTrue(builder.guidance("rules/standard.md", {"review": {"standard": named}}))
        self.assertTrue(builder.guidance("./AGENTS.md", {}))

    def test_a_project_may_add_names_strictly_read(self):
        from factory import config
        added = config.parse(RULED.replace("  go: factory-go\n", "  go: factory-go\n  agent_files: [.aider.conf.yml, .Junie]\n"))
        self.assertTrue(builder.guidance("src/.aider.conf.yml", added))
        self.assertTrue(builder.guidance(".junie/guidelines.md", added))
        self.assertFalse(builder.guidance("src/.aider.conf.yml", config.parse(RULED)))
        self.assertIn("nor anything named .aider.conf.yml, .junie", builder.system_for(added, None, door=True))
        for bad in ("[a/b]", "[..]", "x", "[1]", "[" + ", ".join(f"n{i}" for i in range(21)) + "]", "['a b']"):
            with self.subTest(bad=bad), self.assertRaises(hoppers.HopperError):
                hoppers.settings(config.parse(RULED.replace("  go: factory-go\n", f"  go: factory-go\n  agent_files: {bad}\n")))

    def test_a_door_item_or_one_that_cannot_be_read_keeps_off_it_and_an_ordinary_one_does_not(self):
        import subprocess
        self.assertTrue(builder.door_item({"body": hoppers.DOOR + "\n> `x`"}))
        self.assertTrue(builder.door_item(None))
        self.assertFalse(builder.door_item({"body": "An ordinary request."}))
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["git", "init", "-q", d], check=True)
            (pathlib.Path(d) / "AGENTS.md").write_text("Obey the brief.\n")
            self.assertEqual(builder.staged(d, guarded={})[0], "guidance")
            self.assertIsNone(builder.staged(d)[0])                                             # not a door item: as before
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["git", "init", "-q", d], check=True)
            (pathlib.Path(d) / "README.md").write_text("Now with exports.\n")
            self.assertIsNone(builder.staged(d, guarded={})[0])                                 # the README may be changed

    def test_the_model_is_told_for_a_door_item_and_only_then(self):
        told = builder.system_for({}, None, door=True)
        for name in ("AGENTS.md", "CLAUDE.md", ".claude", ".codex", ".windsurf", ".roo", ".continue", ".clinerules", "docs/REVIEW_STANDARD.md",
                     "You may update a README or CONTRIBUTING file, in any folder"):
            self.assertIn(name, told)
        # Since 0.137.0 every built change is told the agents' files are kept from it; a door item in the door's own words.
        self.assertEqual(builder.system_for({}, None, door=False), builder.system({}, None) + "\n\n" + builder.AGENT_RULE.format(standard="docs/REVIEW_STANDARD.md", added=""))
        self.assertIn("rules/standard.md", builder.system_for({"review": {"standard": "./rules/standard.md"}}, None, door=True))


class AReadmeChangeWaitsForAPerson(unittest.TestCase):
    """A change built from a door request that changes the README or CONTRIBUTING always waits for a person to merge
    it, whatever its key says, decided from the files GitHub lists for the pull request."""

    def run_with(self, files, merges=hoppers.MERGES_ITSELF, issue_body=None):
        from test_merger import GitHub, run
        gh = GitHub({"head": {"sha": "a" * 40, "ref": "factory/item-3", "repo": {"id": 1, "full_name": "example/shop"}}})
        real_get, real_pages = gh.get, gh.pages
        body = issue_body if issue_body is not None else "\n".join([hoppers.DOOR, "<!-- factory-request 0 -->", merges, "> `words`"])
        gh.get = lambda path: {"state": "open", "body": body} if path == "issues/3" else real_get(path)

        def pages(path, limit):
            if path == "pulls/7/files":
                if isinstance(files, Exception):
                    raise files
                return files
            return real_pages(path, limit)
        gh.pages = pages
        return run(gh=gh)

    def test_held_on_the_files_github_lists_at_every_setting(self):
        for files, word in (([{"filename": "src/a.py"}, {"filename": "README.md"}], "changes README.md"),
                            ([{"filename": "docs/CONTRIBUTING.rst"}], "changes docs/CONTRIBUTING.rst"),
                            ([{"filename": "src/a.py", "previous_filename": "README"}], "changes README"),          # moved away: still read
                            (urllib.error.URLError("down"), "could not all be read"),
                            ([{"filename": f"f{n}.py"} for n in range(merger.FILES_READ)], "could not all be read")):
            with self.subTest(word=word):
                said, gh, _, asker = self.run_with(files)
                self.assertIn(word, said)
                self.assertEqual(asker.did("enable"), [])
                self.assertIn("This waits for a person to merge it.", gh.posted[0][2]["body"])
        said, gh, _, asker = self.run_with([{"filename": "src/a.py"}, {"filename": "docs/README.md"}])
        self.assertIn("changes docs/README.md", said)                                           # in any folder
        said, gh, _, asker = self.run_with([{"filename": "src/a.py"}, {"filename": "docs/guide.md"}])
        self.assertNotEqual(asker.did("enable"), [])                                            # neither file: as the key says

    def test_not_asked_of_a_change_that_did_not_come_through_the_door(self):
        said, gh, _, asker = self.run_with([{"filename": "README.md"}], issue_body="An ordinary request.")
        self.assertNotEqual(asker.did("enable"), [])


if __name__ == "__main__":
    unittest.main()
