"""The factory describes itself, and the local API and app hand that on: read only, one project, this machine."""
import contextlib
import json
import os
import pathlib
import re
import unittest
import urllib.error
import io
from unittest import mock

from factory import app, config, describe
import made_up_http as httperror
from test_events import RULES
from test_hoppers import RULED

LINES = """
lines:
  - id: api
    workflow: deploy.yml
    watch: release-watch.yml
    feeds: [api/**]
    stations:
      - staging
      - gate:
          unattended: true
          hold_when:
            - risk: high
            - changed: [migrations/**]
            - changed_unless_removed: [plans/**]
            - changed_release_path: true
            - open_action: watch-failed
          release_path: [scripts/release/**]
          not_in_release: [.github/workflows/tests.yml]
      - shipping
  - id: site
    feeds: [site/**]
    stations: [publish]
people:
  action_needed: [alice]
"""


class Describes(unittest.TestCase):
    def test_the_shape_is_the_factory_files_own_in_the_order_it_gives(self):
        d = describe.describe(config.parse(RULED + LINES), "example/shop")
        self.assertEqual((d["version"], d["project"]), (1, "example/shop"))
        self.assertEqual([(s["id"], s["kind"]) for s in d["front_door"]][-1][1], "review")
        api, site = d["lines"]
        self.assertEqual([(s["id"], s["kind"]) for s in api["stations"]], [("staging", "station"), ("gate", "gate"), ("shipping", "station")])
        self.assertEqual((api["workflow"], api["watch"], api["unattended"], site["has_gate"], site["unattended"]), ("deploy.yml", "release-watch.yml", True, False, False))
        gate = api["stations"][1]["gate"]
        self.assertEqual([h["when"] for h in gate["holds_when"]], ["risk", "changed", "changed_unless_removed", "release_path", "open_action"])
        self.assertEqual((gate["unattended"], gate["not_in_release"]), (True, [".github/workflows/tests.yml"]))
        self.assertTrue(gate["always_holds_when"])
        self.assertEqual([(h["id"], h["pick_up"]) for h in d["hoppers"]], [("bugs", "agent"), ("features", "person")])
        self.assertEqual((d["bin"]["label"], d["told_when_a_person_is_needed"]), ("factory-bin", ["alice"]))
        json.dumps(d)                                            # plain data, all of it

    def test_a_file_that_names_little_is_described_as_little_and_a_part_that_cannot_be_used_says_why(self):
        d = describe.describe(config.parse(RULES), "example/shop")
        self.assertEqual((d["lines"], d["hoppers"], d["bin"], d["lines_error"], d["hoppers_error"]), ([], [], None, None, None))
        self.assertEqual((d["merge"], describe.describe(config.parse(RULES + "merge: squash\n"), "example/shop")["merge"]), (None, "squash"))
        broken = describe.describe(config.parse(RULES + "lines:\n  - id: a\n    feeds: [x]\n    stations:\n      - gate: {unattended: perhaps}\nhoppers: yes\n"), "example/shop")
        self.assertEqual(broken["lines"], [])
        self.assertIn("unattended", broken["lines_error"])
        self.assertIn("hoppers", broken["hoppers_error"])


class Fake:
    """Projects, without GitHub."""

    def __init__(self, fail=None):
        self.fail, self.forgot = fail, []

    def forget(self, project):
        self.forgot.append(project)

    def names(self):
        return ["example/shop"]

    def describe(self, project):
        if project != "example/shop":
            raise app.NotFound(project)
        return {"project": project}

    def state(self, project):
        if self.fail:
            raise app.CannotAnswer(self.fail)
        return {"open": []}

    def history(self, project):
        return {"steps": []}

    def login(self):
        return {"login": "bob", "name": "Bob"}

    def access(self, project):
        return {"project": project, "login": "bob", "standing": "write", "may": ["look"], "could_decide": True}


class Answers(unittest.TestCase):
    def test_the_three_questions_and_who_is_asking(self):
        me = app.answer(Fake(), "/api/v1/me", {})[1]
        self.assertEqual((me["where"], me["may"], me["read_only"]), ("local", ["look"], True))
        self.assertEqual((me["login"], me["name"]), ("bob", "Bob"))          # on your own machine, you are whoever the GitHub access is
        self.assertEqual(app.answer(Fake(), "/api/v1/projects/example/shop/access", {})[1]["standing"], "write")
        self.assertEqual(app.answer(Fake(), "/api/v1/projects", {}), (200, {"projects": [{"id": "example/shop"}]}))
        self.assertEqual(app.answer(Fake(), "/api/v1/projects/example/shop/describe", {}), (200, {"project": "example/shop", "intake": "off"}))
        self.assertEqual(app.answer(Fake(), "/api/v1/projects/example/shop/state?x=1", {})[0], 200)

    def test_opening_a_project_is_every_part_as_its_own_address_gives_it(self):
        part = lambda what: app.answer(Fake(), f"/api/v1/projects/example/shop/{what}", {})[1]      # noqa: E731
        self.assertEqual(part("open"), {what: part(what) for what in ("describe", "access", "state", "history")})
        self.assertEqual(app.answer(Fake(), "/api/v1/projects/other/thing/open", {})[0], 404)
        with mock.patch.object(Fake, "state", side_effect=app.NotYet("x")):
            self.assertEqual([part("open")[what] for what in ("state", "history")], [None, None])

    def test_what_is_not_there_and_what_cannot_be_answered_are_said_plainly(self):
        for path in ("/api/v1/nothing", "/api/v1/projects/example/shop/delete", "/api/v1/projects/example/describe", "/api/v1/projects/a b/c/describe"):
            self.assertEqual(app.answer(Fake(), path, {})[0], 404, path)
        self.assertEqual(app.answer(Fake(), "/api/v1/projects/other/thing/describe", {}), (404, {"error": "This server does not answer for that project."}))
        self.assertEqual(app.answer(Fake("GitHub could not be reached."), "/api/v1/projects/example/shop/state", {}), (503, {"error": "GitHub could not be reached."}))

    def test_someone_who_may_not_look_is_told_so_on_every_route(self):
        original, app.who = app.who, lambda headers: {"login": "x", "where": "hosted", "may": []}
        try:
            for path in ("/api/v1/me", "/api/v1/projects", "/api/v1/projects/example/shop/state"):
                self.assertEqual(app.answer(Fake(), path, {})[0], 403)
        finally:
            app.who = original


