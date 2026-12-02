"""The factory describes itself, and the local API and app hand that on: read only, one project, this machine."""
import json
import pathlib
import unittest
import urllib.error
import io

from factory import app, config, describe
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
        self.assertEqual(app.answer(Fake(), "/api/v1/projects/example/shop/describe", {}), (200, {"project": "example/shop"}))
        self.assertEqual(app.answer(Fake(), "/api/v1/projects/example/shop/state?x=1", {})[0], 200)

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
            raise urllib.error.HTTPError("u", 404, "gone", {}, io.BytesIO(b""))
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
        self.assertEqual(page.count("<script"), 1)
        self.assertNotIn(' src="', page)
        self.assertIn('fetch("/api/v1/" + path)', page)
        self.assertNotIn("setInterval", page)                        # it never reads GitHub by itself, and nothing ticks
        for needed in ("function route(", "function ride(", "ResizeObserver", 'id="log"', '"#" + c.n', "function holdingBay(", "rework loop", "scrollTop", "async function journey(", "async function verdict(", "binned", "pull requests", "function follow(", "function relayout(", "async function lookForNewer(", "function happenedAt(", "function closeDrawer(", "function closeWin(", 'id="shade"', 'id="wins"', "landed in the bin", "s.step === \"stopped\""):
            self.assertIn(needed, page, needed)                      # crates ride the belts; the line fits the window; the history can be read
        self.assertNotIn("scrollIntoView", page)                     # playing never moves the page: only the history's own box scrolls
