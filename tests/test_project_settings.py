"""Changing a project's settings from the page: one open change that touches the settings file alone, as the person, and
nothing overwritten unseen. GitHub is made up: it keeps files at commits, branches and pull requests."""
import base64
import io
import json
import re
import unittest

import made_up_http as httperror
import test_floor_shell as shell
from factory import app, config, decide, project_settings, review_gate, risk

FILE = """# Ours. Do not reorder.
spec: factory/0.1
factory: example
building: example/shop
branch: main   # the releasing branch
merge_by_itself: ordinary     # who merges

intake:
  - station: qa
    uses: independent-review
    skip_when_only: ["**/*.md"]

hoppers:
  - id: requests
    label: request
    pick_up: agent
bin: {label: factory-bin}
builder:
  # how many at a time
  at_once: 2   # keep it low
  go: go
  check:
    run: "npm test"   # fast
    minutes: 5
"""


class GitHub:
    """The made-up GitHub, and the person's way of writing to it (`opener`)."""
    repo, token = "example/shop", "made-up"

    def __init__(self, text=FILE, rights=None, archived=False, files=None):
        self.rights, self.archived = rights or {"push": True, "pull": True}, archived
        self.trees, self.commits, self.branches, self.pulls, self.writes, self.fail = {}, {}, {}, [], [], {}
        self.branches["main"] = self.commit({config.FILE: text, "README.md": "hello", **(files or {})}, [])

    def commit(self, files, parents):
        sha = f"{len(self.commits) + 1:040x}"
        self.commits[sha], self.trees["f" + sha[1:]] = (files, parents), files
        return sha

    def push(self, branch, **files):
        self.branches[branch] = self.commit({**self.commits[self.branches[branch]][0], **{k.replace("__", "."): v for k, v in files.items()}}, [self.branches[branch]])

    def merge(self, number):
        pr = next(p for p in self.pulls if p["number"] == number)
        self.branches["main"] = self.commit({**self.commits[self.branches["main"]][0], config.FILE: self.text(pr["branch"])}, [self.branches["main"], self.branches[pr["branch"]]])
        pr["state"] = "closed"

    def text(self, branch="main"):
        return self.commits[self.branches[branch]][0][config.FILE]

    def history(self, sha):
        return [sha] + [x for parent in self.commits[sha][1] for x in self.history(parent)]

    def get(self, path):
        if path == "":
            return {"default_branch": "main", "permissions": self.rights, "archived": self.archived}
        if path.startswith("git/ref/heads/"):
            return {"object": {"sha": self.branches[path[14:]]}}
        if path.startswith("git/commits/"):
            return {"tree": {"sha": "f" + path[13:]}}
        if path.startswith("contents/.github"):
            return [{"name": "factory-merger.yml"}]
        if path.startswith("contents/"):
            return {"type": "file", "encoding": "base64", "content": base64.b64encode(self.commits[path.split("ref=")[1]][0][config.FILE].encode()).decode()}
        if path.startswith("compare/"):
            main, head = path[8:].split("...")
            mine = self.history(self.branches[main])
            base = next(x for x in sorted(self.history(head), reverse=True) if x in mine)
            a, b = self.commits[base][0], self.commits[head][0]
            return {"merge_base_commit": {"sha": base}, "files": [{"filename": f} for f in sorted({*a, *b}) if a.get(f) != b.get(f)]}
        raise AssertionError(path)

    def pages(self, path, limit):
        assert path.startswith("pulls?state=open&base=main"), path
        return [{"number": p["number"], "head": {"ref": p["branch"], "sha": self.branches[p["branch"]], "repo": {"full_name": p.get("repo", self.repo)}}} for p in self.pulls if p["state"] == "open"]

    def _request(self, method, path, accept=None):
        assert (method, path) == ("GET", "contents/" + config.FILE), path
        return self.text().encode()

    def opener(self, req, timeout):
        method, path, body = req.get_method(), req.full_url.split("/repos/example/shop/")[1], json.loads(req.data)
        assert req.get_header("Authorization") == "Bearer made-up"
        self.writes.append((method, path, body))
        if path.split("/")[-1] in self.fail:
            raise httperror.HTTPError(req.full_url, self.fail[path.split("/")[-1]], "x", {}, io.BytesIO(b""))
        said = {}
        if path == "git/trees":
            (one,) = body["tree"]
            said["sha"] = f"e{len(self.trees):039x}"
            self.trees[said["sha"]] = {**self.trees[body["base_tree"]], one["path"]: one["content"]}
        elif path == "git/commits":
            said["sha"] = self.commit(self.trees[body["tree"]], body["parents"])
        elif path == "git/refs":
            self.branches[body["ref"][11:]] = body["sha"]
        elif path.startswith("git/refs/heads/"):
            assert body["force"] is False and self.branches[path[15:]] in self.history(body["sha"]), "a push that loses work"
            self.branches[path[15:]] = body["sha"]
        elif path == "pulls":
            self.pulls.append({"number": 40 + len(self.pulls), "branch": body["head"], "state": "open"})
            said["number"] = self.pulls[-1]["number"]
        elif re.fullmatch(r"pulls/\d+", path):
            next(p for p in self.pulls if p["number"] == int(path[6:]))["state"] = body["state"]
        else:
            raise AssertionError(path)
        resp = io.BytesIO(json.dumps(said).encode())
        return resp


