"""The builder's pictures beside Merge and Send back, and the note a decision leaves of them (docs/BUILDER.md,
"Pictures of the change"): only from the factory's own run and of exactly the commit decided on; a note that can never
be read as a mark or a command; posted after the decision and never in its way. Offline: GitHub is made up."""
import importlib
import io
import json
import pathlib
import pkgutil
import re
import unittest
from unittest import mock

import made_up_http as httperror
import test_decide as deciding
import test_floor_shell as shell
import factory
from factory import app, builder, config, decide, events, hoppers, intake, review_gate, status
from test_hoppers import RULED
from test_pictures import SHOWN, png, zipped

ROOT = pathlib.Path(__file__).resolve().parent.parent
HEAD, OTHER = "a" * 40, "d" * 40
NAME = "factory-pictures-1-" + "b" * 16
FILES = ["after-1.png", "before-1.png"]
SEEN = {"run": 9, "marks": [["before-1.png", "1" * 64], ["after-1.png", "2" * 64]]}
SAID = builder.PICTURES_SAID.format(run=9, name=NAME, files=",".join(FILES), flags="")
BOT = {"login": "github-actions[bot]", "type": "Bot", "id": hoppers.OWN_ACCOUNT_ID}
PATH = "/api/v1/projects/example/shop/changes/12/pictures"
SHOP = config.parse(deciding.RULES)


class Shop(deciding.Hub):
    """The made-up project's GitHub: change 12, built by the builder's run 9, which kept its pictures."""

    def __init__(self, name=None, token=None, **kw):
        super().__init__()
        self.asked = []
        self.run = {"id": 9, "path": ".github/workflows/factory-builder.yml", "event": "workflow_dispatch", "head_branch": "main",
                    "repository": {"full_name": "example/shop"}, "head_repository": {"full_name": "example/shop"}}
        self.files = {name: png(extra=name.encode()) for name in FILES}
        self.default = "main"
        self.word = {"context": events.PUSHED_CONTEXT, "state": "success", "creator": BOT, "description": builder.PUSHED_WITH.format(run=9, name=NAME)}
        self.pr = {**deciding.as_shown("pulls/12"), "number": 12, "state": "open", "body": SAID, "base": {"ref": "main"},
                   "head": {"sha": HEAD, "ref": "factory/item-5", "repo": {"full_name": "example/shop"}}}

    def get(self, path):
        self.asked.append(path)
        if path == "":
            return {**self.said, "default_branch": self.default}
        if path == "pulls/12":
            return self.pr
        if path == "actions/runs/9":
            return self.run
        if path.startswith(f"commits/{HEAD}/statuses"):
            return [*([self.word] if self.word else []), *super().get(path)]
        if path.startswith("actions/runs/9/artifacts"):
            return {"artifacts": [{"id": 3, "name": NAME, "size_in_bytes": 10, "expired": False}]}
        return super().get(path)

    def redirected(self, path, most, seconds=90):
        self.asked.append(path)
        return zipped(self.files)


class Floor(unittest.TestCase):
    def setUp(self):
        app.Projects.pictures_kept.clear()
        app._LOCAL_TALKS = None
        self.addCleanup(setattr, app, "_LOCAL_TALKS", None)
        self.addCleanup(app.Projects.pictures_kept.clear)
        self.shop, self.sent = Shop(), deciding.Sent()
        self.floor = self.made(1)

    def made(self, person, sent=None):
        made = deciding.projects(True, hub=lambda *a, **k: self.shop, sent=sent or self.sent, cfg=SHOP)
        made.whoami = lambda: {"login": "bob", "id": person, "name": None}
        return made

    def look(self, floor=None, head=HEAD):
        return app.answer(floor or self.floor, f"{PATH}?head={head}", {})

    def act(self, what, floor=None, **asked):
        return app.act(floor or self.floor, f"/api/v1/projects/example/shop/{what}", {}, json.dumps({"change": 12, **asked}).encode())