class History(unittest.TestCase):
    REPORT = {"as_of": "2026-01-16T12:00:00Z", "days": 7, "closed": [],
              "open": [{"number": 12, "title": "Open one", "url": "https://github.test/12", "item": None, "events": [
                  {"type": "change.opened", "time": "2026-01-15T10:00:00Z", "actor": {"kind": "person"}},
                  {"type": "station.finished", "station": "testing", "outcome": "failed", "time": "2026-01-15T10:01:00Z", "uses": "checks", "data": {"factory": {"checks": {"failed": ["tests"]}}}},
                  {"type": "change.updated", "time": "2026-01-15T10:05:00Z"},
                  {"type": "station.finished", "station": "qa", "outcome": "sent_back", "time": "2026-01-15T10:09:00Z", "actor": {"kind": "agent"}}]}],
              "accepted": [{"number": 9, "title": "Done one", "url": "https://github.test/9", "item": 4, "ended": "2026-01-14T09:30:00Z", "events": [
                  {"type": "change.opened", "time": "2026-01-14T09:00:00Z"},
                  {"type": "station.finished", "station": "qa", "outcome": "pass", "time": "2026-01-14T09:20:00Z", "actor": {"kind": "person"}}]}],
              "lines": [{"line": "api", "recent": [{"what": "held", "when": "2026-01-14T09:31:00Z", "carries": [9], "why": "high risk"},
                                                    {"what": "released", "when": "2026-01-14T10:00:00Z", "carries": [9], "by_hand": True}]}]}

    def test_what_happened_is_given_oldest_first_as_steps_a_picture_can_replay(self):
        h = app.history(self.REPORT)
        self.assertEqual([(s.get("change") or s.get("line"), s["step"]) for s in h["steps"]],
                         [(9, "opened"), (9, "review_passed"), (9, "merged"), ("api", "held"), ("api", "released"),
                          (12, "opened"), (12, "tests_failed"), (12, "new_version"), (12, "sent_back")])
        self.assertEqual((h["from"], h["to"], h["kept"]), ("2026-01-14T09:00:00Z", "2026-01-16T12:00:00Z", False))
        by = {(s.get("change") or s.get("line"), s["step"]): s for s in h["steps"]}
        self.assertEqual((by[(12, "sent_back")]["by"], by[(9, "review_passed")]["by"], by[("api", "released")]["by"]), ("the automatic reviewer", "a person", "a person"))
        self.assertEqual((by[("api", "held")]["carries"], h["changes"][9]), ([9], {"title": "Done one", "url": "https://github.test/9", "item": 4, "author": None}))
        json.dumps(h)

    def test_nothing_happened_is_an_empty_history_and_read_again_forgets_what_was_kept(self):
        empty = app.history({"as_of": "2026-01-16T12:00:00Z", "days": 7, "open": [], "accepted": [], "closed": [], "lines": None})
        self.assertEqual((empty["steps"], empty["from"]), ([], "2026-01-16T12:00:00Z"))
        fake = Fake()
        self.assertEqual(app.answer(fake, "/api/v1/projects/example/shop/history", {})[0], 200)
        app.answer(fake, "/api/v1/projects/example/shop/state?fresh=1", {})
        app.answer(fake, "/api/v1/projects/example/shop/describe?fresh=1", {})
        self.assertEqual(fake.forgot, ["example/shop"])


class Hub:
    """GitHub, as far as the factory file: counts how often it is asked."""
    asked = 0

    def __init__(self, repo, token):
        self.repo = repo

    def _request(self, method, path, body=None, accept=None):
        Hub.asked += 1
        if self.repo == "example/gone":
            raise httperror.HTTPError("u", 404, "gone", {}, io.BytesIO(b""))
        return (RULED + LINES).encode()


class Kept(unittest.TestCase):
    def test_an_answer_is_handed_out_again_for_a_while_and_then_worked_out_afresh(self):
        now, Hub.asked = [0.0], 0
        projects = app.Projects({"example/shop": "t"}, clock=lambda: now[0], hub=Hub)
        first = projects.describe("example/shop")
        self.assertIs(projects.describe("example/shop"), first)
        self.assertEqual(Hub.asked, 1)
        now[0] = app.KEPT_SECONDS + 1
        projects.describe("example/shop")
        self.assertEqual(Hub.asked, 2)
        projects.forget("example/shop")
        projects.describe("example/shop")
        self.assertEqual(Hub.asked, 3)

    def test_a_project_it_does_not_answer_for_and_one_github_will_not_show(self):
        projects = app.Projects({"example/gone": "t"}, hub=Hub)
        with self.assertRaises(app.NotFound):
            projects.describe("example/shop")
        with self.assertRaises(app.CannotAnswer) as said:
            projects.describe("example/gone")
        self.assertIn("cannot be read", str(said.exception))


class Unset:
    """GitHub for one project: `files` is what the factory file read answers ("missing" for GitHub's 404, else its
    text), `repo` what a question about the repository answers ("gone" for a 404), and any other question is a 404."""

    def __init__(self, files="missing", repo="readable"):
        self.files, self.repo, self.asked = files, repo, []

    def __call__(self, name, token):
        return self

    def _request(self, method, path, body=None, accept=None):
        self.asked.append(path)
        if path == f"contents/{config.FILE}" and self.files != "missing":
            return self.files.encode()
        if path == "" and self.repo == "readable":
            return b'{"permissions": {"push": true, "pull": true}}'
        raise httperror.HTTPError("u", 404, "Not Found", {}, io.BytesIO(b""))

    def get(self, path):
        return json.loads(self._request("GET", path))


class NotSetUpYet(unittest.TestCase):
    OLD = f"No {config.FILE} on the default branch, or the repository cannot be read with this access."

    def ask(self, gh, what="describe", guide=None):
        projects = app.Projects({"example/shop": "t"}, hub=gh, whoami=lambda: None)
        return app.answer(projects, f"/api/v1/projects/example/shop/{what}", {}, *([guide] if guide else []))

    def test_a_project_that_can_be_read_and_has_no_factory_file_is_said_to_be_not_set_up_with_the_guide(self):
        for what in ("describe", "state"):
            code, body = self.ask(Unset(), what)
            self.assertEqual(code, 503, what)
            self.assertEqual(body, {"error": f"No {config.FILE} on the default branch: this project is not set up yet.", "not_set_up": True,
                                    "guide": "https://openfactoryfloor.org/guides/setup/"}, what)
        self.assertEqual(self.ask(Unset(), guide="https://example.com/setup/")[1]["guide"], "https://example.com/setup/")      # whoever runs the floor may name their own
        self.assertNotIn("reading", self.ask(Unset())[1])
        self.assertIsInstance(app.NotSetUp("x"), app.CannotAnswer)

    def test_a_repository_this_access_cannot_read_is_said_as_it_always_was(self):
        gh = Unset(repo="gone")
        self.assertEqual(self.ask(gh), (503, {"error": self.OLD}))
        self.assertEqual(gh.asked, [f"contents/{config.FILE}", ""])

    def test_another_404_inside_a_reading_is_never_taken_for_a_project_that_is_not_set_up(self):
        code, body = self.ask(Unset(files=RULED + LINES), "state")           # the factory file is there; the reading's own questions are not found
        self.assertEqual((code, "not_set_up" in body, "guide" in body), (503, False, False))
        self.assertEqual(body["error"], self.OLD)
        projects = app.Projects({"example/shop": "t"}, hub=Unset(), whoami=lambda: None)

        def work():
            raise httperror.HTTPError("u", 404, "Not Found", {}, io.BytesIO(b""))
        with self.assertRaises(app.CannotAnswer) as said:
            projects._ask("example/shop", "report", work)
        self.assertNotIsInstance(said.exception, app.NotSetUp)
        self.assertEqual(str(said.exception), self.OLD)

    def test_a_factory_file_that_is_there_and_cannot_be_used_is_still_said_to_be_that(self):
        code, body = self.ask(Unset(files="version: 1\nlines: [\n"))
        self.assertEqual(code, 503)
        self.assertTrue(body["error"].startswith("The factory file cannot be used: "))
        self.assertNotIn("not_set_up", body)

    def test_access_says_the_same_as_it_did_when_there_is_no_factory_file(self):
        projects = app.Projects({"example/shop": "t"}, hub=Unset(), whoami=lambda: None)
        said = projects.access("example/shop")
        self.assertEqual((said["standing"], said["merge_kind"] is not None), ("write", True))

    def test_the_setup_guide_is_an_https_address_and_nothing_else(self):
        self.assertEqual(app.setup_guide(""), "https://openfactoryfloor.org/guides/setup/")
        for good in ("https://example.com/setup/", "https://docs.example.co.uk:8443/guides/setup?from=floor#start"):
            self.assertEqual(app.setup_guide(good), good)
        for bad in ("http://example.com/setup/", "javascript:alert(1)", "https://", "https:///setup", "//example.com/setup", "example.com/setup",
                    "https://user:pass@example.com/", "https://user@example.com/", "https://example.com/a b", "https://example.com/\tx", "https://example.com/\nx",
                    "https://example.com/\x7f", "https://example.com\\@evil.example/", "https://exämple.com/", "https://example.com:port/", "https://example.com/" + "a" * 500,
                    "data:text/html,hi"):
            with self.assertRaises(ValueError, msg=bad):
                app.setup_guide(bad)