def save(gh, want, was=None):
    now = project_settings.values(config.parse(gh.text()))
    return project_settings.save(gh, want, was if was is not None else {k: now.get(k) for k in want}, gh.opener)


class OneValue(unittest.TestCase):
    def test_only_the_value_changes_and_every_comment_and_line_stays(self):
        for what, value, old, new in (("merge_by_itself", "nothing", "merge_by_itself: ordinary     # who merges", "merge_by_itself: nothing     # who merges"),
                                      ("at_once", 5, "at_once: 2   # keep it low", "at_once: 5   # keep it low"),
                                      ("check", "make check", 'run: "npm test"   # fast', "run: make check   # fast"),
                                      ("check", 'a: "b" # c', 'run: "npm test"   # fast', 'run: "a: \\"b\\" # c"   # fast')):
            for text in (FILE, FILE.replace("\n", "\r\n")):
                with self.subTest(what, value=value, crlf="\r" in text):
                    made = project_settings.put(text, what, value)
                    self.assertEqual(made, text.replace(old, new))
                    self.assertEqual(project_settings.values(config.parse(made))[what], value)

    def test_a_value_not_written_yet_is_put_under_what_it_belongs_to(self):
        bare = FILE.replace("merge_by_itself: ordinary     # who merges\n", "").replace("  at_once: 2   # keep it low\n", "")
        self.assertEqual(project_settings.put(bare, "merge_by_itself", "everything"), bare.replace("# the releasing branch\n", "# the releasing branch\nmerge_by_itself: everything\n"))
        self.assertEqual(project_settings.put(bare, "at_once", 3), bare.replace("builder:\n", "builder:\n  at_once: 3\n"))
        flow = bare[:bare.index("builder:")] + "builder: {at_once: 2, go: go}"
        self.assertTrue(project_settings.put(flow, "at_once", 3).endswith("builder: {at_once: 3, go: go}"))

    def test_what_cannot_be_changed_for_sure_is_refused(self):
        shared = FILE.replace("at_once: 2 ", "at_once: &n 2 ").replace("minutes: 5", "minutes: *n")      # one number, two settings
        block = FILE.replace('run: "npm test"   # fast', "run: |\n      npm test\n      npm run lint")
        for text, what, value in ((shared, "at_once", 3), (block, "check", "make"), (FILE.replace("    run: \"npm test\"   # fast\n    minutes: 5\n", "    {run: x}\n").replace("check:\n    {run: x}", "check: {run: [x]}"), "check", "y")):
            with self.subTest(what), self.assertRaises((decide.Refused, config.ConfigError)):
                project_settings.put(text, what, value)