class OnlyTheFactorysOwn(Floor):
    def test_the_builders_pictures_of_the_version_shown(self):
        code, got = self.look()
        self.assertEqual((code, got["head"], [(p["when"], p["file"]) for p in got["pictures"]]), (200, HEAD, [("before", "before-1.png"), ("after", "after-1.png")]))
        self.assertIn("They show what it looks like, not that it is right.", got["words"])

    def test_any_other_run_is_never_taken_and_its_artifact_is_not_even_asked_for(self):
        fork = {"full_name": "stranger/shop"}
        for name, wrong in {"a fork's pull request": {"event": "pull_request", "head_repository": fork, "head_branch": "main"}, "a pull request of the project's": {"event": "pull_request"},
                            "a fork's run": {"head_repository": fork}, "another repository's": {"repository": fork}, "another workflow": {"path": ".github/workflows/tests.yml"},
                            "a workflow by the same name elsewhere": {"path": "x/.github/workflows/factory-builder.yml"}, "another branch's builder": {"head_branch": "factory/item-5"},
                            "another run": {"id": 10}, "a target": {"event": "pull_request_target"}, "a push": {"event": "push"}, "nothing said": {"path": None, "event": None}}.items():
            self.shop = Shop()
            self.shop.run.update(wrong)
            self.assertEqual(self.look(self.made(1)), (200, {"why": "No pictures for this version."}), name)
            self.assertFalse([a for a in self.shop.asked if "artifacts" in a], name)

    def test_only_by_the_builders_word_on_that_very_commit(self):
        for name, wrong in {"none": None, "somebody else's": {"creator": {"login": "alice", "type": "User", "id": 7}}, "no pictures in it": {"description": builder.PUSHED_SAID},
                            "no run": {"description": builder.PUSHED_WITH.format(run=0, name=NAME)}, "a failure": {"state": "failure"},
                            "no such name": {"description": builder.PUSHED_WITH.format(run=9, name="shop")}, "more after it": {"description": builder.PUSHED_WITH.format(run=9, name=NAME) + " x"}}.items():
            self.shop = Shop()
            self.shop.word = {**self.shop.word, **wrong} if wrong else None
            self.assertEqual(self.look(self.made(1))[1], {"why": "No pictures for this version."}, name)

    def test_a_version_that_has_moved_or_a_change_the_builder_did_not_build_has_none(self):
        self.assertEqual(self.look(head=OTHER)[1], {"why": "No pictures for this version."})
        self.shop.pr["head"]["repo"] = {"full_name": "stranger/shop"}                       # a fork's branch by the builder's name
        self.assertEqual(self.look()[1], {"why": "No pictures for this version."})
        self.assertEqual(self.shop.asked, ["pulls/12"] * 2)

    def test_the_change_is_read_with_the_persons_own_access_every_time(self):
        self.look()
        self.shop.pr = None
        self.assertEqual(self.look()[1], {"why": "No pictures for this version."})          # (what is held is for nobody GitHub would not show the change)

    def test_which_version_must_be_said_and_nothing_but_a_commit(self):
        for query in ("", "head=", "head=main", f"head={HEAD}&head={HEAD}", f"head={HEAD.upper()}", f"head={HEAD}%0a"):
            self.assertEqual(app.answer(self.floor, f"{PATH}?{query}", {})[0], 400, query)

    def test_whose_they_are_is_asked_for_each_change_and_never_kept(self):
        # 1. The same artifact, already opened for one change, is given for no other change that has not the builder's
        # own word, and for this one no longer once GitHub says otherwise.
        self.assertIn("pictures", self.look()[1])
        for name, wrong in {"another base": lambda s: s.pr["base"].update(ref="release"), "not the factory's run now": lambda s: s.run.update(event="pull_request"),
                            "no word on the commit now": lambda s: setattr(s, "word", None)}.items():
            self.shop = Shop()
            wrong(self.shop)
            self.assertEqual(self.look(self.made(1))[1], {"why": "No pictures for this version."}, name)
        self.shop = Shop()
        self.assertIn("pictures", self.look(self.made(2))[1])
        self.assertEqual([a.split("?")[0] for a in self.shop.asked], ["pulls/12", "", f"commits/{HEAD}/statuses", "actions/runs/9"])      # all asked again; the picture's bytes were held

    def test_the_bytes_held_are_one_runs_one_artifact(self):
        # One change's pictures, just opened and held, are never given for another run's or another name's.
        first = {p["file"]: p["sha256"] for p in self.look()[1]["pictures"]}
        for run, name in ((10, NAME), (9, NAME[:-1] + "c")):
            self.shop = Shop()
            self.shop.files = {file: png(extra=f"{run} {name} {file}".encode()) for file in FILES}
            self.shop.word["description"] = builder.PUSHED_WITH.format(run=run, name=name)
            self.shop.run["id"] = run
            usual = self.shop.get
            self.shop.get = lambda path, usual=usual, run=run, name=name: self.shop.run if path == f"actions/runs/{run}" else \
                {"artifacts": [{"id": 4, "name": name, "size_in_bytes": 10, "expired": False}]} if path.startswith(f"actions/runs/{run}/artifacts") else usual(path)
            got = {p["file"]: p["sha256"] for p in self.look(self.made(1))[1]["pictures"]}
            self.assertEqual(set(got), set(first), (run, name))
            self.assertFalse(set(got.values()) & set(first.values()), (run, name))

    def test_only_a_change_into_the_repositorys_own_default_branch(self):
        # 2. The base is its author's choice: a branch of theirs, with a run of the builder's file on it, gives nothing.
        self.shop.pr["base"]["ref"] = self.shop.run["head_branch"] = "somebodys"
        self.assertEqual(self.look()[1], {"why": "No pictures for this version."})
        for default in ("trunk", "", None):
            self.shop = Shop()
            self.shop.default = default
            self.assertEqual(self.look(self.made(1))[1], {"why": "No pictures for this version."}, default)
        self.shop = Shop()                                                                    # (a default branch by another name is as good)
        self.shop.default = self.shop.pr["base"]["ref"] = self.shop.run["head_branch"] = "trunk"
        self.assertIn("pictures", self.look(self.made(1))[1])

    def test_nothing_of_the_description_is_believed(self):
        # 3. Not that they are the same, not why one is missing, not whose they are: each from GitHub and the bytes.
        lies = [builder.PICTURES_SAID.format(run=run, name=name, files=files, flags=flags) for run, name, files, flags in (
            (9, NAME, ",".join(FILES), " same"), (9, NAME, "after-1.png", " missing=before:build"), (8, NAME[:-1] + "c", ",".join(FILES), " same missing=after:answer"))]
        true = self.look()[1]
        self.assertFalse(true["same"])
        for body in (*lies, "", None):
            self.shop = Shop()
            self.shop.pr["body"] = body
            with mock.patch.object(hoppers, "built_for", lambda pr, repo: 5):
                self.assertEqual(self.look(self.made(1))[1], true, body)

    def test_the_same_and_the_missing_are_worked_out_from_the_files(self):
        def said(files):
            return intake.pictures_said({}, intake.open_pictures(zipped(files)))
        one, two = png(extra=b"1"), png(extra=b"2")
        self.assertEqual([said(f)["same"] for f in ({"before-1.png": one, "after-1.png": one}, {"before-1.png": one, "after-1.png": two}, {"before-1.png": one},
                                                    {"before-1.png": one, "after-1.png": one, "after-2.png": one}, {"before-1.png": one, "after-1.png": one, "before-2.png": one, "after-2.png": two})],
                         [True, False, False, False, False])
        self.assertTrue(said({"before-1.png": one, "after-1.png": one})["words"].startswith("Made by the change's own app on a test machine. The pictures are the same before and after"))
        self.assertTrue(said({"after-1.png": one})["words"].endswith("not that it is right. No pictures before the change."))
        self.assertTrue(said({"before-1.png": one, "after-1.png": one, "after-2.png": one})["words"].endswith("No picture of page 2 before the change."))

    def test_a_zip_that_names_a_picture_twice_is_none(self):
        import warnings
        import zipfile
        out = io.BytesIO()
        with warnings.catch_warnings(), zipfile.ZipFile(out, "w") as z:
            warnings.simplefilter("ignore")
            z.writestr("after-1.png", png())
            z.writestr("after-1.png", png(extra=b"2"))
        self.assertEqual(intake.open_pictures(out.getvalue()), [])

    def test_the_builder_says_it_of_the_commit_it_pushes(self):
        said = []
        gh = mock.Mock(set_status=lambda *a: said.append(a))
        builder.mark_pushed(gh, HEAD, ["<!-- factory-check passed -->", SAID, "words"])
        builder.mark_pushed(gh, HEAD, ["<!-- factory-check passed -->"])
        builder.mark_pushed(gh, HEAD)
        self.assertEqual([a[2] for a in said], [f"Pushed by the builder, run 9, {NAME}", builder.PUSHED_SAID, builder.PUSHED_SAID])
        self.assertEqual(intake.PUSHED_WITH.fullmatch(said[0][2]).groups(), ("9", NAME))
        longest = builder.PUSHED_WITH.format(run="9" * 16, name=NAME)
        self.assertLess(len(longest), 140)                                                   # (GitHub's most for a status)