class Setting(unittest.TestCase):
    def build(self, *argv, **env):
        out, err, handed = io.StringIO(), io.StringIO(), []
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "t-123", **env}, clear=True), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            made = app.build(["--repo", "example/shop", *argv])
            if made != 2:
                with mock.patch.object(app, "handler", lambda projects, page, *a, **k: handed.append(k)), mock.patch.object(app, "Projects", lambda *a, **k: None):
                    made.handler()
        return made, err.getvalue(), handed

    def test_the_setup_guide_comes_from_the_flag_or_the_setting_and_a_bad_one_stops_the_start(self):
        self.assertEqual(self.build()[2], [{}])                                       # unset: the handler is made as it always was, and its default is the project's guide
        self.assertEqual(self.build(FACTORY_SETUP_GUIDE="https://example.com/setup/")[2], [{"guide": "https://example.com/setup/"}])
        self.assertEqual(self.build("--setup-guide", "https://example.com/a/", FACTORY_SETUP_GUIDE="https://example.com/b/")[2], [{"guide": "https://example.com/a/"}])
        for bad in ("http://example.com/setup/", "https://user:pw@example.com/", "https://example.com/a b"):
            made, said, handed = self.build(FACTORY_SETUP_GUIDE=bad)
            self.assertEqual((made, handed), (2, []), bad)
            self.assertIn("Nothing was started.", said)
            self.assertNotIn("pw@", said)                                              # what was given is not said back


class WhoIsLooking(unittest.TestCase):
    def test_what_github_lets_them_do_is_said_and_nothing_more_is_allowed_yet(self):
        class Repo:
            def __init__(self, name, token):
                self.rights = {"example/admin": {"admin": True, "push": True, "pull": True}, "example/write": {"push": True, "pull": True},
                               "example/read": {"pull": True}, "example/none": {"pull": False}, "example/unsaid": {}}[name]

            def get(self, path):
                assert path == ""
                return {"permissions": self.rights}
        names = ("example/admin", "example/write", "example/read", "example/none")
        asked = []
        projects = app.Projects({n: "t" for n in names}, hub=Repo, whoami=lambda: asked.append(1) or {"login": "bob", "name": None})
        said = {n: projects.access(n) for n in names}
        self.assertEqual([said[n]["standing"] for n in names], ["admin", "write", "read", "none"])
        self.assertEqual(app.Projects({"example/unsaid": "t"}, hub=Repo, whoami=lambda: None).access("example/unsaid")["standing"], "read")
        self.assertEqual([said[n]["could_decide"] for n in names], [True, True, False, False])
        self.assertEqual({tuple(said[n]["may"]) for n in names}, {("look",)})           # nothing can be decided from the app yet
        self.assertEqual((said["example/read"]["login"], len(asked)), ("bob", 1))       # GitHub is asked who once

    def test_not_knowing_who_never_stops_anybody_looking(self):
        def broken():
            raise OSError("no network")
        projects = app.Projects({"example/shop": "t"}, hub=lambda n, t: None, whoami=broken)
        self.assertIsNone(projects.login())
        self.assertEqual(app.answer(projects, "/api/v1/me", {})[1]["login"], None)

    def test_github_names_the_login(self):
        class Resp:
            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return self.body
        seen = []

        def opener(req, timeout):
            seen.append((req.full_url, req.get_header("Authorization")))
            return Resp(b'{"login": "bob", "name": "Bob  B"}')
        self.assertEqual(app.github_login("tok", opener), {"login": "bob", "name": "Bob B"})
        self.assertEqual(seen, [("https://api.github.com/user", "Bearer tok")])
        self.assertIsNone(app.github_login("tok", lambda req, timeout: Resp(b"[]")))


class WhoDidIt(unittest.TestCase):
    def test_a_person_is_named_when_github_names_them(self):
        self.assertEqual([app.person(x) for x in ("bob", "edd-dawson", "dependabot[bot]", None, "", "a b", "<b>", 7)],
                         ["@bob", "@edd-dawson", "@dependabot[bot]", "a person", "a person", "a person", "a person", "a person"])
        said = app.history({"as_of": "2026-01-16T12:00:00Z", "days": 7, "open": [], "closed": [], "accepted": [
            {"number": 9, "title": "t", "url": None, "events": [{"type": "change.merged", "time": "2026-01-15T09:00:00Z", "actor": {"kind": "person", "id": "bob"}}]}],
            "lines": [{"line": "api", "recent": [{"what": "released", "when": "2026-01-15T10:00:00Z", "carries": [9], "by_hand": True, "by": "bob"},
                                               {"what": "released", "when": "2026-01-15T11:00:00Z", "carries": [], "by_hand": True}]}]})
        self.assertEqual([s["by"] for s in said["steps"]], ["@bob", "@bob", "a person"])


class Finding(unittest.TestCase):
    def test_the_project_and_the_access_come_from_what_is_already_there(self):
        class Ran:
            def __init__(self, out):
                self.stdout = out
        self.assertEqual(app.find_project({"GITHUB_REPOSITORY": "example/shop"}), "example/shop")
        for url in ("git@github.com:example/shop.git\n", "https://github.com/example/shop\n", "https://github.com/example/shop.git"):
            self.assertEqual(app.find_project({}, run=lambda *a, **k: Ran(url)), "example/shop", url)
        self.assertEqual(app.find_project({}, run=lambda *a, **k: Ran("https://gitlab.com/example/shop")), "")
        self.assertEqual(app.find_token({"GITHUB_TOKEN": "abc"}), "abc")
        self.assertEqual(app.find_token({}, run=lambda *a, **k: Ran("from-gh\n")), "from-gh")
        self.assertEqual(app.find_token({}, run=lambda *a, **k: Ran("two words")), "")