class Saving(unittest.TestCase):
    def test_a_save_opens_one_change_that_touches_the_settings_file_alone(self):
        gh = GitHub()
        done = save(gh, {"at_once": 4})
        self.assertEqual(done, {"did": "settings", "values": {"at_once": 4}, "by_itself": False, "change": 40})
        self.assertEqual([(m, p.split("-")[0]) for m, p, _ in gh.writes], [("POST", "git/trees"), ("POST", "git/commits"), ("POST", "git/refs"), ("POST", "pulls")])
        (pr,) = gh.pulls
        self.assertTrue(pr["branch"].startswith("open-factory-floor/settings-"))
        self.assertEqual([f["filename"] for f in gh.get("compare/main..." + gh.branches[pr["branch"]])["files"]], [config.FILE])
        self.assertEqual(gh.text(), FILE)                                     # main is not touched
        self.assertNotIn("independent-review", json.dumps(gh.writes[1:]))     # nothing a review gate could read
        self.assertEqual(risk.classify([{"filename": config.FILE}], config.parse(FILE))["review"], risk.HIGH)

    def test_the_next_save_adds_to_the_open_one_and_a_second_press_writes_nothing(self):
        gh = GitHub()
        save(gh, {"at_once": 4})
        done = save(gh, {"merge_by_itself": "everything"})
        self.assertEqual((done["change"], done["values"], len(gh.pulls)), (40, {"merge_by_itself": "everything", "at_once": 4}, 1))
        wrote = len(gh.writes)
        self.assertEqual(save(gh, {"merge_by_itself": "everything"}), done)
        self.assertEqual(len(gh.writes), wrote)
        self.assertEqual(project_settings.read(gh), {"values": {"merge_by_itself": "ordinary", "at_once": 2, "check": "npm test"}, "skips": ["**/*.md"], "merger": True,
                                                     "change": {"number": 40, "values": {"merge_by_itself": "everything", "at_once": 4}}})

    def test_it_is_made_on_main_as_it_is_now_and_puts_back_nothing_main_has_changed(self):
        gh = GitHub()
        save(gh, {"at_once": 4})
        gh.push("main", factory__yml=FILE.replace("npm test", "npm run all").replace("# Ours.", "# Still ours."), other="new")
        save(gh, {"merge_by_itself": "nothing"})
        (pr,) = gh.pulls
        self.assertEqual(gh.text(pr["branch"]), FILE.replace("npm test", "npm run all").replace("# Ours.", "# Still ours.").replace("ordinary", "nothing").replace("at_once: 2", "at_once: 4"))
        self.assertEqual([f["filename"] for f in gh.get("compare/main..." + gh.branches[pr["branch"]])["files"]], [config.FILE])

    def test_taking_everything_back_closes_it_and_after_a_merge_a_new_one_is_opened(self):
        gh = GitHub()
        save(gh, {"at_once": 4})
        done = save(gh, {"at_once": 2})
        self.assertEqual((done["change"], done["closed"], gh.pulls[0]["state"]), (None, 40, "closed"))
        save(gh, {"at_once": 3})
        gh.merge(41)
        self.assertEqual(save(gh, {"at_once": 5})["change"], 42)

    def test_nothing_is_written_when_the_file_has_moved_cannot_be_read_or_holds_somebody_elses_edits(self):
        moved, broken = GitHub(), GitHub(FILE + "  : : [\n")
        with self.assertRaisesRegex(project_settings.Moved, "changed by somebody else"):
            save(moved, {"at_once": 4}, {"at_once": 1})
        with self.assertRaisesRegex(decide.Refused, "cannot be read"):
            project_settings.save(broken, {"at_once": 4}, {"at_once": 2}, broken.opener)
        bad = GitHub(FILE.replace("at_once: 2", "at_once: 200"))
        with self.assertRaisesRegex(decide.Refused, "cannot be read"):
            project_settings.save(bad, {"merge_by_itself": "nothing"}, {"merge_by_itself": "ordinary"}, bad.opener)
        for edit in ({"README__md": "theirs"}, {"factory__yml": FILE + "# theirs\n"}):
            gh = GitHub()
            save(gh, {"at_once": 4})
            wrote = len(gh.writes)
            gh.push(gh.pulls[0]["branch"], **edit)
            with self.assertRaisesRegex(decide.Refused, "other edits"):
                save(gh, {"at_once": 5})
            self.assertEqual(len(gh.writes), wrote)
            self.assertEqual(project_settings.read(gh)["change"], {"number": 40, "values": None})
        self.assertEqual((moved.writes, broken.writes, bad.writes), ([], [], []))

    def test_a_forks_branch_of_the_same_name_is_not_ours(self):
        gh = GitHub()
        gh.branches["open-factory-floor/settings-x"] = gh.branches["main"]
        gh.pulls.append({"number": 7, "branch": "open-factory-floor/settings-x", "state": "open", "repo": "stranger/shop"})
        self.assertEqual(save(gh, {"at_once": 4})["change"], 41)

    def test_only_these_settings_and_only_what_each_may_be(self):
        gh = GitHub()
        for want in ({}, None, {"keep_off": []}, {"merge_by_itself": "always"}, {"at_once": 0}, {"at_once": 11}, {"at_once": True}, {"at_once": "3"}, {"check": ""}, {"check": "a\nb"}, {"check": "x" * 1001}, {"check": 3}):
            with self.subTest(want), self.assertRaises(decide.Refused):
                project_settings.save(gh, want, {}, gh.opener)
        bare = GitHub(FILE[:FILE.index("  check:")])
        with self.assertRaisesRegex(decide.Refused, "not set"):
            save(bare, {"check": "make"})
        with self.assertRaisesRegex(decide.Refused, "already"):
            save(gh, {"at_once": 2})
        self.assertEqual((gh.writes, bare.writes), ([], []))

    def test_what_github_refuses_or_leaves_unsaid_is_told(self):
        for where, code, kind, words in (("trees", 403, decide.Refused, "may not do this"), ("pulls", 502, decide.NotKnown, "Look under Changes")):
            gh = GitHub()
            gh.fail = {where: code}
            with self.subTest(where), self.assertRaisesRegex(kind, words):
                save(gh, {"at_once": 4})