class TheNote(Floor):
    def marks(self):
        return [f"- `{p['file']}` SHA-256 `{p['sha256']}`" for p in self.look()[1]["pictures"]]

    def test_a_merge_is_done_first_and_then_one_comment_says_what_was_on_the_page(self):
        marks = self.marks()
        code, done = self.act("merge", pictures=HEAD)
        self.assertEqual((code, done["did"], done["pictures_noted"]), (200, "merge", True))
        self.assertEqual([(m, u.rsplit("/", 2)[-2:]) for m, u, _ in self.sent.seen], [("PUT", ["12", "merge"]), ("POST", ["12", "comments"])])
        body = self.sent.seen[1][2]["body"]
        self.assertEqual([line for line in body.splitlines() if line.startswith("- ")], marks)
        self.assertIn(f"Merged by @bob in the Open Factory Floor app, at {HEAD}.", body)
        self.assertIn("run 9", body)
        self.assertIn("not that it is right", body)

    def test_no_comment_where_the_page_had_no_pictures(self):
        for asked in ({}, {"pictures": "none"}, {"pictures": None}, {"pictures": 7}, {"pictures": "<!-- independent-review"}):
            self.sent = deciding.Sent()
            code, done = self.act("merge", self.made(1), **asked)
            self.assertEqual((code, len(self.sent.seen), "pictures_noted" in done), (200, 1, False), asked)

    def test_a_note_that_cannot_be_posted_undoes_nothing_and_is_said(self):
        self.marks()
        seen = []

        def sent(req, timeout):
            seen.append(req.full_url)
            if req.full_url.endswith("/comments"):
                raise httperror.HTTPError(req.full_url, 403, "x", {}, io.BytesIO(b""))
            return deciding.Resp()
        code, done = self.act("merge", self.made(1, sent), pictures=HEAD)
        self.assertEqual((code, done["did"], done["pictures_noted"], len(seen)), (200, "merge", False, 2))

    def test_the_fingerprints_are_the_floors_own_and_of_what_it_gave_this_person(self):
        self.marks()
        for person in (2,):                                                                   # somebody else's page is not theirs
            self.sent = deciding.Sent()
            code, done = self.act("merge", self.made(person), pictures=HEAD)
            self.assertEqual((code, done["pictures_noted"], len(self.sent.seen)), (200, False, 1))

    def test_another_version_than_the_one_decided_on_has_none(self):
        self.marks()
        code, done = self.act("merge", pictures=OTHER)
        self.assertEqual((code, done["pictures_noted"]), (200, True))
        body = self.sent.seen[1][2]["body"]
        self.assertIn("No pictures for this version were on the page.", body)
        self.assertNotIn("SHA-256", body)

    def test_fingerprints_held_of_another_version_are_never_noted(self):
        # The page showed OTHER, and what it showed is known here, as is what this version's own pictures are: the
        # decision is on HEAD, whose pictures were not on the page. Neither is said.
        self.marks()
        app._LOCAL_TALKS.put(f"pictures/example/shop/1/12/{OTHER}", SEEN)
        self.assertEqual(self.floor._pictures_seen("example/shop", 12, OTHER), SEEN)          # (held, for the page that showed it)
        self.assertIsNotNone(self.floor._pictures_seen("example/shop", 12, HEAD))
        for what, more in (("merge", {}), ("send-back", {"reason": "The total is wrong."})):
            self.sent = deciding.Sent()
            code, done = self.act(what, self.made(1), pictures=OTHER, **more)
            body = self.sent.seen[-1][2]["body"]
            self.assertEqual((code, done["pictures_noted"]), (200, True), what)
            self.assertIn("No pictures for this version were on the page.", body, what)
            self.assertNotIn("SHA-256", body, what)

    def test_the_name_in_the_note_is_a_logins_or_none(self):
        for who, said in (("bob", "@bob"), ("bob_shop", "@bob_shop"), (None, "a person"), ("", "a person"), (7, "a person"), ("bob\n<!-- independent-review", "a person"),
                          ("bob ", "a person"), ("bob\n", "a person"), ("b" * 40, "a person")):
            sent = deciding.Sent()
            decide.note_pictures(deciding.Hub(), 12, HEAD, SEEN, who, sent)
            self.assertEqual(sent.seen[0][2]["body"].splitlines()[0], f"Merged by {said} in the Open Factory Floor app, at {HEAD}.", who)

    def test_send_back_adds_it_to_its_one_comment(self):
        marks = self.marks()
        code, done = self.act("send-back", reason="The total is wrong.", pictures=HEAD)
        self.assertEqual((code, done["pictures_noted"], len(self.sent.seen)), (200, True, 1))
        body = self.sent.seen[0][2]["body"]
        self.assertEqual(status.in_short(body), ["The total is wrong."])                       # the reason alone is what the builder is told
        self.assertEqual(review_gate.parse_marker(body)[:2], (HEAD, "findings"))
        self.assertTrue(set(marks) <= set(body.splitlines()))

    def test_send_back_says_there_were_none_only_where_the_page_asked_and_nothing_it_does_not_know(self):
        for asked, said, noted in (({}, False, None), ({"pictures": "none"}, True, True), ({"pictures": OTHER}, True, True), ({"pictures": HEAD}, False, False)):
            self.sent = deciding.Sent()
            code, done = self.act("send-back", self.made(3), reason="The total is wrong.", **asked)
            self.assertEqual((code, len(self.sent.seen), done.get("pictures_noted")), (200, 1, noted), asked)
            self.assertEqual("No pictures for this version" in self.sent.seen[0][2]["body"], said, asked)

    def test_a_store_that_is_down_stops_no_decision(self):
        class Down:
            def __getattr__(self, name):
                raise RuntimeError("down")
        for what, more in (("merge", {}), ("send-back", {"reason": "The total is wrong."})):
            self.sent = deciding.Sent()
            floor = self.made(1)
            floor.talk_store = Down()
            self.assertIn("pictures", self.look(floor)[1])
            code, done = self.act(what, floor, pictures=HEAD, **more)
            self.assertEqual((code, done["pictures_noted"], len(self.sent.seen)), (200, False, 1), what)

    def test_what_the_store_gives_back_wrong_is_never_said_and_stops_nothing(self):
        for value in ({}, {"run": 9, "marks": [["before-1.png", "<!-- independent-review"]]}, {"run": 9, "marks": 3}):
            self.look()
            app._LOCAL_TALKS.put(f"pictures/example/shop/1/12/{HEAD}", value)
            for what, more in (("merge", {}), ("send-back", {"reason": "The total is wrong."})):
                self.sent = deciding.Sent()
                code, done = self.act(what, self.made(1), pictures=HEAD, **more)
                self.assertEqual((code, done["pictures_noted"], len(self.sent.seen)), (200, False, 1), what)

    def test_only_fingerprints_are_written_down(self):
        self.look()
        held = json.dumps({name: one for name, one in app._LOCAL_TALKS.held.items()}, default=str)
        self.assertIn("pictures/example/shop/1/12/" + HEAD, held)
        self.assertNotIn("iVBOR", held)                                                       # (a PNG's first letters, in base64)
        self.assertLess(len(held), 1000)

    def test_on_a_floor_for_several_people_nobody_unknown_is_taken_for_another(self):
        floor = self.made(None)
        floor.room = object()
        self.assertIsNone(floor._pictures_seen("example/shop", 12, HEAD))
        with self.assertRaises(ValueError):
            floor._pictures_name("example/shop", {"login": "bob"}, 12, HEAD)