class Page(unittest.TestCase):
    def test_the_page_is_one_file_that_fetches_only_from_its_own_server_and_writes_their_words_as_text(self):
        page = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
        self.assertNotIn("innerHTML", page)
        self.assertNotIn("http://", page.replace("http://www.w3.org/2000/svg", ""))       # the drawing's namespace is a name, not a fetch
        self.assertEqual(page.count("<script"), 2)                   # the page's own, and the few lines in its head that put on a person's own theme (factory/themes.py)
        self.assertNotIn(' src="', page)
        self.assertIn('fetch("/api/v1/" + path)', page)
        self.assertNotIn("setInterval", page)                        # no interval: what the page asks by itself, each ask plans the next; the one other timer, the foot's half-minute wording, asks nothing (tests/test_refresh_by_itself.py)
        for needed in ("function route(", "function ride(", "ResizeObserver", 'id="log"', '"#" + c.n', "function holdingBay(", "rework loop", "scrollTop", "async function journey(", "async function verdict(", "binned", "pull requests", "function follow(", "function relayout(", "async function lookForNewer(", "function happenedAt(", "function closeDrawer(", "function closeWin(", 'id="shade"', 'id="wins"', "landed in the bin", "s.step === \"stopped\""):
            self.assertIn(needed, page, needed)                      # crates ride the belts; the line fits the window; the history can be read
        self.assertNotIn("scrollIntoView", page)                     # playing never moves the page: only the history's own box scrolls

    def part(self, start, end):
        """The page's text from one marker up to another: one function, or one rule."""
        page = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
        return page[page.index(start):page.index(end, page.index(start) + len(start))]

    def test_a_project_that_is_not_set_up_is_shown_a_card_with_the_guide_and_never_the_bare_error(self):
        page = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
        self.assertIn("no.notSetUp = body.not_set_up === true; no.guide = body.guide;", page)
        self.assertIn("else if (e.notSetUp) notSetUp(e.guide);", page)                    # in place of the error's words
        card = self.part('<section id="notsetup"', "</section>")
        self.assertIn("No factory here yet", card)
        self.assertIn("Merge a pull request that adds <code>factory.yml</code>, then press “Refresh”.", card)      # (0.150.0) what to do, alone
        shown = self.part("function notSetUp(", "function noFloor(")
        self.assertIn('guide.startsWith("https://")', shown)                              # the server's address, used only when it is an https one
        self.assertIn('el("a", null, "Setup guide")', shown)
        self.assertIn('a.rel = "noopener noreferrer"', shown)
        self.assertNotIn("onclick", card + shown)
        self.assertIn("#notsetup a { color: var(--accent); text-decoration: underline;", page)      # a link is underlined in every theme: not told by colour alone
        self.assertIn("@media (max-width: 600px) { #notsetup {", page)
        self.assertIn('if (!unset.hidden) { unset.hidden = true; document.getElementById("stage").hidden = false; }', self.part("async function read(", "async function lookForNewer("))

    def test_a_long_change_number_is_never_set_smaller_than_a_four_digit_one_and_a_crate_says_its_number_in_full(self):
        crate = self.part("function crateFor(", "const MARKS")
        self.assertEqual(re.findall(r"font-size:([\d.]+)px", crate), ["9.5"])     # one smaller size, the four-digit one: nothing below it
        self.assertIn('digits.length < 5 || toned ? [S("tspan", {class: "hash"}, "#")] : []', crate)    # one to four digits are written as they were: a "#" and the number
        self.assertIn('"lengthAdjust", "spacingAndGlyphs"', crate)                # a longer one is drawn narrower, at the same height
        self.assertIn("number.getComputedTextLength() > CW - 5", crate)          # and only when it would not fit its crate
        self.assertIn('(c.raw ? "Request #" : "Change #") + c.n', crate)          # pointing at it says the whole number

    def test_a_lamp_or_a_crate_in_a_state_always_carries_its_shape_so_colour_is_never_the_only_signal(self):
        page = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
        marks = dict(re.findall(r'(\w+): "([^"]+)"', self.part("const MARKS = {", "};")))
        self.assertEqual(set(marks), {"tick", "cross", "hold"})
        # Lamps: every one is made by lampAt and set by lampTo, which draws the mark of its state; green is a tick,
        # red a cross, amber a hold, and only idle is left empty.
        self.assertIn('const LAMP_MARK = {go: "tick", stop: "cross", wait: "hold"};', page)
        self.assertIn('lamp.setAttribute("class", "lamp " + tone); lamp.lastChild.setAttribute("d", MARKS[LAMP_MARK[tone]] || "");', page)
        self.assertEqual(page.count('setAttribute("class", "lamp'), 1)                     # nothing else sets a lamp, so none is set without its mark
        self.assertNotIn('S("circle", {class: "lamp', page)                                 # nor is one drawn as a bare disc
        self.assertEqual(page.count('class: "lamp '), 2)                                    # lampAt, and the hopper's valve, which draws its own
        self.assertIn('class: "lamp " + (pick === "agent" ? "go" : "wait")}), S("rect", {x: x - 20, y: neck + 22, width: 40, height: 9, rx: 3}), S("path", {transform: `translate(${x} ${neck + 26.5}) scale(.62)`, d: MARKS[pick === "agent" ? "tick" : "hold"]})', page)
        self.assertIn(".lamp path { fill: none; stroke: var(--mark-ink);", page)
        # Crates: each carries all three marks, and its state's class shows the right one where its "#" stood.
        crate = self.part("function crateFor(", "const MARKS")
        self.assertIn('S("path", {class: "tick", d: MARKS.tick}), S("path", {class: "cross", d: MARKS.cross}), S("path", {class: "hold", d: MARKS.hold})', crate)
        self.assertIn("  numberOn(g, c);\n  g.setAttribute(\"class\", \"crate\"", crate)          # the mark's room is made before the state is set
        self.assertIn(".crate.c-go .state .tick, .crate.c-stop .state .cross, .crate.c-wait .state .hold { display: inline; }", page)
        self.assertIn(".crate.c-go .hash, .crate.c-stop .hash, .crate.c-wait .hash { visibility: hidden; }", page)
        self.assertNotRegex(page, r"\.c-(?:go|stop|wait)[^{}]*\.state[^{}]*\{[^}]*display: none")      # no state's mark is ever hidden
        # The only other place a crate is given a state is a release: it, too, makes the mark's room first.
        self.assertEqual(page.count('" c-go"'), 1)
        self.assertIn('numberOn(g, {n: id.slice(1), tone: "go"});\n      g.setAttribute("class", g.getAttribute("class").replace(/\\bc-(wait|stop)\\b/g, "").trim() + " c-go");', page)
        # The key draws the same marks on its swatches.
        for cls, kind in (("k-go", "tick"), ("k-stop", "cross"), ("k-wait", "hold")):
            self.assertIn(f'<i class="{cls}"><svg viewBox="-5 -3.5 10 7" aria-hidden="true"><path d="{marks[kind]}"/></svg></i>', page)
        # And no theme can take a shape away: no rule keyed on a theme touches a mark.
        for rule in re.findall(r"[^{}]*data-theme[^{}]*\{", page):
            self.assertNotRegex(rule, r"\.(?:state|mark|lamp|hash)\b", rule)

    def test_the_floor_is_given_the_room_the_colour_key_and_the_play_bar_really_leave(self):
        build = self.part("function build() {", "function lineNow(")
        self.assertIn("(bar.offsetHeight || 78) + key.offsetHeight", build)      # both as they are at this width, wrapped or not
        self.assertNotIn('getElementById("key").hidden = false', build.split("const under")[1])      # the key is shown before it is measured, not after
        page = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
        self.assertIn("-webkit-line-clamp: 2", page)                             # a long step does not make the bar taller while it plays

    def test_words_on_the_drawing_are_shortened_to_fit_and_neighbouring_labels_share_the_room(self):
        build = self.part("function build() {", "function lineNow(")
        for ways in ('["holding for a person", "held for a person", "holding"]', '["needs a person\'s review", "needs a person"]',
                     '["waiting for a person to merge", "waits for a person", "to be merged"]', '["sent back: waiting to be reworked", "sent back, to be reworked", "sent back"]'):
            self.assertIn(ways, build, ways)                                     # longest first: the first that fits is written
        self.assertIn("labelRoom = Math.round(W * 0.12) - 10", build)            # the stations are 0.12 of the width apart: two labels can never meet
        fitting = self.part("function fitText(", "function plate(")
        self.assertIn("t.getComputedTextLength() <= room", fitting)              # by the text's own measure, not a guess from its length
        self.assertNotIn("short(sub, Math.floor(w / 6.2))", pathlib.Path(app.PAGE).read_text(encoding="utf-8"))
        self.assertIn("for (const [t, space, ways] of fitted) fitText(t, space, ways);", build)      # once the drawing is on the page

    def test_following_the_action_keeps_to_the_main_belt_when_a_change_is_accepted(self):
        follow = self.part("function follow(", "function words(")
        self.assertIn("const y = step.line ? G.lineOn[step.line] : BELT,", follow)      # the main belt, or the line a release is on
        self.assertNotIn("overOn", follow)                                        # not down after the crate and back up for the next step

    def test_needed_no_release_counts_only_what_the_history_shows_and_the_rest_is_counted_apart(self):
        none = self.part("function neededNone(", "function pastLayout(")
        self.assertIn("carried.has(s.change)) return;", none)                    # a release carried it: it needed one
        self.assertIn("before.length && before.every(when => when[when.length - 1] > i)", none)      # every line on record then has decided a release since
        laid = self.part("function pastLayout(", "function lastStep(")
        self.assertIn("(none.has(k) ? done : unsure).push(k)", laid)
        count = self.part("function doneCount(", "function jump(")
        self.assertIn('" needed no release"', count)
        self.assertIn('" more, release not known"', count)                       # no release carried these, and the history cannot say why

    def test_a_change_two_lines_carry_is_counted_on_the_line_whose_box_its_crate_is_in(self):
        laid = self.part("function pastLayout(", "function lastStep(")
        self.assertIn("const mine = (s.carries || []).filter(k => !on.has(k) || on.get(k) === s.line);", laid)      # not another line's already
        self.assertIn("completed[s.line] = (completed[s.line] || 0) + mine.filter(k => !on.has(k)).length;", laid)
        self.assertIn("docked[s.line] = mine.slice(-3)", laid)                   # the count and the crates are the same changes
        self.assertNotIn("past.steps", self.part("function doneCount(", "function jump("))      # no second count, made another way

    def test_a_crate_that_changes_row_is_never_drawn_over_its_neighbours(self):
        hop = self.part("async function hop(", "function arrange(")
        self.assertLess(hop.index('g.style.opacity = "0"'), hop.index("await closedUp"))      # out of sight first, then the others close up,
        self.assertLess(hop.index("await closedUp"), hop.index("setAt(g, to.x, to.y);", hop.index("await closedUp")))      # and only then is it in its new place
        arrange = self.part("function arrange(", "function setGates(")
        self.assertIn("if (Math.abs(was.y - to.y) > 0.5) hopping.push([g, to]);", arrange)
        self.assertIn("shown.push([g, to.where])", arrange)                      # one of the "+N" waits for the room too

    def test_a_ride_that_is_no_longer_wanted_moves_nothing_also_with_reduced_motion(self):
        ride = self.part("function ride(", "function crateFor(")
        self.assertLess(ride.index("if (run !== running) return Promise.resolve();"), ride.index("if (total < 1 || reduced)"))      # asked before the one move reduced motion makes
        journey = self.part("async function journey(", "const HOP")
        self.assertIn("appear = p => { if (run !== running) return;", journey)
        self.assertNotIn(": setAt(g, to.x, to.y);", journey)                     # no setting down after a wait without asking the same

    def test_a_change_that_needs_a_person_has_a_bay_of_its_own_when_the_factory_names_no_review_station(self):
        build = self.part("function build() {", "function lineNow(")
        self.assertIn("if (!reviewed) {", build)
        self.assertIn('"The bay of changes that need a person"', build)
        self.assertNotIn('spots["hold:review"] = spots.review', build)           # not left on the belt in the tests' queue
        self.assertIn('kind === "review" || !reviewed ? placedAt("hold:review")', build)      # and the tests' window lists it

    def test_a_lines_holding_bay_stops_short_of_completed_whatever_stations_the_line_names(self):
        build = self.part("function build() {", "function lineNow(")
        # Under the gate; with no gate, under the last station (or the middle of a line with none): never at a fixed
        # place hard against the box, which is where a bay as wide as a one-station line's ran into it.
        self.assertIn("const under = gated ? G.gateX[line.id] : stations.length ? x1 - step / 2 : (x0 + x1) / 2, gx = bayAt(under, bw, liveX);", build)
        self.assertNotIn("x1 - 60", build)
        self.assertIn("const bayAt = (under, width, box) => Math.min(under, box - BAY_CLEAR - width / 2);", self.part("const BAY_CLEAR", "function build() {"))
        clear, left = (int(n) for n in re.search(r"const BAY_CLEAR = (\d+), BAY_LEFT = (\d+);", pathlib.Path(app.PAGE).read_text(encoding="utf-8")).groups())
        self.assertIn("bw = Math.min(260, Math.max(150, step - 10));", build)
        self.assertIn("pw = step - 22 >= 76 ? Math.min(PW, step - 22) : Math.max(44, Math.min(76, step - 17));", build)
        # The ordinary line of four stations in a narrow window keeps its stations at 76, their names whole: narrower only when 76 would crowd.
        width = lambda step: min(138, step - 22) if step - 22 >= 76 else max(44, min(76, step - 17))      # noqa: E731
        self.assertEqual([width(s) for s in (160, 98, 95, 93, 90, 70, 50)], [138, 76, 76, 76, 73, 53, 44])
        self.assertIn("liveX = G.lowX - 136", build)
        self.assertIn("x0 = 300, x1 = liveX - 30", build)
        self.assertIn('x: x + pw / 2 + 5, y: y - 3, width: 7,', build)           # the gate's bar: twelve pixels past the gate
        # The page's own sums, done again here for every width it lays out to and every place a gate can stand:
        # the bay ends before "completed" and begins after the bin, and no station (or gate's bar) reaches the next.
        for wide in range(900, 1901, 10):
            box, x0 = wide - 100 - 136, 300
            x1 = box - 30
            for count in range(0, 6):            # none to five stations; a sixth still fits from about 960 wide
                step = (x1 - x0) / count if count else 0
                pw, bw = max(44, min(128, step - 22)), min(260, max(150, step - 10))
                if count:
                    self.assertGreaterEqual(step - pw, 22, (wide, count))
                for under in [x0 + step * k + step / 2 for k in range(count)] or [(x0 + x1) / 2]:
                    at = min(under, box - clear - bw / 2)
                    self.assertLessEqual(at + bw / 2, box - clear, (wide, count))
                    self.assertGreaterEqual(at - bw / 2, left, (wide, count))
        # Its words are fitted to the room on both sides of it, and so are the words that stand beside a line's stations.
        self.assertIn('["holding bay: held for a person", "held for a person", "held"], "wait", 2 * Math.min(gx - BAY_LEFT, liveX - BAY_CLEAR - gx))', build)
        self.assertIn("(stations.length ? x0 + step / 2 - pw / 2 : x1) - 84 - 8, takes(line)));", build)
        self.assertIn('const takes = line => [34, 26, 18, 10].map(most => "takes changes to " + short(', self.part("// Quiet lines are drawn folded.", "function build() {"))
        self.assertIn("const binRoom = (G.lastBay == null ? W : G.lastBay) - 10 - (G.binX + 96);", build)
        self.assertNotIn("if (W >= 1150)", build)

    def test_work_waiting_for_a_station_waits_in_its_rack_and_the_rack_is_drawn_only_while_it_holds_any(self):
        build = self.part("function build() {", "function lineNow(")
        page = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
        # Against the station's body on the side work comes in from, and the overflow of its window goes there only when it has one.
        self.assertIn("const waits = infeed(x, i === 0 ? G.bench : G.tests, kind,", build)
        self.assertIn('spots["in:" + kind] = inside(x, BELT, PW, x, waits ? kind : null);', build)      # no rack: the window counts the rest
        self.assertIn('words: ["waiting for " + kind, "waiting", ""]', build)                          # the station's own name; shorter, or none, where there is less room
        self.assertIn('words: ["waiting for release", "waiting", ""]', build)
        # Drawn from what the layout puts there, under the crates, and gone when it is empty.
        slots = self.part("function slots(", "function showRacks(")
        self.assertIn("if (spots[name] && spots[name].rack) out.racks[name] = put[name];", slots)      # only a place that has crates in it
        self.assertIn("svg.append(rackLayer, crateLayer, moreLayer);", build)
        racks = self.part("function showRacks(", "function showMore(")
        self.assertIn(": plural(all.length, \"change\") + \" waiting for \" + r.name, open));", racks)      # a button, by keyboard too, saying how many (a batching line's says more: test_batch_floor)
        # As big as what it holds, "+N" included, hanging from a fixed top so that its words never move up or down.
        self.assertIn("n = Math.min(all.length, spot.cols * spot.rows), across = Math.min(n, spot.cols), down = Math.ceil(n / spot.cols);", racks)
        self.assertIn('add(g, S("rect", {class: "rack", x: left, y: r.top, width, height: down * (CH + 3) + 3, rx: 4}), said);', racks)
        self.assertIn('said = S("text", {class: "rack-text", y: r.top - 5,', racks)
        self.assertIn("t.setAttribute(\"x\", String(Math.max(r.from + wide / 2, Math.min(r.to - wide / 2, left + width / 2))));", racks)      # over it, moved only as far as it must be
        # While the history plays, a rack is as big as it was or will be until the crates have ridden, and stays until what rides out of it has gone.
        arrange = self.part("function arrange(", "function setGates(")
        self.assertIn("for (const name in next.racks) if ((before[name] || []).length < next.racks[name].length) meanwhile[name] = next.racks[name];", arrange)
        self.assertIn("showRacks(moving ? meanwhile : next.racks);", arrange)
        self.assertIn("return Promise.all(rides).then(() => { if (asked === racksAsked) showRacks(next.racks); });", arrange)
        # In the theme's own materials: tokens only, no colour of its own, and nothing inline.
        rule = page[page.index("  .rack {"):page.index("\n", page.index("  .rack {"))]
        self.assertNotRegex(rule, r"#[0-9a-fA-F]{3}")
        self.assertIn("var(--steel-light)", rule)
        self.assertIn("var(--steel-dark)", rule)
        self.assertNotIn("style:", racks)

    @staticmethod
    def rack(count, cols, rows, right, top):
        """The page's sums for a rack holding `count`: (left, top, width, height), and where each place in use is."""
        n = min(count, cols * rows)
        across, down = min(n, cols), -(-n // cols)
        width = across * 37 + 6
        places = [(right - 2 - 4 - 34 - (i % cols) * 37, top + 3 + (i // cols) * 23) for i in range(n)]
        return (right - width, top, width, down * 23 + 3), places

    def test_a_stations_rack_clears_its_neighbours_at_every_width_and_is_only_as_big_as_what_it_holds(self):
        # The page's own sums, done again here: the main belt's stations, and a rack wherever one fits.
        build = self.part("function build() {", "function lineNow(")
        self.assertIn("const PW = Math.max(96, Math.min(128, Math.round(W * 0.12 - 46)))", build)
        self.assertIn("const body = x - PW / 2, gap = body - (prev + PW / 2), cols = Math.min(2, Math.floor((gap - 8) / STEP)), top = BELT - 3 * (CH + 3) - 3;", build)
        self.assertIn("return {x: body - CW - 4, y: top + 3, cols, rows: 3, dx: -STEP, dy: CH + 3,", build)
        self.assertIn("rack: {right: body + 2, top, from: prev + PW / 2 - 2, to: x - BT / 2 - 4,", build)
        belt, thick, cw, ch = 232, 36, 34, 20
        loop_bottom, roof = belt - 128 + thick, belt - 64
        drawn = []
        for wide in range(900, 1901, 5):
            pw = max(96, min(128, round(wide * 0.12 - 46)))
            for prev, x in ((wide * 0.34, wide * 0.46), (wide * 0.46, wide * 0.58), (wide * 0.34, (wide * 0.46 + wide * 0.58) / 2)):
                body = x - pw / 2
                gap = body - (prev + pw / 2)
                cols = int(min(2, (gap - 8) // 37))
                if cols < 1:
                    continue
                drawn.append((wide, x == wide * 0.46 or x == wide * 0.58))
                top = belt - 3 * (ch + 3) - 3
                for count in range(1, 9):
                    (left, top_, width, height), places = self.rack(count, cols, 3, body + 2, top)
                    self.assertGreaterEqual(left - (prev + pw / 2), 4, wide)              # clear of the station before it
                    self.assertGreaterEqual(left - (prev + pw / 2 - 12 + 7), 4, wide)     # and of that one's lamp
                    self.assertLessEqual(top_ + height, belt, (wide, count))               # never down on the belt
                    for px, py in places:                                                   # every place in use is inside it, with none spare
                        self.assertTrue(left + 2 <= px and px + cw <= body and top_ + 2 <= py and py + ch <= top_ + height - 2, (wide, count))
                    self.assertLess(top_ + height - max(py for _, py in places) - ch, 4, (wide, count))      # no empty row at the bottom
                    self.assertLess(min(px for px, _ in places) - left, 4, (wide, count))                    # nor an empty column
                self.assertGreater(top - 15, loop_bottom, wide)                             # its words stay under the rework loop,
                self.assertLess(top, roof)                                                  # level with the station's roof, at every size
                frm, to = prev + pw / 2 - 2, x - thick / 2 - 4
                self.assertGreater(to - frm, 46, wide)                                      # room for "waiting" at least
        self.assertIn((1440, True), drawn)
        self.assertNotIn((900, True), drawn)                                                 # a narrow window: none, and the window counts the rest
        self.assertIn((900, False), drawn)                                                   # (one station at the front door stands apart: there is room)

    def test_a_release_lines_rack_stands_between_its_name_and_its_first_station(self):
        build = self.part("function build() {", "function lineNow(")
        self.assertIn("from = Math.max(211, 150 + Math.max(54, name.length * 7.6 + 16) / 2 + 6),", build)
        self.assertIn("cols = Math.max(1, Math.min(4, Math.floor((body - 4 - from) / STEP))), top = y - 2 * (CH + 3) - 3;", build)
        self.assertIn("rack: {right: body + (stations.length ? 2 : 0), top, from: 190, to: body - 4,", build)
        for wide in range(900, 1901, 50):
            x1 = wide - 100 - 136 - 30
            for count in range(1, 8):
                step = (x1 - 300) / count
                pw = min(128, step - 22) if step - 22 >= 76 else max(44, min(76, step - 17))
                body = 300 + step / 2 - pw / 2
                for name in ("api", "storefront-site!"):
                    frm = max(211, 150 + max(54, len(name) * 7.6 + 16) / 2 + 6)
                    cols = int(max(1, min(4, (body - 4 - frm) // 37)))
                    for held in range(1, 10):
                        (left, top, width, height), _ = self.rack(held, cols, 2, body + 2, 100 - 49)
                        self.assertGreaterEqual(left, frm, (wide, count, name, held))       # clear of the line's name plate
                        self.assertLessEqual(top + height, 100, (wide, count, name, held))  # and never down on its belt

    def test_a_line_with_no_gate_still_has_a_bay_for_what_is_held_on_it(self):
        # The release gate holds every release on a line with no gate station, so "held" is real there.
        from factory import release_gate
        (line,) = release_gate.lines({"raw": {"lines": [{"id": "cli", "feeds": ["cli/**"], "stations": ["publish"]}]}})
        self.assertIsNone(line["gate"])
        self.assertIn('_answer(HOLD, [_reason("gate.none"', pathlib.Path(release_gate.__file__).read_text(encoding="utf-8"))
        build = self.part("function build() {", "function lineNow(")
        bay = build[build.index("const gated = "):build.index('spots["wait:" + line.id]')]
        self.assertIn('spots["gate:" + line.id] = {', bay)                       # where a held crate is set down (liveLayout: "gate:" + l.line)
        self.assertNotIn("if (gated) {", bay)                                    # drawn for every line, gate or none
        self.assertIn("if (!stations.length) bay.prepend(", bay)                 # a line that names no station: its bay hangs from the belt

    def test_a_quiet_line_is_folded_and_a_line_with_anything_on_it_is_always_open(self):
        wanted = self.part("function foldsWanted(", "function quietWords(")
        # Now: what the last reading puts on the line, and a release that is held, undone or failed there.
        self.assertIn("for (const c of liveLayout()) note(c.where);", wanted)
        self.assertIn("for (const line of shape.lines) if (needsLooking(line)) busy.add(line.id);", wanted)
        # In the replay: what stands on the line at the step shown, the step's own line, and where what it moves set out from.
        self.assertIn("const here = pastLayout(at).crates, step = past.steps[at]", wanted)
        self.assertIn("if (step && step.line) busy.add(step.line);", wanted)
        self.assertIn("for (const c of pastLayout(at - 1).crates) if (stands.get(c.id) !== c.where) note(c.where);", wanted)
        self.assertIn('!w.startsWith("dock:")', wanted)                         # what a line has released is in "completed": it does not keep the line open
        # Folded only when quiet and not opened by a person: whatever the person chose, a line with something on it is open.
        self.assertIn("quiet = ids.filter(id => !chosen.has(id) && !busy.has(id))", wanted)
        build = self.part("function build() {", "function lineNow(")
        self.assertIn("if (nLines > 1 && !folds.busy.has(line.id)) {", build)    # the control that folds a line is only on one with nothing on it

    def test_a_line_folds_only_when_the_page_knows_it_is_quiet(self):
        looking = self.part("function needsLooking(", "function foldsWanted(")
        self.assertIn("if (!state || !line.workflow) return false;", looking)    # before the first reading ("still reading"), and a line that is not followed
        self.assertIn("const now = (state.lines || []).find(l => l.line === line.id);", looking)      # none of the lines' releases could be read: no line has one
        for why in ("!now", "!Array.isArray(now.stopped_by)", "now.stopped_by.length > 0", '["held", "undone", "failed", "stopped"].includes(now.now.what)'):
            self.assertIn(why, looking, why)     # its releases not read; its alerts not read; an alert open; its newest run held, undone, failed, or stopped before the gate
        # The reading's own words for how a run ended, which is all the page goes by.
        from factory import status
        words = pathlib.Path(status.__file__).read_text(encoding="utf-8")
        self.assertIn('what = "stopped"         # a station of the project\'s own stopped the run before the gate', words)
        self.assertIn('line["stopped_by"] = None            # could not be read: the report says so', words)
        self.assertEqual(set(status.RELEASE_WORDS.values()) - {"released"} - {None}, {"held", "undone", "failed"})
        unread = self.part("function lineUnread(", "function needsLooking(")
        self.assertIn("return !!state && !!line.workflow && !(state.lines || []).some(l => l.line === line.id);", unread)
        wanted = self.part("function foldsWanted(", "function quietWords(")
        self.assertIn("for (const line of shape.lines) if (lineUnread(line)) { busy.add(line.id); ever.add(line.id); }", wanted)      # in the replay too, and at every step alike
        said = self.part("function quietWords(", "function sayQuiet(")
        self.assertEqual(said.count('"quiet"'), 1)                               # said in one place, and only of a line that is followed and was read
        self.assertNotIn("stopped by an alert", pathlib.Path(app.PAGE).read_text(encoding="utf-8"))      # a line an alert is stopping is open: no strip says so
        now = self.part("function lineNow(", "function placedAt(")
        self.assertIn('"Its releases could not be read."', now)                  # what the open line's own window says of these
        self.assertIn('"Whether an alert is stopping it could not be read."', now)
        self.assertIn('if (now.now && now.now.what === "stopped") return "The newest release run was stopped before the gate, "', now)      # and such a line, open, is not called flowing

    def test_the_control_a_strip_opens_to_is_brought_into_view_with_the_focus(self):
        chosen = self.part("function setFold(", 'document.getElementById("foldall")')
        self.assertLess(chosen.index("now.focus({preventScroll: true});"), chosen.index("const box = now.getBoundingClientRect()"))
        self.assertIn("const by = box.top < 12 ? box.top - 12 : box.bottom > room - 12 ? Math.min(box.top - 12, box.bottom - room + 12) : 0;", chosen)
        self.assertIn("if (by) window.scrollBy(0, by);", chosen)

    def test_a_floor_of_one_line_is_never_folded_and_is_laid_out_by_the_sums_it_always_was(self):
        wanted = self.part("function foldsWanted(", "function quietWords(")
        self.assertIn('if (ids.length < 2) return {folded: new Set(), sized: new Set(), busy: new Set(ids), key: ""};', wanted)
        build = self.part("function build() {", "function lineNow(")
        self.assertIn("all.hidden = nLines < 2;", build)                         # and nothing to open or fold them all with
        self.assertLess(build.index("all.hidden = nLines < 2;"), build.index("key.offsetHeight"))      # hidden before the key is measured, so the floor gets the room it had
        self.assertIn('<button id="foldall" type="button" hidden></button>', pathlib.Path(app.PAGE).read_text(encoding="utf-8"))
        # The page's own sums, done again here. With nothing folded every line is where it was: 222 below the one
        # before, the first 78 under the return belt, and the floor as tall as it was, with a bin and without.
        fold = self.part("// Quiet lines are drawn folded.", "function build() {")
        up, down, fold_up, fold_first = (int(n) for n in re.search(r"const LINE_UP = (\d+), LINE_DOWN = (\d+), FOLD_UP = (\d+), FOLD_FIRST = (\d+), FOLD_DOWN = BT \+ 8;", fold).groups())
        self.assertIn("const beltsAt = (top, folds) => { let y = top; return shape.lines.map((line, i) => { const f = folds.has(line.id); y += f ? (i ? FOLD_UP : FOLD_FIRST) : LINE_UP; const here = y; y += f ? FOLD_DOWN : LINE_DOWN; return here; }); };", fold)
        self.assertIn("return (ys.length ? ys[ys.length - 1] : top2 + LINE_UP) + BT + (shape.bin ? 158 : lastFolded(set) ? 24 : 112); };", build)
        belt, thick = 232, 36
        fold_down, top2 = thick + 8, belt + thick + 132 + thick + 28

        def belts(folded):
            y, out = top2, []
            for i, f in enumerate(folded):
                y += (fold_up if i else fold_first) if f else up
                out.append(y)
                y += fold_down if f else down
            return out

        def high(folded, has_bin):
            ys = belts(folded)
            return (ys[-1] if ys else top2 + up) + thick + (158 if has_bin else 24 if folded and folded[-1] else 112)
        for n in range(0, 7):
            self.assertEqual(belts([False] * n), [top2 + 78 + i * 222 for i in range(n)])
            for has_bin in (True, False):
                self.assertEqual(high([False] * n, has_bin), belt + thick + 132 + thick + 28 + (max(n, 1) - 1) * 222 + 78 + thick + (158 if has_bin else 112))
        # Folded, a line takes its belt and a little: the turntable where it begins (ten wider than the belt) clears
        # the next one's, and the first leaves "completed" the room for its name (26 above the belt).
        self.assertGreaterEqual(fold_up + fold_down, thick + 10 + 4)
        self.assertLessEqual(fold_up + fold_down, 56)
        self.assertGreaterEqual(fold_first, 26 + 4)
        self.assertLess(high([True] * 5, True), high([False] * 5, True) - 4 * 160)   # five quiet lines: a floor of little more than one line's height

    def test_a_folded_line_says_what_it_is_and_only_what_the_page_knows_and_opens_from_the_keyboard(self):
        build = self.part("function build() {", "function lineNow(")
        strip = build[build.index("if (folded.has(line.id)) {"):build.index("// Open because a person opened it")]
        self.assertIn('tabindex: "0", role: "button", "aria-expanded": "false"', strip)
        self.assertIn('"aria-label": "Release line " + line.id + ", folded away while nothing is on it. Open it."', strip)
        self.assertIn("pressed(strip, () => setFold(line.id, true))", strip)
        self.assertIn('if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); }', build[build.index("const pressed = (g, go)"):build.index("if (folded.has(line.id)) {")])
        self.assertIn("band(G.trunkX + BT - 6, y, G.lowX - 136, y)", strip)      # the belt carries on, as wide as everywhere
        self.assertIn('"What has been released on line " + line.id, released', strip)      # and what it has released can still be opened
        self.assertIn('tabindex: "0", role: "button", "aria-expanded": "true"', build[build.index("// Open because a person opened it"):])      # the control that folds it again
        said = self.part("function quietWords(", "function sayQuiet(")
        self.assertIn('!state ? "still reading"', said)                          # before a reading, it is not called quiet
        self.assertIn('!line.workflow ? "releases not followed" : lineUnread(line) ? "releases not read" : "quiet"', said)
        self.assertIn('count = completed ? (completed[line.id] || 0) + " completed" : null', said)      # the same count the box shows for an open line
        self.assertIn('then || !state || !line.workflow ? null : now && now.last_released ? "last release " + now.last_released.ago + " ago"', said)      # the reading's own words for when; nothing is said of it in the replay
        self.assertNotIn("api(", said)                                           # nothing new is asked of the server
        self.assertIn("sayQuiet(completed);", self.part("function doneCount(", "function jump("))      # the count moves with the box's counts
        fit = self.part("function sayQuiet(", "function build() {")
        self.assertIn("if (left >= 110) fitText(q.feeds, left, takes(q.line)); else q.feeds.textContent = \"\";", fit)      # what it takes, in the room what it says leaves

    def test_what_a_person_opened_is_kept_in_this_browser_by_project_and_line(self):
        fold = self.part("// Quiet lines are drawn folded.", "function foldsWanted(")
        self.assertIn('localStorage.getItem("factory.folds")', fold)
        self.assertIn("all[project] = [...keptOpen]; else delete all[project];", fold)
        self.assertEqual(fold.count("try {"), fold.count("catch (e)"))           # a browser that keeps nothing still shows the floor
        self.assertGreaterEqual(fold.count("try {"), 2)
        self.assertIn("keptOpen = new Set(had.filter(id => ids.includes(id)));", fold)      # a line the factory file no longer names is forgotten
        self.assertIn("if (keptOpen.size !== had.length && !shape.lines_error) keepChoices();", fold)      # but not because the file could not be read this once
        chosen = self.part("function setFold(", "function words(")
        self.assertIn("if (open) kept.add(id); else kept.delete(id);", chosen)
        self.assertIn("if (folded.size) for (const line of shape.lines) kept.add(line.id); else kept.clear();", chosen)      # all at once
        self.assertIn("now.focus({preventScroll: true});", chosen)               # the keyboard stays on the line that was opened or folded

    def test_the_replay_folds_by_the_step_alone_so_a_step_played_is_the_step_set_down(self):
        snap = self.part("function snap(moving) {", "function tallies(")
        self.assertLess(snap.index("refit(then ? past.steps[at] : null);"), snap.index("arrange("))      # the lines this step folds, before anything is set down
        self.assertLess(snap.index("refit(then ? past.steps[at] : null);"), snap.index("pastLayout(at)"))      # and the step is laid out on the floor as it is drawn for it
        build = self.part("function build() {", "function lineNow(")
        self.assertLess(build.index("G.stations[line.id] = stations.map((st, k) => ({id: st.id, spot:"), build.index("if (folded.has(line.id)) {"))      # a folded line's stations keep their names: the history is laid out by them
        play = self.part("async function play() {", "function pause(")
        self.assertLess(play.index("if (refit(past.steps[at])) {"), play.index("await arrange(laid.crates, true, run, past.steps[at]);"))
        self.assertLess(play.index("if (refit(past.steps[at])) {"), play.index("const laid = pastLayout(at);"))
        again = play[play.index("if (refit(past.steps[at])) {"):play.index("setGates(laid.gates); words(); follow(past.steps[at]);")]
        self.assertIn("const was = at > 0 ? pastLayout(at - 1) : null;", again)   # drawn again, the floor is set down as the step before left it
        self.assertIn("arrange(was ? was.crates : rawCrates(true), false, run);", again)
        refit = self.part("function refit(", "function redraw(")
        self.assertIn("foldsWanted().key === foldsBuilt) return false;", refit)   # only when the folded lines are not the ones wanted
        wanted = self.part("function foldsWanted(", "function quietWords(")
        self.assertNotIn("playing", wanted)                                       # which lines are folded never depends on how the step was reached
        self.assertNotIn("foldsBuilt", wanted)
        self.assertIn("ever = new Set(past.steps.map(s => s.line).filter(Boolean));", wanted)      # the floor's scale in the replay: by the lines the history is ever on
        build = self.part("function build() {", "function lineNow(")
        self.assertIn("const tall = high(folds.sized), fit = room / tall;", build)
        self.assertIn("const ys = beltsAt(top2, folded), H = high(folded);", build)
        self.assertIn('svg.style.maxHeight = fits ? (H === tall ? room : room * H / tall) + "px" : "";', build)      # drawn smaller to fit, it keeps one scale while lines fold

    def test_a_fold_never_makes_the_page_jump_and_one_made_during_a_ride_sets_everything_down(self):
        held = self.part("function partY(", "function refit(")
        self.assertIn("if (about && seen(partY(about))) return about;", held)     # the part the step is about, when it is in view
        self.assertIn("if (Math.abs(by) > 0.5) window.scrollBy(0, by);", held)    # held where it was, at once
        self.assertNotIn("smooth", held)
        redraw = self.part("function redraw(", "function setFold(")
        self.assertIn("const was = playing; pause(); running++;", redraw)         # whatever was riding stops,
        self.assertIn("keeping(still, () => { build(); snap(); });", redraw)      # and is set down where its step leaves it
        self.assertIn("if (was && past && at != null && at < past.steps.length - 1) play();", redraw)
        page = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
        self.assertNotIn("transition", page[page.index("/* A quiet release line, folded"):page.index(".crate { cursor: pointer;")])      # no animation to a fold, so none to switch off for reduced motion

    def test_the_rework_loops_words_are_fitted_beside_the_last_hopper(self):
        build = self.part("function build() {", "function lineNow(")
        self.assertIn('2 * ((G.bench + lastDoor) / 2 - (px + hw / 2 + 10)), ["← rework loop: sent back, round again to whoever built it", "← rework loop: sent back, round again", "← rework loop"]', build)

    def test_what_was_left_of_the_allowance_is_said_as_of_the_reading_it_came_with(self):
        stamp = self.part("function stamp() {", "async function read(")
        said = self.part("function allowanceWords() {", "function sectionSettings() {")      # (0.142.0) in Numbers and cost, not in the menu's foot
        self.assertIn('" left then"', said)                  # after THIS reading:
        self.assertIn('"Used " + plural(g.last_reading.paid, "request") + " at " + readingAt(state.as_of)', said)
        self.assertNotIn("left then", stamp)                                 # the foot says only when it was updated
        self.assertIn('when = updatedWords(state.as_of, Date.now())', stamp)
        self.assertNotIn("left this hour", pathlib.Path(app.PAGE).read_text(encoding="utf-8"))                          # it is not what is left now

    def test_the_cost_is_asked_for_only_when_cost_is_pressed_and_is_shown_as_text_at_list_price(self):
        page = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
        self.assertEqual(page.count('"/cost"'), 1)                               # one place asks for it,
        show = self.part("function showCost(", 'document.getElementById("cost").addEventListener("click", () => goSection("numbers"));')
        self.assertIn('api("projects/" + project + "/cost")', show)              # the section "Numbers and cost" asks for it,
        # (v0.137.0) and nothing else does: no reading. "Cost" goes to that section, and the section is the one caller
        self.assertEqual(page.replace("function showCost(", "").count("showCost("), 1)
        self.assertIn('smallButton("Work it out", true, () => {', self.part("function sectionNumbers()", "function sectionSettings()"))      # asked only on a press, as "Cost" was
        self.assertIn('try { d = showCost(); }', self.part("function sectionNumbers()", "function sectionSettings()"))
        self.assertIn("if (!d.isConnected) return;", show)                       # closed, it asks no more
        self.assertIn("++tries < 60", show)                                      # and it never asks without end
        fill = self.part("function fillCost(", "function showCost(")
        for said in ("At list price", "not a bill", "worked out \" + agoWords(got.age_seconds) + \" ago", "By kind of work", "By how each change ended", "By release line", "by hopper", "How it has moved"):
            self.assertIn(said, fill, said)
        # A workflow file's name is somebody else's word: every cell of every table is set as text.
        table = self.part("function table(", "function movedChart(")
        self.assertIn('el("td", null, cell == null ? "" : String(cell))', table)
        self.assertIn("w.what || w.workflow", fill)
        for markup in ("innerHTML", "insertAdjacentHTML", "outerHTML", "document.write"):
            self.assertNotIn(markup, page, markup)
        self.assertIn('<button id="cost" type="button" hidden', page)            # not shown until the floor is, nor to somebody not signed in
        self.assertIn('document.getElementById("cost").hidden = true;', self.part("function askToSignIn(", "document.getElementById(\"signin-go\")"))

    def test_every_open_windows_close_stays_clear_however_many_are_open(self):
        drawer = self.part("function drawer(", "document.addEventListener(\"keydown\"")
        step = int(re.search(r"d\.style\.marginTop = n \* (\d+) \+ \"px\"", drawer).group(1))
        self.assertGreaterEqual(step, 48)                                        # a window's top padding and its Close are 47 pixels: the next lies below them
        self.assertNotIn("Math.floor(n / 6)", drawer)                            # never back to the top, over the ones already open
        page = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
        self.assertIn("#wins { position: fixed; inset: 0; overflow: auto;", page)      # a pile taller than the window scrolls
        self.assertIn("if (e.target === e.currentTarget) closeDrawer();", page)  # a click between the windows is still a click outside