class AtTheServer(unittest.TestCase):
    def floor(self, deciding=True, **gh):
        hub = GitHub(**gh)
        made = app.Projects({"example/shop": "made-up"}, hub=lambda name, token: hub, deciding=deciding, whoami=lambda: {"login": "alice", "id": 5}, opener=hub.opener)
        return made, hub

    def press(self, made, want, was):
        return app.act(made, "/api/v1/projects/example/shop/settings", {}, json.dumps({"want": want, "was": was}).encode())

    def test_somebody_who_may_write_saves_and_what_is_waiting_is_told_to_all(self):
        made, hub = self.floor()
        self.assertEqual(self.press(made, {"merge_by_itself": "nothing"}, {"merge_by_itself": "ordinary"}), (200, {"did": "settings", "values": {"merge_by_itself": "nothing"}, "by_itself": False, "change": 40}))
        status, said = app.answer(made, "/api/v1/projects/example/shop/settings", {})
        self.assertEqual((status, said["may"], said["change"]), (200, True, {"number": 40, "values": {"merge_by_itself": "nothing"}}))

    def test_a_reader_an_archived_project_and_a_floor_that_only_looks_change_nothing(self):
        for kw in ({"rights": {"pull": True}}, {"archived": True}, {"deciding": False}):
            made, hub = self.floor(**kw)
            with self.subTest(kw):
                self.assertEqual(self.press(made, {"at_once": 4}, {"at_once": 2})[0], 409)
                self.assertIs(app.answer(made, "/api/v1/projects/example/shop/settings", {})[1]["may"], False)
                self.assertEqual(hub.writes, [])