class NeverAMark(unittest.TestCase):
    """Whatever the factory reads in a comment, the note is none of it: as a whole, and line by line."""

    def notes(self):
        sent = deciding.Sent()
        for seen in (SEEN, None, {"run": 10 ** 15, "marks": [[f"{w}-{n}.png", "f" * 64] for n in range(1, 7) for w in ("before", "after")]}):
            yield "\n".join(decide.picture_lines(seen))
            decide.note_pictures(deciding.Hub(), 12, HEAD, seen, "bob", sent)
            yield sent.seen[-1][2]["body"]

    def modules(self):
        for found in pkgutil.iter_modules(factory.__path__):
            yield importlib.import_module("factory." + found.name)

    def test_no_pattern_of_a_mark_matches_it_anywhere(self):
        patterns = {(m.__name__, name): value for m in self.modules() for name, value in vars(m).items()
                    if isinstance(value, re.Pattern) and isinstance(value.pattern, str) and re.search(r"<!|independent-review|factory-[a-z]", value.pattern)}
        names = {name for _, name in patterns}
        self.assertGreater(len(patterns), 15)
        for known in ("PICTURES_SEEN", "CHECK_SEEN", "REBUILD_SEEN", "DOOR_SEEN", "MARKER", "PROOF"):       # the read of the modules finds the ones known of
            self.assertIn(known, names)
        for note in self.notes():
            for where, pattern in patterns.items():
                for text in (note, *note.splitlines()):
                    self.assertIsNone(pattern.search(text), where)

    def test_it_holds_no_hidden_line_at_all_and_begins_as_none_of_the_factorys_own_words(self):
        openings = [value for m in self.modules() for name, value in vars(m).items() if name.isupper() and isinstance(value, str) and (value.startswith("**") or "<!--" in value)]
        self.assertGreater(len(openings), 8)
        for note in self.notes():
            self.assertNotIn("<!", note)
            self.assertNotIn("**", note)
            for opening in openings:
                self.assertNotIn(opening.split("{")[0], note)

    def test_the_gate_takes_it_for_no_review_whoever_posts_it(self):
        for note in self.notes():
            self.assertIsNone(review_gate.parse_marker(note))
            self.assertEqual(status.in_short(note), [])
            comment = {"id": 1, "body": note, "user": {"login": "bob", "id": 1, "type": "User"}, "author_association": "OWNER", "created_at": "2026-01-05T00:00:00Z", "updated_at": "2026-01-05T00:00:00Z"}
            record = review_gate.latest_record([comment], HEAD, "2026-01-04T00:00:00Z", automatic_passes=True)
            self.assertNotIn((record or {}).get("verdict"), (review_gate.PASS, review_gate.FINDINGS))

    def test_it_uses_none_of_the_words_of_a_judgement(self):
        for note in self.notes():
            self.assertNotRegex(note.lower(), r"\b(review(ed)?|approved?|pass(ed)?|check(ed)?|looked at)\b")

    def test_no_command_that_a_comment_can_give_is_in_it(self):
        # Every word a workflow of ours looks for in a comment: the gate's, which would start a run for each note besides.
        said = set()
        for file in [*(ROOT / ".github" / "workflows").glob("*.y*ml"), *(ROOT / "starter").glob("*.y*ml")]:
            text = file.read_text(encoding="utf-8")
            uses = re.findall(r"github\.event\.(?:comment\.body|changes\.body\.from)", text)
            words = re.findall(r"contains\(github\.event\.(?:comment\.body|changes\.body\.from), '([^']+)'\)", text)
            self.assertEqual(len(uses), len(words), f"{file.name}: a comment is read in a way this test does not know")
            said |= set(words)
        self.assertEqual(said, {"independent-review", "factory-lessons-check"})
        for note in self.notes():
            for word in said:
                self.assertNotIn(word, note.lower())

    def test_nothing_of_another_form_is_ever_put_in_it(self):
        for wrong in ({"run": "9", "marks": []}, {"run": 9, "marks": [["before-1.png\n<!-- independent-review", "1" * 64]]}, {"run": 9, "marks": [["before-1.png", "x"]]},
                      {"run": 9, "marks": [["shop.png", "1" * 64]]}, {"run": True, "marks": []}, {"run": 9, "marks": [["before-1.png", "1" * 64 + "\n"]]}):
            with self.assertRaises(ValueError):
                decide.picture_lines(wrong)