@unittest.skipUnless(shell.NODE, "no node here to run the page's own functions")
class OnThePage(unittest.TestCase):
    MAY = {"standing": "write", "archived": False, "may": ["look", "decide"], "login": "alice"}
    GOT = {"may": True, "values": {"merge_by_itself": "ordinary", "at_once": 1, "check": "npm test"}, "change": None, "skips": ["**/*.md"], "merger": True}
    DONE = {"did": "settings", "change": 40, "values": {"merge_by_itself": "everything"}, "by_itself": False}
    PRESS = """globalThis.atOnceCard = () => el("section");      // (the floor's own number, beside these: tests/test_request_page.py)
const button = words => els.panel.all().find(n => n.tag === "button" && n.text().includes(words)), turn = () => new Promise(r => setTimeout(r, 0));
(async () => { showSection("settings"); await turn(); """

    def run_(self, then, **given):
        return shell.run_node(self.PRESS + then + " })();", **{**shell.EVERY, "access": self.MAY, "settings": self.GOT, "done": self.DONE, **given})

    def test_a_choice_asks_once_says_what_it_means_and_is_saved_as_a_change(self):
        out = self.run_("""button("Everything that passes").click(); const asks = els.panel.text(), early = sent.length; button("Save").click(); await turn(); await turn();
const after = els.panel.text(); button("See the change").click(); console.log(JSON.stringify({asks, early, sent, after, watched, section}));""")
        self.assertIn("every change merges with nobody pressing Merge, once its review and tests pass. Changes to only **/*.md get no review", out["asks"])
        self.assertEqual((out["early"], out["sent"]), (0, [["projects/example/shop/settings", {"want": {"merge_by_itself": "everything"}, "was": {"merge_by_itself": "ordinary"}}]]))
        for said in ("Saved as a change. It takes effect when it is merged. It waits for a person to merge it.", "Changing to “Everything that passes”: waiting to merge"):
            self.assertIn(said, out["after"])
        self.assertEqual((out["watched"], out["section"]), (["the settings change"], "changes"))

    def test_where_every_change_merges_by_itself_it_says_so(self):
        out = self.run_("""button("Nothing").click(); button("Save").click(); await turn(); await turn(); console.log(JSON.stringify(els.panel.text()));""",
                        done={**self.DONE, "values": {"merge_by_itself": "nothing"}, "by_itself": True})
        self.assertIn("It merges by itself once its review and tests pass.", out)
        self.assertNotIn("waits for a person", out)

    def test_the_builders_values_are_changed_the_same_way_and_a_refusal_is_shown(self):
        out = self.run_("""els.panel.all().find(n => n.attrs["aria-label"] === "Change: Its own check").click(); const field = els.panel.all().find(n => n.tag === "input");
field.value = "make"; field.oninput(); button("Save").click(); await turn(); await turn(); console.log(JSON.stringify({sent, text: els.panel.text(), kept: field.value}));""", refused="Somebody was first.")
        self.assertEqual(out["sent"][0][1], {"want": {"check": "make"}, "was": {"check": "npm test"}})
        self.assertIn("Somebody was first.", out["text"])

    def test_a_reader_sees_the_values_and_has_nothing_to_press(self):
        for access, got in ((self.MAY, {**self.GOT, "may": False}), ({"standing": "read", "may": ["look"]}, self.GOT)):
            out = self.run_("""console.log(JSON.stringify({text: els.panel.text(), buttons: els.panel.all().filter(n => ["button", "input", "select"].includes(n.tag)).length}));""",
                            access=access, settings={**got, "change": {"number": 40, "values": {"at_once": 4}}})
            self.assertEqual(out["buttons"], 0)
            self.assertIn("npm test", out["text"])
            self.assertIn("Changing to “4”: waiting to merge", out["text"])

    def test_a_persons_review_is_promised_only_where_one_is_needed(self):
        for passes, want in ((["code"], True), (["code", "high"], False)):
            out = self.run_("""console.log(JSON.stringify(els.panel.text()));""", shape={**shell.SHAPE, "front_door": [{"id": "qa", "kind": "review", "automatic_passes": passes}]})
            self.assertEqual("still need a person's review" in out, want)

    def test_no_file_is_named(self):
        self.assertNotIn("factory.yml", shell.function("sectionSettings"))


if __name__ == "__main__":
    unittest.main()