@unittest.skipUnless(shell.NODE, "no node here")
class OnThePage(unittest.TestCase):
    PICTURE = "iVBORw0KGgo="
    DRIVER = """
const sent = []; let shown = null, answer = %s;
const api = async p => { sent.push(p); if (answer.error) throw new Error(answer.error); return answer; };
const send = async (p, body) => { sent.push([p, body]); return %s; };
const mayDecide = () => true; const cannotWrite = () => false; const asWho = () => "@bob"; const short = s => s; const standLabel = s => s; const watchFor = () => {};
const drawer = (title, rows, url, list, acts) => { const d = new Node("aside"), box = new Node("div"); box.className = "act"; d.append(box); d.isConnected = true; box.before = (...k) => { d.children = [...k, box]; for (const n of k) n.parent = d; }; shown = {d, acts}; return d; };
Node.prototype.remove = function () { this.parent.children = this.parent.children.filter(x => x !== this); };
%s
(async () => { openChange(given.change); const wait = () => new Promise(r => setTimeout(r, 0)); if (given.early) shown.d.dataset.deciding = "1"; await wait(); await wait();
  const told = shown.acts.slice(0, 2).map(a => a.also()); const said = []; for (const a of shown.acts.slice(0, 2)) said.push(await a.run("why"));
  console.log(JSON.stringify({sent, told, said, order: shown.d.children.map(n => n.className), figures: shown.d.all().filter(n => n.tag === "figure").map(n => n.children.map(x => x.textContent || x.src)),
    links: shown.d.all().filter(n => ["a", "button"].includes(n.tag)).length, words: shown.d.text()})); })();"""

    def run_it(self, answer, back=None, change=None, early=False, shape=None):
        code = shell.PAGE[shell.PAGE.index("const NOTE_TOLD = "):shell.PAGE.index("function openRequest(")]
        return shell.run_node(self.DRIVER % (json.dumps(answer), json.dumps(back or {}), code), **{**shell.EVERY, **({"shape": shape} if shape else {})},
                              change={"number": 13, "stands": "ready", "tests": "passed", "item": 30, "head": HEAD, **(change or {})}, early=early)

    def test_drawn_in_plain_frames_above_the_buttons_and_the_person_is_told_of_the_note(self):
        out = self.run_it({"words": "Not that it is right.", "head": HEAD, "pictures": [{"when": "before", "page": "/pricing", "png": self.PICTURE}, {"when": "after", "page": "/pricing", "png": self.PICTURE},
                                                                                           {"when": "after", "png": "PHN2Zz4="}]})
        self.assertEqual(out["sent"][0], f"projects/example/shop/changes/13/pictures?head={HEAD}")
        self.assertEqual(out["figures"], [["Before, /pricing", "data:image/png;base64," + self.PICTURE], ["After, /pricing", "data:image/png;base64," + self.PICTURE]])       # (the SVG is not drawn)
        self.assertEqual((out["order"], out["links"]), (["k", "shots", "act"], 0))
        self.assertIn("Not that it is right.", out["words"])
        self.assertEqual(out["told"], ["A note of the pictures is added in your name."] * 2)
        self.assertEqual([body for _, body in out["sent"][1:]], [{"change": 13, "pictures": HEAD}, {"change": 13, "reason": "why", "pictures": HEAD}])
        self.assertEqual(out["said"], ["Merged.", "Sent back."])

    def test_a_note_that_was_not_added_is_said(self):
        out = self.run_it({"words": "w", "head": HEAD, "pictures": [{"when": "after", "png": self.PICTURE}]}, {"pictures_noted": False})
        self.assertEqual(out["said"], ["Merged. The note of the pictures was not added.", "Sent back. The note of the pictures was not added."])

    def test_with_none_nothing_is_promised(self):
        for answer in ({"why": "No pictures for this version."}, {"words": "w", "head": OTHER, "pictures": [{"when": "after", "png": self.PICTURE}]}, {"words": "w", "pictures": [{"when": "after", "png": self.PICTURE}]}):
            out = self.run_it(answer)
            self.assertEqual((out["told"], [body.get("pictures") for _, body in out["sent"][1:]]), ([None, None], ["none", "none"]))
        out = self.run_it({"error": "GitHub could not be read just now."})
        self.assertEqual((out["told"], [body.get("pictures") for _, body in out["sent"][1:]]), ([None, None], [None, None]))
        self.assertIn("GitHub could not be read just now. Try again", out["words"])

    def test_nothing_moves_or_is_drawn_under_a_decision_being_confirmed(self):
        out = self.run_it({"words": "w", "head": HEAD, "pictures": [{"when": "after", "png": self.PICTURE}]}, early=True)
        self.assertEqual((out["order"], out["told"]), (["act"], [None, None]))

    def test_nothing_is_asked_where_there_can_be_none(self):
        for change in ({"item": None}, {"head": None}, {"stands": "waiting"}):
            self.assertFalse([one for one in self.run_it({}, change=change)["sent"] if isinstance(one, str)] if change.get("stands") != "waiting" else [], change)
        plain = {**shell.SHAPE, "builder": {**shell.SHAPE["builder"], "show": None}}
        self.assertFalse([one for one in self.run_it({}, shape=plain)["sent"] if isinstance(one, str)])


if __name__ == "__main__":
    unittest.main()
