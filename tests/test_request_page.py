"""The Request page (intake.Page, and its routes in app.py): a person sends a request in their own words, with their own
GitHub access, and sees where their requests stand. Offline: GitHub is made up, and every call goes over the made-up
wire (test_builder.Wire), so an address GitHub would refuse fails here too."""
import datetime
import http.client
import http.server
import io
import json
import pathlib
import threading
import unittest
import urllib.parse
from unittest import mock

from factory import app, config, decide, hoppers, intake, kept, review_gate, store
import made_up_http as httperror
from test_builder import Answer, Wire
from test_events import RULES

PROJECT = "example/shop"
NOW = datetime.datetime(2026, 1, 15, 12, 0, tzinfo=datetime.timezone.utc).timestamp()
ME = {"login": "alice", "name": None, "id": 7}
ASKED = RULES + """
hoppers:
  - id: requests
    label: request
    pick_up: agent
bin:
  label: factory-bin
builder:
  go: factory-go
"""
SAFE = "b" * 40                    # a builder commit the floor is told is new enough (FACTORY_BUILDER_COMMITS)
OLD = "a" * 40
JOBS = ("jobs:\n  build:\n    uses: openfactoryfloor/factory/.github/workflows/builder.yml@{sha}\n    with:\n      factory_ref: {ref}\n"
        "      item: ${{{{ inputs.item }}}}\n")
WORKFLOW = ('name: factory-builder\non:\n  schedule:\n    - cron: "53 6 * * *"\n  workflow_dispatch:\n    inputs:\n      item:\n        default: ""\n'
            + JOBS.format(sha=SAFE, ref=SAFE))


def setUpModule():
    told = mock.patch.dict("os.environ", {intake.BUILDER_COMMITS: SAFE})
    told.start()
    unittest.addModuleCleanup(told.stop)
FREE = {"stopped": "", "full": "", "held": {}}


def stamp(seconds_ago: float) -> str:
    return datetime.datetime.fromtimestamp(NOW - seconds_ago, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Shop:
    """The made-up GitHub behind the wire: one repository, its issues, and what was written to it."""

    repo = PROJECT

    def __init__(self, push=True, archived=False, workflow=WORKFLOW, create_fails=None, dispatch_fails=None, keeps_labels=True):
        self.push, self.archived, self.workflow = push, archived, workflow
        self.create_fails, self.dispatch_fails, self.keeps_labels = create_fails, dispatch_fails, keeps_labels
        self.issues, self.wrote, self.dispatched = {}, [], []

    def issue(self, number, title="Old one", author=ME, ago=3600, body=None, state="open", labels=("request", "factory-go"), pr=False, repo=PROJECT):
        self.issues[number] = {"number": number, "title": title, "user": {"login": author["login"], "id": author["id"], "type": "User"},
                               "created_at": stamp(ago), "state": state, "state_reason": None, "labels": [{"name": n} for n in labels],
                               "body": body if body is not None else hoppers.DOOR + "\n" + hoppers.KIND_LINE.format(kind="person") + "\n\nwords\n",
                               "repository_url": f"https://api.github.com/repos/{repo}", **({"pull_request": {}} if pr else {})}
        return self.issues[number]

    def get(self, path):
        if path == "":
            return {"full_name": PROJECT, "default_branch": "main", "archived": self.archived, "permissions": {"admin": False, "push": self.push, "pull": True}}
        if path == "contents/.github/workflows/factory-builder.yml":
            if self.workflow is None:
                raise httperror.HTTPError(path, 404, "Not Found", {}, io.BytesIO(b""))
            return self.workflow.encode()
        if path == "contents/factory.yml":
            return ASKED.encode()
        if path == "issues?state=open&per_page=100&page=1":      # everybody's, to count what is in operation
            return [i for i in self.issues.values() if i["state"] == "open"]
        if path == "issues?creator=alice&state=all&sort=created&direction=desc&per_page=100":
            return sorted(self.issues.values(), key=lambda i: i["created_at"], reverse=True)
        if path.startswith("issues/") and path.split("/")[1].isdigit() and path.count("/") == 1:
            if getattr(self, "unreadable", False):
                raise httperror.HTTPError(path, 404, "Not Found", {}, io.BytesIO(b""))      # (a 5xx would be asked again, slowly)
            return self.issues[int(path.split("/")[1])]
        if path.startswith("pulls?state=all&head=example:factory/item-") and path.endswith("&per_page=20"):
            return []
        if path == "pulls?state=all&sort=created&direction=desc&per_page=100":
            return []
        if path.startswith("actions/workflows/factory-builder.yml/runs?status=") and path.endswith("&per_page=20"):
            return {"workflow_runs": []}
        if path in ("collaborators/alice/permission", "collaborators/robin/permission"):
            return {"permission": "write" if self.push else "read"}
        raise AssertionError(path)

    def write(self, method, path, body):
        self.wrote.append((method, path, body))
        if (method, path) == ("POST", "issues"):
            if self.create_fails:
                raise httperror.HTTPError(path, self.create_fails, "no", {}, io.BytesIO(b""))
            number = 100 + len(self.issues)
            made = self.issue(number, body["title"], ago=0, body=body["body"], labels=body["labels"] if self.keeps_labels else body["labels"][:1])
            return {"number": made["number"]}
        if (method, path) == ("POST", "actions/workflows/factory-builder.yml/dispatches"):
            if self.dispatch_fails:
                raise httperror.HTTPError(path, self.dispatch_fails, "no", {}, io.BytesIO(b""))
            self.dispatched.append(body)
            return None
        if method == "PATCH" and path.startswith("issues/"):
            self.issues[int(path.split("/")[1])].update(body)
            return {}
        if method == "DELETE" and path.startswith("issues/") and "/labels/" in path:
            one = self.issues[int(path.split("/")[1])]
            one["labels"] = [lb for lb in one["labels"] if lb["name"] != urllib.parse.unquote(path.rsplit("/", 1)[1])]
            return []
        if method == "POST" and path.endswith("/comments"):
            return {"id": 1}
        raise AssertionError((method, path))


class Writing(Wire):
    """The wire, which also takes writes (a send, a start, a cancel), and hands raw files back as they are."""

    def __call__(self, req, timeout=None):
        path = self.path(req)
        if req.get_method() == "GET":
            said = self.site.get(path)
            return Answer(said if isinstance(said, bytes) else json.dumps(said).encode())
        said = self.site.write(req.get_method(), path, json.loads(req.data) if req.data else None)
        return Answer(b"" if said is None else json.dumps(said).encode())


class History:
    def __init__(self):
        self.steps = []

    def note(self, step):
        self.steps.append(step)

    def save(self):
        pass


class Floor:
    """What the page's way asks of the app's Projects: the factory file and the kept history."""

    def __init__(self):
        self.histories = {PROJECT: History()}

    def _config(self, project):
        return config.parse(ASKED)

    most = intake.IN_OPERATION

    def requests_most(self, project):
        return self.most


class Sending(unittest.TestCase):
    def setUp(self):
        self.shop = Shop()
        self.wire = Writing(self.shop)
        patched = mock.patch("urllib.request.urlopen", self.wire)
        patched.start()
        self.addCleanup(patched.stop)
        self.gh, self.floor = review_gate.GitHub(PROJECT, "t"), Floor()
        self.page = intake.Page(PROJECT, clock=lambda: NOW)
        self.limits = FREE
        self.page._builder_limit = lambda gh, projects: self.limits

    def send(self, title="Export orders as a spreadsheet", body="Add a button.\n@someone #12", me=ME):
        return self.page.send(self.gh, self.floor, config.parse(ASKED), me, title, body)

    def test_a_send_opens_one_issue_as_the_person_with_the_go_ahead_and_starts_the_builder_for_it(self):
        said = self.send()
        self.assertEqual((said["said"], said["started"], said["number"]), ("Sent. The builder has started on it.", True, 100))
        made = [w for w in self.shop.wrote if w[:2] == ("POST", "issues")]
        self.assertEqual(len(made), 1)
        body = made[0][2]
        self.assertEqual((body["title"], body["labels"]), ("Export orders as a spreadsheet", ["request", "factory-go"]))
        self.assertEqual(hoppers.head_block(body["body"]), [hoppers.DOOR, hoppers.KIND_LINE.format(kind="person"), hoppers.MERGES_PERSON])
        self.assertIn("> `@​someone #​12`", body["body"])                         # quoted as the door quotes: no mention, no link
        self.assertNotIn("factory-request-key", body["body"])
        self.assertEqual(self.shop.dispatched, [{"ref": "main", "inputs": {"item": "100"}}])     # named by its item
        self.assertIn("https://api.github.com/repos/example/shop", self.wire.asked)            # the right to write, asked afresh
        self.assertEqual(hoppers.requester(self.shop.issues[100]), "alice")                     # the person's own requests, as their issues
        self.assertFalse(hoppers.merges_itself(self.shop.issues[100]))
        self.assertEqual(self.floor.histories[PROJECT].steps[0]["step"], "requested")

    def test_a_busy_builder_is_not_started_and_the_page_says_when_it_next_runs(self):
        self.limits = {"stopped": "", "full": "as many items are in progress as at_once allows (1)", "held": {}}
        said = self.send()
        self.assertEqual(said["said"], "Sent. The builder is busy; yours starts when it is next free. It also runs by itself each day at about 06:53 UTC.")
        self.assertEqual((said["started"], self.shop.dispatched), (False, []))
        self.limits = {"stopped": "", "full": "", "held": {"alice": "no new request of this requester's is started while three are in the bin"}}
        self.assertEqual((self.send("Another")["started"], self.shop.dispatched), (False, []))

    def test_started_is_said_only_when_github_took_the_start(self):
        self.shop.dispatch_fails = 403
        said = self.send()
        self.assertFalse(said["started"])
        self.assertTrue(said["said"].startswith("Sent. The builder could not be started from here just now"))
        self.limits = None
        said = self.send("Another")
        self.assertEqual((said["started"], self.shop.dispatched), (False, []))
        self.assertTrue(said["said"].startswith("Sent. Whether the builder is free could not be read just now"))

    def test_no_scheduled_time_is_said_where_the_schedule_is_not_a_plain_daily_or_hourly_one(self):
        for text, said in ((WORKFLOW, "each day at about 06:53 UTC"), (WORKFLOW.replace("53 6 * * *", "23 * * * *"), "each hour, at about 23 minutes past"),
                           (WORKFLOW.replace("53 6 * * *", "0 6 * * 1"), ""), ("on:\n  workflow_dispatch:\n", ""), ("{", ""),
                           (WORKFLOW.replace('    - cron: "53 6 * * *"\n', '    - cron: "53 6 * * *"\n    - cron: "0 9 * * *"\n'), "")):
            with self.subTest(text):
                found = intake.Page.next_run(text)
                self.assertIn(said, found) if said else self.assertEqual(found, "")

    def test_github_not_answering_the_opening_is_said_honestly_and_a_second_press_opens_nothing(self):
        self.shop.create_fails = 502
        said = self.send()
        self.assertEqual(said["said"], "Sent, but we could not tell whether GitHub opened it: look under Your requests.")
        self.assertTrue(said["not_known"])
        self.shop.create_fails = None
        again = self.send()
        self.assertTrue(again["already"])
        self.assertEqual(len([w for w in self.shop.wrote if w[:2] == ("POST", "issues")]), 1)

    def test_a_refused_opening_sends_nothing_and_may_be_tried_again(self):
        self.shop.create_fails = 422
        with self.assertRaises(intake.PageRefused):
            self.send()
        self.shop.create_fails = None
        self.assertEqual(self.send()["number"], 100)

    def test_only_somebody_who_may_write_now_sends(self):
        for shop, why in ((Shop(push=False), intake.NOT_WRITER), (Shop(archived=True), intake.PAGE_ARCHIVED)):
            self.wire.site = shop
            with self.subTest(why), self.assertRaises(intake.PageRefused) as said:
                self.send()
            self.assertEqual(str(said.exception), why)
            self.assertEqual(shop.wrote, [])

    def test_the_same_title_within_ten_minutes_is_already_sent_even_from_another_copy(self):
        self.shop.issue(55, "Export orders as a spreadsheet", ago=300)          # sent from another copy of the floor: seen on GitHub
        said = self.send()
        self.assertEqual((said["already"], said["number"]), (True, 55))
        self.shop.issues[55]["created_at"] = stamp(700)
        self.assertEqual(self.send()["number"], 101)

    def test_ten_a_day_counted_from_github_whatever_the_labels_open_or_closed(self):
        for n in range(10):
            self.shop.issue(10 + n, f"Old {n}", ago=3600 + n, labels=() if n % 2 else ("request",), state="closed" if n % 3 else "open")
        self.assertEqual(self.send()["started"], True)                              # no day's number: only those in operation count

    def test_what_is_not_the_persons_own_door_issue_does_not_count(self):
        other = {"login": "alice", "id": 8}                                         # the same name, another account (a rename)
        for n in range(4):
            self.shop.issue(10 + n, f"Old {n}", author=other)
        for n in range(5):
            self.shop.issue(30 + n, f"Plain {n}", body="no mark here")
            self.shop.issue(40 + n, f"Pull {n}", pr=True)
            self.shop.issue(50 + n, f"Moved {n}", repo="example/elsewhere")
        self.assertEqual(self.send()["started"], True)

    def test_as_many_in_operation_as_the_project_may_have_whoever_sent_them(self):
        other = {"login": "robin", "id": 8}
        for n in range(5):
            self.shop.issue(10 + n, f"Old {n}", author=other if n % 2 else ME, ago=86400 * 30)
        with self.assertRaises(intake.PageRefused) as said:
            self.send()
        self.assertEqual(str(said.exception), "This project has 5 requests in operation, which is as many as it may have. Dealing with one frees a place: merge it, cancel it or send it to the bin.")
        self.assertEqual(self.shop.wrote, [])
        self.floor.most = 6                                                     # its admin's number
        self.assertTrue(self.send()["started"])

    def test_a_strangers_issue_with_the_mark_and_the_label_takes_no_place(self):
        get, asked = self.shop.get, []
        self.shop.get = lambda path: (asked.append(path), {"permission": "read"})[1] if path == "collaborators/stranger/permission" else get(path)
        for n in range(8):
            self.shop.issue(10 + n, f"Mine {n}", author={"login": "stranger", "id": 9})
        self.assertTrue(self.send()["started"])
        self.assertEqual(len(asked), 1, "asked once for each opener")

        def down(path):
            if path == "collaborators/stranger/permission":
                raise httperror.HTTPError(path, 403, "Forbidden", {}, io.BytesIO(b""))
            return get(path)
        self.shop.get = down
        with self.assertRaises(httperror.HTTPError):                            # not known: not guessed
            self.page._in_operation(self.gh, hoppers.settings(config.parse(ASKED)), 5)

    def test_what_a_person_has_dealt_with_frees_its_place_and_what_only_failed_does_not(self):
        built, gave = {}, {}
        get = self.shop.get
        self.shop.get = lambda path: (built.get(int(path.split("item-")[1].split("&")[0]), []) if path.startswith("pulls?state=all&head=") else
                                      [{"event": "labeled", "label": {"name": "factory-bin"}, "actor": {"login": gave[int(path.split("/")[1])]}}] if "/events" in path else get(path))

        def change(number, **more):
            return [{"number": 60, "state": "open", "merged_at": None, "labels": [], "head": {"ref": f"factory/item-{number}", "repo": {"full_name": PROJECT}}, **more}]

        def full():
            return self.page._in_operation(self.gh, hoppers.settings(config.parse(ASKED)), 5) >= 5
        for n in range(5):
            self.shop.issue(10 + n, f"Old {n}")
        plain, binned = self.shop.issues[10]["labels"], [{"name": "request"}, {"name": "factory-bin"}]
        self.assertTrue(full())
        for case, frees in (("closed", True), ("merged", True), ("binned by a person", True), ("its change binned by a person", True), ("taken out of its hopper", True),
                            ("put in the bin by the factory", False), ("sent back: its change is open", False), ("who put it in the bin is not known", False)):
            built.clear(), gave.clear()
            self.shop.issues[10].update(state="open", labels=plain)
            if case == "closed":
                self.shop.issues[10]["state"] = "closed"
            elif case == "merged":
                built[10] = change(10, state="closed", merged_at=stamp(5))
            elif case == "taken out of its hopper":
                self.shop.issues[10]["labels"] = []
            elif case == "its change binned by a person":
                built[10], gave[60] = change(10, labels=[{"name": "factory-bin"}]), "robin"
            elif case.startswith("sent back"):
                built[10] = change(10)
            else:
                self.shop.issues[10]["labels"], gave[10] = binned, {"binned by a person": "robin", "put in the bin by the factory": "github-actions[bot]"}.get(case)
            with self.subTest(case):
                self.assertEqual(full(), not frees)

    def test_the_same_words_again_while_the_first_is_in_operation_are_refused(self):
        self.send()
        self.page.sent.clear()
        self.shop.issues[100]["created_at"] = stamp(86400 * 9)
        with self.assertRaises(intake.PageRefused) as said:
            self.send()
        self.assertIn("You have sent this already, and it is still in operation: request 100.", str(said.exception))
        self.assertEqual(self.send(body="Other words.")["number"], 101)
        self.shop.issues[100]["state"], self.page.sent = "closed", {}
        self.shop.issues[101]["created_at"] = stamp(86400 * 9)
        self.assertTrue(self.send()["started"])

    def test_one_send_at_a_time(self):
        self.page.sending.acquire()
        try:
            with self.assertRaises(intake.PageRefused):
                self.send()
        finally:
            self.page.sending.release()
        self.assertEqual(self.shop.wrote, [])

    def test_what_the_door_refuses_the_page_refuses(self):
        for title, body in (("", "x"), ("x" * 201, ""), ("Fine", "y" * (intake.BODY + 1)), (3, ""), ("Fine", 4)):
            with self.subTest(title=str(title)[:10]), self.assertRaises(intake.PageRefused):
                self.send(title, body)
        self.assertEqual(self.shop.wrote, [])

    def test_a_read_back_that_fails_outright_is_said_as_that(self):
        self.shop.unreadable = True
        said = self.send()
        self.assertEqual((said["started"], self.shop.dispatched), (False, []))
        self.assertIn("could not be read back", said["said"])
        self.assertNotIn("did not keep", said["said"])

    def test_a_label_github_did_not_keep_is_said_and_nothing_is_started(self):
        self.shop.keeps_labels = False
        said = self.send()
        self.assertEqual((said["started"], self.shop.dispatched), (False, []))
        self.assertIn("did not keep its go-ahead label", said["said"])


class Missing(unittest.TestCase):
    """A project without what the page needs: one line, and nothing is sent. No setting is made up."""

    def test_each_missing_part_is_named(self):
        cases = {"a hopper with id `requests` and `pick_up: agent`": ASKED.replace("id: requests", "id: asks"),
                 "`pick_up: agent`": ASKED.replace("    pick_up: agent\n", ""),
                 "a go-ahead label": ASKED.replace("builder:\n  go: factory-go\n", ""),
                 "the bin's label": ASKED.replace("bin:\n  label: factory-bin\n", "")}
        for missing, text in cases.items():
            with self.subTest(missing):
                hopper, _, why = intake.Page.setup(config.parse(text))
                self.assertIsNone(hopper)
                self.assertEqual(why, "Requests aren't switched on for this project yet.")      # (0.160.29) plain words; docs/REQUESTS.md names the parts
        self.assertEqual(intake.Page.setup(config.parse(ASKED))[2], "")

    def test_no_builder_workflow(self):
        shop = Shop(workflow=None)
        with mock.patch("urllib.request.urlopen", Writing(shop)):
            gh, page = review_gate.GitHub(PROJECT, "t"), intake.Page(PROJECT, clock=lambda: NOW)
            said = page.listing(gh, Floor(), config.parse(ASKED), ME)
            self.assertEqual((said["ready"], said["requests"], said["off"]), (False, [], True))
            self.assertEqual(said["why"], "Requests aren't switched on for this project yet.")
            with self.assertRaises(intake.PageRefused):
                page.send(gh, Floor(), config.parse(ASKED), ME, "A title", "")
        self.assertEqual(shop.wrote, [])


class OldBuilders(unittest.TestCase):
    """v0.127.1: the page sends nothing unless the builder the project's workflow calls is new enough, judged by the
    commits the file pins and nothing else in it."""

    def page(self, environ=None, run=None):
        return intake.Page(PROJECT, clock=lambda: NOW, environ={intake.BUILDER_COMMITS: SAFE} if environ is None else environ,
                           run=run or (lambda *a, **k: (_ for _ in ()).throw(AssertionError("git is not asked when the floor is told"))))

    def test_only_pinned_commits_the_floor_is_told_are_new_enough(self):
        page = self.page()
        header = 'name: factory-builder\non:\n  workflow_dispatch:\n'
        cases = {
            "the starter, pinned new": (header + JOBS.format(sha=SAFE, ref=SAFE), True),
            "pinned old": (header + JOBS.format(sha=OLD, ref=OLD), False),
            "the builder new, its checkout old": (header + JOBS.format(sha=SAFE, ref=OLD), False),
            "the checkout new, the builder old": (header + JOBS.format(sha=OLD, ref=SAFE), False),
            "no factory_ref": (header + "jobs:\n  build:\n    uses: openfactoryfloor/factory/.github/workflows/builder-with-pass.yml@" + SAFE + "\n", True),
            "a comment and a version word say new": ("# uses: openfactoryfloor/factory/.github/workflows/builder.yml@" + SAFE + "  v0.127.1\n"
                                                     + header + JOBS.format(sha=OLD, ref=OLD), False),
            "by a tag": (header + JOBS.format(sha="v0.127.0", ref="v0.127.0"), False),
            "by a branch": (header + "jobs:\n  build:\n    uses: openfactoryfloor/factory/.github/workflows/builder.yml@main\n", False),
            "a short commit": (header + JOBS.format(sha=SAFE[:12], ref=SAFE[:12]), False),
            "a second job, old": (header + JOBS.format(sha=SAFE, ref=SAFE) + "  again:\n    uses: openfactoryfloor/factory/.github/workflows/builder.yml@" + OLD + "\n", False),
            "a job of its own steps": (header + JOBS.format(sha=SAFE, ref=SAFE) + "  mine:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n", False),
            "another workflow": (header + "jobs:\n  build:\n    uses: openfactoryfloor/factory/.github/workflows/reviewer.yml@" + SAFE + "\n", False),
            "no jobs": (header, False),
            "not YAML": ("{", False),
        }
        for name, (text, ok) in cases.items():
            with self.subTest(name):
                self.assertEqual(page.new_enough(text), ok)

    def test_a_set_that_is_not_all_commits_trusts_nothing(self):
        for told in (SAFE + ",v0.127.0", SAFE + " main", "yes"):
            with self.subTest(told):
                self.assertFalse(self.page({intake.BUILDER_COMMITS: told}).new_enough(WORKFLOW))
        self.assertTrue(self.page({intake.BUILDER_COMMITS: OLD + ", " + SAFE}).new_enough(WORKFLOW))

    def test_the_list_in_the_floors_table_counts_before_the_setting(self):
        from factory import store
        now, table = [NOW], store.Memory()
        page = intake.Page(PROJECT, clock=lambda: now[0], environ={intake.BUILDER_COMMITS: OLD}, store=table)
        self.assertEqual(page.trusted(), {OLD})                          # none there: the setting
        table.put(intake.COMMITS_ITEM, {"commits": [SAFE, "c" * 40]})
        self.assertEqual(page.trusted(), {OLD})                          # read a moment ago
        now[0] += intake.COMMITS_SECONDS
        self.assertEqual(page.trusted(), {SAFE, "c" * 40})
        now[0] += intake.COMMITS_SECONDS
        with mock.patch.object(table, "get", side_effect=store.Unreachable("no")):
            self.assertEqual(page.trusted(), {SAFE, "c" * 40})           # what it last gave
            self.assertEqual(intake.Page(PROJECT, clock=lambda: NOW, environ={intake.BUILDER_COMMITS: OLD}, store=table).trusted(), {OLD})
        for wrong in ({"commits": [SAFE, "main"]}, {"commits": SAFE}, {"commits": []}, {"commits": [7]}, {}):
            table.put(intake.COMMITS_ITEM, wrong)
            self.assertEqual(intake.Page(PROJECT, environ={intake.BUILDER_COMMITS: OLD}, store=table).trusted(), set(), wrong)      # trusts nothing on a mistake

    def test_a_floor_gives_the_page_the_table_its_copies_share(self):
        from factory import store
        made = app.Projects({PROJECT: "t"})
        self.assertIsNone(made._page(PROJECT).store)                     # run by one person: the setting, or their own copy
        shared = app.Projects({PROJECT: "t"})
        shared.talk_store = store.Memory()
        self.assertIs(shared._page(PROJECT).store, shared.talk_store)

    def test_without_a_set_the_floors_own_copy_says_and_anything_unknown_is_no(self):
        asked = []

        def git(args, **kw):
            asked.append(args)
            import subprocess
            return subprocess.CompletedProcess(args, {SAFE: 0, OLD: 1}.get(args[-1], 128), "", "")
        page = self.page({}, git)
        self.assertTrue(page.new_enough(WORKFLOW))
        self.assertEqual(asked[0][-4:], ["merge-base", "--is-ancestor", intake.FIRST_SAFE, SAFE])
        self.assertEqual(page.refusal(JOBS.format(sha=OLD, ref=OLD)), intake.OUTDATED)              # known, and older: the project's builder
        unknown = JOBS.format(sha="c" * 40, ref="c" * 40)                                             # a commit this copy has never seen
        self.assertEqual(page.refusal(unknown), intake.OUTDATED_OR_UNKNOWN)
        self.assertIn("or this floor, needs updating", intake.OUTDATED_OR_UNKNOWN)
        self.assertEqual(self.page({}, lambda *a, **k: (_ for _ in ()).throw(OSError("no git"))).refusal(WORKFLOW), intake.OUTDATED_OR_UNKNOWN)
        self.assertEqual(self.page({intake.BUILDER_COMMITS: OLD}).refusal(unknown), intake.OUTDATED)     # told a set: never "update the floor"
        self.assertEqual(page.new_enough(WORKFLOW), True)
        self.assertEqual(len([a for a in asked if a[-1] == SAFE]), 1)                       # yes is remembered

    def image_of(self, *line):
        """A floor whose image holds this main line, newest first."""
        import tempfile
        made = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False)
        self.addCleanup(pathlib.Path(made.name).unlink)
        made.write("\n".join(line) + "\n")
        made.close()
        held = mock.patch.object(intake, "MAIN_LINE", pathlib.Path(made.name))
        held.start()
        self.addCleanup(held.stop)

    def test_a_hosted_floors_image_knows_every_version_up_to_its_own_and_is_told_nothing(self):
        newer, mid = "d" * 40, "e" * 40
        self.image_of(SAFE, mid, intake.FIRST_SAFE, OLD)
        page = self.page({})                                                                          # (and git is not asked)
        said = lambda a, b=None: page.refusal(JOBS.format(sha=a, ref=b or a))      # noqa: E731
        for known in (SAFE, mid, intake.FIRST_SAFE):
            self.assertEqual(said(known), "")
        self.assertEqual(said(OLD), intake.OUTDATED)                                                 # before v0.127.0: the project's builder
        self.assertEqual(said(SAFE, OLD), intake.OUTDATED)
        for a, b in ((newer, newer), (SAFE, newer), (newer, OLD)):                                   # one it has never seen: not trusted, and perhaps the floor's fault
            self.assertEqual(said(a, b), intake.OUTDATED_OR_UNKNOWN)
        told = self.page({intake.BUILDER_COMMITS: newer})                                            # the odd case: told of it besides
        self.assertEqual([told.refusal(JOBS.format(sha=c, ref=c)) for c in (newer, SAFE, OLD)], ["", "", intake.OUTDATED])

    def test_told_an_empty_list_a_hosted_floor_trusts_nothing_its_image_included(self):
        from factory import store
        self.image_of(SAFE, intake.FIRST_SAFE)
        table = store.Memory()
        said = lambda: intake.Page(PROJECT, clock=lambda: NOW, environ={}, store=table).refusal(WORKFLOW)      # noqa: E731
        self.assertEqual(said(), "")                                                                  # told nothing at all: the image's line
        for off in ([], [SAFE, "main"], SAFE):                                                        # `--builder-commits none`, or a mistake
            table.put(intake.COMMITS_ITEM, {"commits": off})
            self.assertEqual(said(), intake.OUTDATED, off)
        table.put(intake.COMMITS_ITEM, {"commits": []})
        down = mock.patch.object(table, "get", side_effect=store.Unreachable("no"))
        for never in (False, True):                                                                   # off, and not readable: never taken as "told nothing"
            if never:
                table = store.Memory()                                                                # no item ever: it cannot be told apart, so no
                down = mock.patch.object(table, "get", side_effect=store.Unreachable("no"))
            page = intake.Page(PROJECT, clock=lambda: NOW, environ={intake.BUILDER_COMMITS: SAFE}, store=table)
            with down:
                self.assertEqual([page.refusal(WORKFLOW), page.refusal(WORKFLOW)], [intake.NOT_READ] * 2)
            self.assertEqual(page.refusal(WORKFLOW), "" if never else intake.OUTDATED)                # not remembered: read at the next look
        later = [NOW]
        page = intake.Page(PROJECT, clock=lambda: later[0], environ={}, store=table)
        self.assertEqual(page.refusal(WORKFLOW), "")
        later[0] += intake.COMMITS_SECONDS
        with down:
            self.assertEqual(page.refusal(WORKFLOW), "")                                              # read before: what it last gave
        self.assertEqual(intake.Page(PROJECT, clock=lambda: NOW, environ={}).refusal(WORKFLOW), "")   # no table at all is not one that cannot be read
        table.put(intake.COMMITS_ITEM, {"commits": [OLD]})                                            # told of any: the image's line again, and that one
        self.assertEqual(said(), "")
        self.assertEqual(self.page({intake.BUILDER_COMMITS: "main"}).refusal(WORKFLOW), intake.OUTDATED)

    def test_a_main_line_that_cannot_be_right_is_no_main_line(self):
        for line in ((), (SAFE,), (SAFE, "main", intake.FIRST_SAFE), (SAFE[:12], intake.FIRST_SAFE)):
            with self.subTest(line=line):
                self.image_of(*line)
                self.assertEqual(intake.Page.main_line(), {})
                self.assertEqual(self.page({}, lambda *a, **k: (_ for _ in ()).throw(OSError("no git"))).refusal(WORKFLOW), intake.OUTDATED_OR_UNKNOWN)
        self.assertEqual(intake.Page.main_line(pathlib.Path("/nowhere/at/all")), {})

    def test_only_yes_is_remembered_so_a_git_pull_is_seen_at_once(self):
        answers = {"c" * 40: 128}

        def git(args, **kw):
            import subprocess
            return subprocess.CompletedProcess(args, answers.get(args[-1], 1), "", "")
        page = self.page({}, git)
        newer = JOBS.format(sha="c" * 40, ref="c" * 40)
        self.assertEqual(page.refusal(newer), intake.OUTDATED_OR_UNKNOWN)
        answers["c" * 40] = 0                                                                   # the floor's copy was pulled
        self.assertEqual(page.refusal(newer), "")
        answers["c" * 40] = 1
        self.assertEqual(page.refusal(newer), "")                                               # once yes, yes: a commit's history does not change

    def test_an_old_builder_sends_nothing_and_says_so_in_one_line(self):
        shop = Shop(workflow=WORKFLOW.replace(SAFE, OLD))
        with mock.patch("urllib.request.urlopen", Writing(shop)):
            gh, page = review_gate.GitHub(PROJECT, "t"), self.page()
            said = page.listing(gh, Floor(), config.parse(ASKED), ME)
            self.assertEqual((said["ready"], said["why"], said["requests"]), (False, intake.OUTDATED, []))
            with self.assertRaises(intake.PageRefused) as refused:
                page.send(gh, Floor(), config.parse(ASKED), ME, "A title", "")
            self.assertEqual(str(refused.exception), intake.OUTDATED)
        self.assertEqual(shop.wrote, [])


class YourRequests(unittest.TestCase):
    def setUp(self):
        self.shop = Shop()
        patched = mock.patch("urllib.request.urlopen", Writing(self.shop))
        patched.start()
        self.addCleanup(patched.stop)
        self.gh, self.page = review_gate.GitHub(PROJECT, "t"), intake.Page(PROJECT, clock=lambda: NOW)
        self.page._builder_limit = lambda gh, projects: FREE

    def test_only_the_persons_own_with_where_each_stands(self):
        self.shop.issue(20, "Waiting", ago=600)
        self.shop.issue(21, "Dropped", ago=500, state="closed")
        self.shop.issues[21]["state_reason"] = "not_planned"
        self.shop.issue(22, "Finished", ago=400, state="closed")
        self.shop.issues[22]["state_reason"] = "completed"
        self.shop.issue(23, "Somebody else's", author={"login": "alice", "id": 99})
        self.shop.issue(24, "Plain issue", body="no mark")
        said = self.page.listing(self.gh, Floor(), config.parse(ASKED), ME)
        self.assertEqual([(r["number"], r["status"], r["may_cancel"]) for r in said["requests"]],
                         [(22, "done", False), (21, "cancelled", False), (20, "asked", True)])
        self.assertEqual((said["ready"], said["may"]), (True, True))
        self.assertEqual(said["requests"][2]["url"], "https://github.com/example/shop/issues/20")

    def test_a_list_of_five_asks_github_the_same_few_times_whatever_is_in_it(self):
        for n in range(7):
            self.shop.issue(20 + n, f"Waiting {n}", ago=600 - n)
        wire = Writing(self.shop)
        with mock.patch("urllib.request.urlopen", wire):
            said = self.page.listing(self.gh, Floor(), config.parse(ASKED), ME)
        self.assertEqual(len(said["requests"]), 5)
        self.assertEqual(sorted(u.replace("https://api.github.com/repos/example/shop", "") for u in wire.asked), sorted([
            "", "/contents/.github/workflows/factory-builder.yml", "/issues?creator=alice&state=all&sort=created&direction=desc&per_page=100",
            "/pulls?state=all&sort=created&direction=desc&per_page=100", "/actions/workflows/factory-builder.yml/runs?status=in_progress&per_page=20",
            "/actions/workflows/factory-builder.yml/runs?status=queued&per_page=20", "/collaborators/alice/permission"]))
        self.assertTrue(all(r["status"] == "asked" for r in said["requests"]))

    def test_somebody_who_may_not_write_sees_why_and_may_cancel_nothing(self):
        self.shop.push = False
        self.shop.issue(20, "Waiting")
        said = self.page.listing(self.gh, Floor(), config.parse(ASKED), ME)
        self.assertEqual((said["may"], said["why"], said["requests"][0]["may_cancel"]), (False, intake.NOT_WRITER, False))

    def test_cancel_only_ones_own_and_only_while_one_may_write(self):
        self.shop.issue(20, "Mine")
        self.shop.issue(23, "Theirs", author={"login": "bob", "id": 99})
        with self.assertRaises(intake.PageRefused):
            self.page.cancel(self.gh, config.parse(ASKED), ME, 23)
        self.assertEqual(self.shop.wrote, [])
        self.shop.push = False
        with self.assertRaises(intake.PageRefused):
            self.page.cancel(self.gh, config.parse(ASKED), ME, 20)
        self.assertEqual(self.shop.wrote, [])
        self.shop.push = True
        said = self.page.cancel(self.gh, config.parse(ASKED), ME, 20)
        self.assertEqual(said["status"], "cancelled")
        self.assertEqual((self.shop.issues[20]["state"], self.shop.issues[20]["state_reason"]), ("closed", "not_planned"))
        self.assertNotIn("factory-go", hoppers._labels(self.shop.issues[20]))


class BuiltWords(unittest.TestCase):
    """v0.127.3: once a pull request is built for a request, where that change stands, from what the status report
    already reads of it (no more calls): its status stays "being built" (the key door's interface), and `stage` says."""

    def stage(self, change, body="", tested=True):
        page = intake.Page(PROJECT, clock=lambda: NOW)
        cfg = {"raw": {"intake": [{"uses": "checks"}] if tested else []}}
        return page._stage({"draft": False, **change}, {"body": body}, cfg)

    def test_each_stage_in_plain_words(self):
        self.assertEqual(self.stage({"stands": "waiting", "tests": None}), ("checking", "a pull request has been built for it, and its tests and review are under way"))
        self.assertEqual(self.stage({"stands": "quiet", "tests": "passed"})[0], "checking")
        self.assertEqual(self.stage({"stands": "ready", "tests": None})[0], "checking")                    # its tests not in yet
        self.assertEqual(self.stage({"stands": "ready", "tests": "passed"}), ("ready", "it passed its tests and its review: it waits for a person to merge it"))
        self.assertEqual(self.stage({"stands": "ready", "tests": None}, tested=False), ("ready", "it passed its review: it waits for a person to merge it"))
        self.assertEqual(self.stage({"stands": "ready", "tests": "passed", "draft": True})[0], "checking")
        self.assertEqual(self.stage({"stands": "ready", "tests": "passed"}, body="x\n" + hoppers.DOOR_RECORD.format(how="itself"))[1],
                         "it passed its tests and its review, and merges by itself")
        self.assertEqual(self.stage({"stands": "sent_back", "tests": "passed"}), ("revising", "it was sent back, and the builder is making a new version"))
        self.assertEqual(self.stage({"stands": "ready", "tests": "failed"}), ("revising", "its tests failed, and the builder is making a new version"))
        self.assertEqual(self.stage({"stands": "person", "tests": "passed"}), ("person", "its review needs a person to look at it"))
        self.assertEqual(self.stage({"stands": "error", "tests": None})[0], "person")

    def listed(self, mergeable=True, state="clean", runs=()):
        shop = Shop()
        shop.issue(20, "Built", ago=600)
        pr = {"number": 61, "state": "open", "merged_at": None, "draft": False, "body": "", "labels": [], "created_at": stamp(300),
              "head": {"ref": "factory/item-20", "sha": "c" * 40, "repo": {"full_name": PROJECT}}}

        def get(path, real=shop.get):
            if path == "pulls?state=all&sort=created&direction=desc&per_page=100":
                return [pr]
            if path == "pulls/61":
                if mergeable == "unreadable":
                    raise httperror.HTTPError(path, 404, "Not Found", {}, io.BytesIO(b""))
                return {**pr, "mergeable": mergeable, "mergeable_state": state}
            if path.startswith("actions/workflows/factory-builder.yml/runs?status=in_progress"):
                return {"workflow_runs": [{"display_title": t} for t in runs]}
            return real(path)
        shop.get = get
        wire = Writing(shop)
        with mock.patch("urllib.request.urlopen", wire):
            gh, page = review_gate.GitHub(PROJECT, "t"), intake.Page(PROJECT, clock=lambda: NOW)
            page._builder_limit = lambda gh, projects: FREE
            page._change = lambda gh, projects, opened: {"number": 61, "item": 20, "stands": "ready", "tests": "passed", "draft": False, "labels": [], "sent_back": 0,
                                                         "since": stamp(60), "last": stamp(60), "versions": 1}      # (what events.export and status.as_open read)
            said = page.listing(gh, Floor(), config.parse(ASKED), ME)
        return said["requests"][0], wire

    def test_ready_to_merge_only_when_github_says_it_can_be_merged(self):
        one, wire = self.listed()
        self.assertEqual((one["status"], one["stage"], one["pr"], one["may_cancel"]), ("being built", "ready", 61, True))
        self.assertEqual(one["why"], "it passed its tests and its review: it waits for a person to merge it")
        # The seven of a list of five, but who may write (a built change asks no start rule), and one read of the one
        # pull request that has passed, to ask whether it can be merged. Its history (events.export) is read as before.
        self.assertEqual(len(wire.asked), 7)
        self.assertIn("https://api.github.com/repos/example/shop/pulls/61", wire.asked)

    def test_a_change_that_clashes_does_not_fit_and_a_person_brings_it_up_to_date(self):
        words = "it clashes with what was merged since: a person brings it up to date (GitHub's Update branch or Resolve conflicts on the pull request)"
        for runs in ((), ("build item 21", "build the next item")):
            with self.subTest(runs=runs):
                one, _ = self.listed(mergeable=False, state="dirty", runs=runs)
                self.assertEqual((one["stage"], one["why"], one["pr_url"]), ("conflicts", words, "https://github.com/example/shop/pull/61"))
        one, _ = self.listed(mergeable=False, state="dirty", runs=("build item 20",))      # v0.129.0: a run named for it rebuilds it
        self.assertEqual(one["why"], "it clashes with what was merged since: the builder is rebuilding it on the latest code")

    def test_what_github_says_or_cannot_say_about_merging(self):
        one, _ = self.listed(mergeable=None, state="unknown")
        self.assertEqual((one["stage"], one["why"]), ("checking", "it passed, and GitHub is still working out whether it can be merged"))
        one, _ = self.listed(mergeable=False, state="blocked")
        self.assertEqual((one["stage"], one["why"]), ("person", "it passed, but GitHub says it cannot be merged as it stands: a person looks at it on the pull request"))
        one, _ = self.listed(mergeable="unreadable")
        self.assertEqual((one["stage"], one["why"]), ("checking", "it passed; whether it can be merged could not be read just now"))


class TheResultWithoutGitHub(unittest.TestCase):
    """v0.130.0: each request's row says what was built and what the review said, and a person finishes the job from the
    page (Accept, Send it back, Take it out of the bin), with nothing on GitHub needed."""

    def test_what_was_built_is_read_from_the_builders_own_places(self):
        from factory import builder
        body = builder.describe({"item": 20, "summary": ["Added a refund line.", "Changed `total`."], "untested": "The tests were not run."}, "alice")
        self.assertEqual(intake.built_words(body), {"did": ["Added a refund line.", "Changed 'total'."], "unchecked": "The tests were not run."})
        self.assertEqual(intake.built_words("What it says it did (its own words):\nplain words, not quoted\n> `x`"), {"did": [], "unchecked": ""})
        self.assertEqual(intake.built_words(None), {"did": [], "unchecked": ""})

    def test_the_reviews_verdict_in_its_own_words(self):
        from factory import events, status
        page = intake.Page(PROJECT, clock=lambda: NOW)
        pr = {"number": 61, "state": "open", "draft": False, "body": "", "labels": [], "created_at": stamp(300), "head": {"ref": "factory/item-20", "sha": "c" * 40,
                                                                                                                        "repo": {"full_name": PROJECT}}}
        own = [{"change": {"commit": "c" * 40}, "station": "qa", "type": "station.finished", "outcome": "pass", "time": stamp(60),
                "evidence": "https://github.com/example/shop/pull/61#issuecomment-555"}]

        class Comments:
            def get(self, path):
                assert path == "issues/comments/555", path
                return {"body": "<!-- independent-review -->\n**In short**\n- It adds the refund line and its test.\n- Nothing else changes.\n"}
        with mock.patch.object(events, "export", lambda *a, **k: own):
            found = page._change(Comments(), Floor(), pr)
        self.assertEqual(found["review"], {"verdict": "passed", "said": ["It adds the refund line and its test.", "Nothing else changes."]})
        self.assertEqual(status.stand(pr, own)[0], "ready")

    def test_the_row_carries_what_the_page_needs_to_finish_the_job(self):
        from factory import builder
        shop = Shop()
        shop.issue(20, "Built", ago=600)
        pr = {"number": 61, "state": "open", "merged_at": None, "draft": False, "labels": [], "created_at": stamp(300),
              "body": builder.describe({"item": 20, "summary": ["Added it."], "untested": "Nothing run."}, "alice"),
              "head": {"ref": "factory/item-20", "sha": "c" * 40, "repo": {"full_name": PROJECT}}}

        def get(path, real=shop.get):
            if path == "pulls?state=all&sort=created&direction=desc&per_page=100":
                return [pr]
            if path == "pulls/61":
                return {**pr, "mergeable": True, "mergeable_state": "clean"}
            return real(path)
        shop.get = get
        wire = Writing(shop)
        with mock.patch("urllib.request.urlopen", wire):
            gh, page = review_gate.GitHub(PROJECT, "t"), intake.Page(PROJECT, clock=lambda: NOW)
            page._builder_limit = lambda gh, projects: FREE
            page._change = lambda gh, projects, opened: {"number": 61, "item": 20, "stands": "ready", "tests": "passed", "draft": False, "labels": [], "sent_back": 0,
                                                         "since": stamp(60), "last": stamp(60), "versions": 1, "review": {"verdict": "passed", "said": ["Fine."]}}
            said = page.listing(gh, Floor(), config.parse(ASKED), ME)
        one = said["requests"][0]
        self.assertEqual((one["built"], one["review"], one["head"], said["branch"]), ({"did": ["Added it."], "unchecked": "Nothing run."}, {"verdict": "passed", "said": ["Fine."]}, "c" * 40, "main"))
        self.assertEqual(len(wire.asked), 7)          # what was built comes from the pull request already read; the review's words from its history (stood in for here)

    def deciding_floor(self, head="c" * 40, mergeable=True, stands="ready", base="main", later=None):
        """The floor, its made-up GitHub (one request of alice's, #20, with its built change #61 at `head`), and the
        wire. The floor's own reading of the whole project is never asked for: it may be stale, or from before #61."""
        shop = Shop()
        shop.issue(20, "Mine")
        shop.issue(23, "Theirs", author={"login": "bob", "id": 99})
        pr = {"number": 61, "state": "open", "merged_at": None, "draft": False, "labels": [], "body": "", "user": {"login": "github-actions[bot]"},
              "head": {"ref": "factory/item-20", "sha": head, "repo": {"full_name": PROJECT}}, "mergeable": mergeable, "mergeable_state": "clean",
              "base": {"ref": base}}
        real_get, real_write = shop.get, shop.write
        reads = []

        def get(path):
            if path == "pulls?state=all&head=example:factory/item-20&per_page=20":
                return [pr]
            if path == "pulls/61":
                reads.append(path)
                return {**pr, **(later or {})} if later and len(reads) > 1 else dict(pr)    # what GitHub says when asked again
            return real_get(path)

        def write(method, path, body):
            if (method, path) == ("PUT", "pulls/61/merge"):
                shop.wrote.append((method, path, body))
                return {"merged": True}
            if (method, path) == ("POST", "issues/61/comments"):
                shop.wrote.append((method, path, body))
                return {"id": 1}
            return real_write(method, path, body)
        shop.get, shop.write = get, write
        wire = Writing(shop)
        floor = app.Projects({PROJECT: "t"}, hub=lambda name, token: review_gate.GitHub(name, token), whoami=lambda: ME, deciding=True,
                             histories=lambda name: type("H", (), {"note": lambda self, step: None, "save": lambda self: None, "asked_ago": lambda self, *a, **k: None})(),
                             opener=wire)
        floor._report = lambda project: (_ for _ in ()).throw(AssertionError("the floor's reading of the whole project is not what is decided on"))
        floor._page(PROJECT).sleep = lambda seconds: None
        floor._page(PROJECT)._change = lambda gh, projects, opened, merging=False: {"number": 61, "item": 20, "stands": stands, "tests": "passed", "draft": False, "labels": [],
                                                                     "sent_back": 0, "since": stamp(60), "last": stamp(60), "versions": 1, "review_skipped": False}
        return floor, shop, wire

    def test_accept_reads_the_change_as_a_merge_and_sending_it_back_does_not(self):
        floor, shop, wire = self.deciding_floor()
        page, seen = floor._page(PROJECT), []
        real = page._change
        page._change = lambda gh, projects, opened, merging=False: seen.append(merging) or real(gh, projects, opened, merging)
        with mock.patch("urllib.request.urlopen", wire):
            floor._fresh(PROJECT, 20, "c" * 40, True)
            floor._fresh(PROJECT, 20, "c" * 40, False)
        self.assertEqual(seen, [True, False])

    def test_accept_merges_exactly_the_head_shown_whatever_the_floors_reading_says(self):
        floor, shop, wire = self.deciding_floor()
        with mock.patch("urllib.request.urlopen", wire):
            said = floor.accept_request(PROJECT, 20, "c" * 40)
        self.assertEqual((said["did"], said["head"], said["said"]), ("merge", "c" * 40, "Merged. It is done."))
        self.assertEqual([w for w in shop.wrote if w[0] == "PUT"], [("PUT", "pulls/61/merge", {"sha": "c" * 40, "merge_method": "merge"})])

    def test_a_newer_head_than_the_one_shown_is_refused(self):
        floor, shop, wire = self.deciding_floor(head="d" * 40)
        with mock.patch("urllib.request.urlopen", wire), self.assertRaises(decide.Refused) as said:
            floor.accept_request(PROJECT, 20, "c" * 40)
        self.assertEqual(str(said.exception), intake.NEWER)
        self.assertEqual([w for w in shop.wrote if w[0] == "PUT"], [])
        for head in (None, "", "c" * 39, "C" * 40):
            with self.subTest(head=head), mock.patch("urllib.request.urlopen", wire), self.assertRaises(decide.Refused):
                floor.accept_request(PROJECT, 20, head)

    def test_accept_only_what_is_ready_and_only_ones_own(self):
        for floor, shop, wire, number in ((*self.deciding_floor(stands="waiting"), 20), (*self.deciding_floor(mergeable=None), 20), (*self.deciding_floor(), 23)):
            with self.subTest(number=number), mock.patch("urllib.request.urlopen", wire), self.assertRaises(decide.Refused):
                floor.accept_request(PROJECT, number, "c" * 40)
            self.assertEqual([w for w in shop.wrote if w[0] == "PUT"], [])

    def test_a_change_retargeted_to_another_branch_is_not_decided_from_here(self):
        for go in ("accept", "send back"):
            floor, shop, wire = self.deciding_floor(base="release")
            with self.subTest(go), mock.patch("urllib.request.urlopen", wire), self.assertRaises(decide.Refused) as said:
                floor.accept_request(PROJECT, 20, "c" * 40) if go == "accept" else floor.send_back_request(PROJECT, 20, "Words.", "c" * 40)
            self.assertIn("not into this project's main branch", str(said.exception))
            self.assertEqual([w for w in shop.wrote if w[0] == "PUT" or w[1].endswith("/comments")], [])

    def test_read_again_inside_the_lock_when_another_decision_had_its_turn_in_between(self):
        floor, shop, wire = self.deciding_floor()
        made, real = [], floor._fresh

        def fresh(*a):
            made.append(a)
            found = real(*a)
            if len(made) == 1:
                floor.turns[0] += 1                          # somebody else's decision lands in the gap
            return found
        floor._fresh = fresh
        with mock.patch("urllib.request.urlopen", wire):
            floor.accept_request(PROJECT, 20, "c" * 40)
        self.assertEqual(len(made), 2)                       # read again, inside the lock
        floor, shop, wire = self.deciding_floor(later={"head": {"ref": "factory/item-20", "sha": "d" * 40, "repo": {"full_name": PROJECT}}})
        made, real = [], floor._fresh
        floor._fresh = fresh
        with mock.patch("urllib.request.urlopen", wire), self.assertRaises(decide.Refused) as said:
            floor.accept_request(PROJECT, 20, "c" * 40)      # meanwhile a newer version: refused on the second reading
        self.assertEqual(str(said.exception), intake.NEWER)
        self.assertEqual([w for w in shop.wrote if w[0] == "PUT"], [])
        floor, shop, wire = self.deciding_floor()
        with mock.patch("urllib.request.urlopen", wire):
            floor.accept_request(PROJECT, 20, "c" * 40)      # nobody's turn in between: read once
        self.assertEqual(sum(1 for u in wire.asked if u.endswith("/pulls/61")), 1)

    def test_not_yet_worked_out_is_asked_once_more_within_the_same_press(self):
        floor, shop, wire = self.deciding_floor(mergeable=None, later={"mergeable": True})
        with mock.patch("urllib.request.urlopen", wire):
            said = floor.accept_request(PROJECT, 20, "c" * 40)
        self.assertEqual(said["head"], "c" * 40)
        floor, shop, wire = self.deciding_floor(mergeable=None, later={"mergeable": None})
        with mock.patch("urllib.request.urlopen", wire), self.assertRaises(decide.Refused):
            floor.accept_request(PROJECT, 20, "c" * 40)

    def test_send_it_back_on_the_change_read_afresh_then_the_builder_by_name(self):
        floor, shop, wire = self.deciding_floor()
        with mock.patch("urllib.request.urlopen", wire):
            said = floor.send_back_request(PROJECT, 20, "Please also round the total.", "c" * 40)
            self.assertEqual((said["did"], said["said"]), ("send-back", "Sent back with your words. The builder has started on a new version."))
            ((_, path, body),) = [w for w in shop.wrote if w[1] == "issues/61/comments"]
            self.assertTrue(body["body"].startswith(f"<!-- independent-review sha={'c' * 40} verdict=findings -->"))
            self.assertIn("- Please also round the total.", body["body"])
            self.assertEqual(shop.dispatched, [{"ref": "main", "inputs": {"item": "20"}}])
        floor, shop, wire = self.deciding_floor(head="d" * 40)
        with mock.patch("urllib.request.urlopen", wire), self.assertRaises(decide.Refused):
            floor.send_back_request(PROJECT, 20, "Words.", "c" * 40)
        floor, shop, wire = self.deciding_floor()
        with mock.patch("urllib.request.urlopen", wire):
            for number in (23, 24):
                shop.issue(24, "Nothing built")
                with self.subTest(number=number), self.assertRaises(decide.Refused):
                    floor.send_back_request(PROJECT, number, "Not mine, or nothing built.", "c" * 40)
        self.assertEqual([w for w in shop.wrote if w[1].endswith("/comments")], [])

    def test_a_person_must_act_only_where_nothing_else_will(self):
        shop = Shop()
        pr = {"number": 61, "state": "open", "merged_at": None, "draft": False, "body": "", "labels": [], "created_at": stamp(300),
              "head": {"ref": "factory/item-20", "sha": "c" * 40, "repo": {"full_name": PROJECT}}}
        page = intake.Page(PROJECT, clock=lambda: NOW)
        page._building = lambda gh, number: ""

        class Asked:
            def __init__(self, n):
                self.n = n

            def get(self, path):
                return {**pr, "mergeable": False, "mergeable_state": "dirty"}

            def pages(self, path, limit):
                from factory import builder
                return [{"body": builder.REBUILD_ASKED.format(sha="d" * 40, versions=1), "user": {"login": "github-actions[bot]", "type": "Bot"}}] * self.n
        self.assertEqual(page._mergeable(Asked(2), pr, 20, "x"), ("conflicts", "it still clashes with what was merged since, after two rebuilds: resolve its conflicts on GitHub, or cancel it"))
        self.assertIn("a person brings it up to date", page._mergeable(Asked(1), pr, 20, "x")[1])
        self.assertIsNotNone(shop)


class WhoseAndWhetherItStarts(unittest.TestCase):
    """The two rules the page leans on, in hoppers: whose request it is, and that the go-ahead holds only while its opener may write."""

    def door(self, *lines, login="alice"):
        return {"number": 3, "user": {"login": login}, "body": "\n".join([hoppers.DOOR, *lines, "words"]), "labels": [{"name": "factory-go"}]}

    def test_whose(self):
        person = hoppers.KIND_LINE.format(kind="person")
        self.assertEqual(hoppers.requester(self.door(person)), "alice")
        self.assertEqual(hoppers.requester(self.door(person, hoppers.KEY_LINE.format(key="a" * 16))), "alice#" + "a" * 16)
        self.assertEqual(hoppers.requester(self.door(person, person)), "alice#door")
        self.assertEqual(hoppers.requester(self.door(hoppers.KIND_LINE.format(kind="own"))), "alice#door")
        self.assertEqual(hoppers.requester_words("alice"), "requests opened by alice")

    def test_the_go_ahead_counts_only_while_somebody_who_may_write_stands_behind_it(self):
        """Mark or no mark, and whatever the merges line says: a former writer's own go-ahead does not start it; one
        somebody else who may write put on does; the factory's own issues as before."""
        hopper, builder = {"id": "requests", "label": "request", "pick_up": "agent"}, {"go": "factory-go"}
        person = hoppers.KIND_LINE.format(kind="person")
        forms = {"as sent": self.door(person, hoppers.MERGES_PERSON), "the mark deleted": {**self.door(), "body": "words, rewritten"},
                 "the line changed": self.door(person, hoppers.MERGES_ITSELF)}
        writes = lambda login: login == "bob"                    # noqa: E731  alice has lost the right to write; bob has it
        for name, issue in forms.items():
            with self.subTest(name):
                self.assertEqual(hoppers.may_start(issue, hopper, builder, lambda login: True), (True, "a person gave it the go-ahead"))
                start, why = hoppers.may_start(issue, hopper, builder, writes, gave=lambda n, label: "alice")
                self.assertFalse(start)
                self.assertIn("may not write", why)
                self.assertFalse(hoppers.may_start(issue, hopper, builder, writes)[0])                       # who gave it not known: it waits
                self.assertFalse(hoppers.may_start(issue, hopper, builder, writes, gave=lambda n, label: "carol")[0])     # carol may not write
                self.assertTrue(hoppers.may_start(issue, hopper, builder, writes, gave=lambda n, label: "bob")[0])        # a writer gave it
        bot = {**forms["as sent"], "user": {"login": "github-actions[bot]", "type": "Bot"}}
        self.assertTrue(hoppers.may_start(bot, hopper, builder, lambda login: False)[0])

    def test_who_gave_it_is_read_from_the_issues_own_events_the_last_time_it_was_put_on(self):
        class Events:
            def __init__(self, events):
                self.events, self.asked = events, []

            def pages(self, path, limit):
                self.asked.append(path)
                if isinstance(self.events, Exception):
                    raise self.events
                return self.events
        put = lambda who, name="factory-go", event="labeled": {"event": event, "label": {"name": name}, "actor": {"login": who}}      # noqa: E731
        gh = Events([put("bob"), put("alice", "other"), put("alice", "factory-go", "unlabeled"), put("alice", "Factory-Go")])
        self.assertEqual(hoppers.label_giver(gh)(3, "factory-go"), "alice")
        self.assertEqual(gh.asked, ["issues/3/events"])
        self.assertIsNone(hoppers.label_giver(Events([put("bob", "other")]))(3, "factory-go"))
        self.assertIsNone(hoppers.label_giver(Events(OSError("down")))(3, "factory-go"))
        self.assertIsNone(hoppers.label_giver(Events([put("not a login!")]))(3, "factory-go"))
        full = [put("mallory", "other")] * (hoppers.EVENTS_READ - 1) + [put("bob")]
        self.assertIsNone(hoppers.label_giver(Events(full))(3, "factory-go"))          # read to the end of what is read: the newest may be past it, so it holds
        self.assertEqual(hoppers.label_giver(Events(full[1:]))(3, "factory-go"), "bob")

    def test_a_former_writers_change_is_not_built_again_after_a_send_back(self):
        from factory import builder as building
        import test_builder as tb
        for giver, revised in (("alice", False), ("bob", True)):
            with self.subTest(giver=giver):
                shop = tb.Again(tb.built_pr(), failed=["tests"])
                shop.open_issues = [{**tb.BUG, "user": {"login": "mallory", "type": "User"}, "labels": [{"name": "bug"}, {"name": "factory-go"}]}]
                gets = shop.get
                shop.get = lambda path, gets=gets: {"permission": "write" if path.split("/")[1] == "bob" else "read"} if path.startswith("collaborators/") else gets(path)
                pages = shop.pages
                shop.pages = lambda path, limit, pages=pages, giver=giver: [{"event": "labeled", "label": {"name": "factory-go"}, "actor": {"login": giver}}] \
                    if path == "issues/3/events" else pages(path, limit)
                found = building.revisable(shop, tb.CFG, tb.built_pr())
                self.assertEqual(found is not None, revised)


# ── the routes ──────────────────────────────────────────────────────────────────────────────────────────────────────
class Person:
    """A signed-in person's Projects, as the routes see it: what was asked of it."""

    def __init__(self):
        self.asked = []

    def send_request(self, name, asked):
        self.asked.append(("send", name, asked))
        return {"said": "Sent. The builder has started on it.", "started": True, "number": 100}

    def cancel_request(self, name, number):
        self.asked.append(("cancel", name, number))
        return {"status": "cancelled"}

    def my_requests(self, name):
        self.asked.append(("mine", name))
        return {"ready": True, "requests": []}


class SignedIn:
    """Sign-ins as the handler sees them: the cookie `good` is somebody's."""

    one_click, let_in = False, ""

    def __init__(self, person):
        self.person = person

    def projects_for(self, sid):
        return self.person if sid == "good" else None


class Routes(unittest.TestCase):
    def setUp(self):
        self.person = Person()
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.handler(None, b"<p>the page</p>", SignedIn(self.person), app.Site()))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.port = server.server_address[1]
        self.own = {"Host": f"127.0.0.1:{self.port}", "Origin": f"http://127.0.0.1:{self.port}", "X-Factory": "decide",
                    "Content-Type": "application/json", "Cookie": "factory_session=good"}

    def ask(self, method, path, headers, body=b""):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body if method == "POST" else None, headers=headers)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read() or b"null")
        finally:
            conn.close()

    def test_each_route_refuses_without_each_check(self):
        sent = json.dumps({"title": "A title", "body": "x" * 9000}).encode()       # larger than the deciding routes take
        for path in (f"/api/v1/projects/{PROJECT}/my-requests", f"/api/v1/projects/{PROJECT}/my-requests/31/cancel", f"/api/v1/projects/{PROJECT}/my-requests/31/send-back",
                     f"/api/v1/projects/{PROJECT}/my-requests/31/accept", f"/api/v1/projects/{PROJECT}/my-requests/31/talk",
                     f"/api/v1/projects/{PROJECT}/my-requests/31/go"):
            for missing, code in (("Origin", 403), ("X-Factory", 403), ("Content-Type", 403), ("Cookie", 401)):
                with self.subTest(path=path, without=missing):
                    self.assertEqual(self.ask("POST", path, {k: v for k, v in self.own.items() if k != missing}, sent)[0], code)
            for wrong, value in (("Origin", "https://evil.example"), ("Origin", f"https://127.0.0.1:{self.port}"), ("Host", "evil.example"),
                                 ("Content-Type", "text/plain"), ("X-Factory", "look"), ("Cookie", "factory_session=bad")):
                with self.subTest(path=path, wrong=wrong):
                    self.assertIn(self.ask("POST", path, {**self.own, wrong: value}, sent)[0], (401, 403))
        self.assertEqual(self.person.asked, [])                                     # nothing reached the person's Projects

    def test_past_the_checks_a_whole_brief_is_read(self):
        brief = "line\n" * 7000
        code, said = self.ask("POST", f"/api/v1/projects/{PROJECT}/my-requests", self.own, json.dumps({"title": "A title", "body": brief}).encode())
        self.assertEqual((code, said["started"]), (200, True))
        self.assertEqual(self.person.asked, [("send", PROJECT, {"title": "A title", "body": brief})])
        self.assertEqual(self.ask("POST", f"/api/v1/projects/{PROJECT}/my-requests/31/cancel", self.own, b"{}"), (200, {"status": "cancelled"}))
        self.assertEqual(self.person.asked[-1], ("cancel", PROJECT, 31))

    def test_a_body_larger_than_the_doors_is_refused_before_it_is_read(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.putrequest("POST", f"/api/v1/projects/{PROJECT}/my-requests", skip_host=True)
            for k, v in {**self.own, "Content-Length": str(intake.LARGEST + 1)}.items():
                conn.putheader(k, v)
            conn.endheaders()
            resp = conn.getresponse()
            self.assertEqual(resp.status, 413)
            resp.read()
        finally:
            conn.close()
        self.assertEqual(self.person.asked, [])

    def test_the_reading_is_a_get_behind_the_sign_in(self):
        path = f"/api/v1/projects/{PROJECT}/my-requests"
        self.assertEqual(self.ask("GET", path, {"Host": self.own["Host"]})[0], 401)
        self.assertEqual(self.ask("GET", f"/api/v1/projects/{PROJECT}/my-requests/31/talk?turn=0&at=0", {"Host": self.own["Host"]})[0], 401)
        self.assertEqual(self.ask("GET", path, {"Host": self.own["Host"], "Cookie": "factory_session=good"}), (200, {"ready": True, "requests": []}))

    def test_the_pages_paths_are_never_the_key_doors_and_the_key_doors_are_never_the_pages(self):
        for path in (f"/api/v1/projects/{PROJECT}/my-requests", f"/api/v1/projects/{PROJECT}/my-requests/31/cancel", f"/api/v1/projects/{PROJECT}/my-requests/31/send-back",
                     f"/api/v1/projects/{PROJECT}/my-requests/31/accept"):
            self.assertIsNone(app.REQUESTS.fullmatch(path))
            self.assertIsNone(app.JOB.fullmatch(path))
            self.assertTrue(app.ASKS.fullmatch(path))
        for path in (f"/api/v1/projects/{PROJECT}/requests", f"/api/v1/projects/{PROJECT}/requests/31/cancel", f"/api/v1/projects/{PROJECT}/my-requests/31",
                     f"/api/v1/projects/{PROJECT}/my-requests/0/cancel"):
            self.assertIsNone(app.ASKS.fullmatch(path), path)


class Connections(unittest.TestCase):
    """(0.160.39) Through the real client, against a server on this machine: what the tests above stand in for."""

    def listings(self, people, threads):
        """(the connections opened by each of `people`'s listings, how many are open after them all). In turn: each in a
        thread of its own, as a server answers, or all in one, as a serverless copy does."""
        shop, held, opened = Shop(), set(), []
        for number in range(31, 36):
            shop.issue(number)

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):                            # noqa: N802
                said = shop.get(self.path.removeprefix(f"/repos/{PROJECT}").removeprefix("/"))
                said = said if isinstance(said, bytes) else json.dumps(said).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(said)))
                self.end_headers()
                self.wfile.write(said)

            def log_message(self, *args):
                pass

        class Counted(http.client.HTTPConnection):
            def connect(self):
                super().connect()
                opened[-1] += 1
                held.add(self)

            def close(self):
                super().close()
                held.discard(self)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        floors = []                                      # (kept, as a floor keeps them: nothing is closed by being forgotten)
        with mock.patch.object(review_gate, "API", f"http://127.0.0.1:{server.server_address[1]}"), mock.patch.object(http.client, "HTTPConnection", Counted):
            for n in range(people):
                floor = app.Projects({PROJECT: "t"}, hub=lambda name, token: kept.KeptHub(name, token, kept.Store(), opener=app.Renewing(kept.Keepalive(), None)),
                                     whoami=lambda: ME, deciding=True, histories=lambda name: History())
                floor._page(PROJECT)._builder_limit = lambda gh, projects: FREE
                floor._page(PROJECT)._writes = lambda gh: lambda login: True
                floors.append(floor)
                opened.append(0)
                said = []
                if threads:
                    one = threading.Thread(target=lambda: said.append(floor.my_requests(PROJECT)))
                    one.start()
                    one.join(30)
                else:
                    kept.thawed()
                    said.append(floor.my_requests(PROJECT))
                self.assertEqual([r["status"] for r in said[0]["requests"]], ["asked"] * 5)
            return opened, len(held)

    def test_many_people_listing_in_turn_leave_no_connection_open(self):
        for threads in (True, False):
            with self.subTest(threads=threads):
                opened, left = self.listings(50, threads)
                self.assertEqual(left, 0)
                self.assertLessEqual(max(opened), 9)     # (the eight threads' and its own, at the very most: never one a question)
                self.assertLess(sum(opened), 50 * 6)


class ThroughTheApp(unittest.TestCase):
    """The floor's own Projects, end to end over the wire: deciding must be allowed, and the person known by number."""

    def floor(self, deciding=True, who=ME):
        return app.Projects({PROJECT: "t"}, hub=lambda name, token: review_gate.GitHub(name, token), whoami=lambda: who, deciding=deciding,
                            histories=lambda name: History())

    def test_a_floor_that_only_looks_sends_nothing(self):
        shop = Shop()
        with mock.patch("urllib.request.urlopen", Writing(shop)):
            looking = self.floor(deciding=False)
            self.assertFalse(looking.my_requests(PROJECT)["ready"])
            with self.assertRaises(decide.Refused):
                looking.send_request(PROJECT, {"title": "A title"})
            with self.assertRaises(app.CannotAnswer):
                self.floor(who={"login": "alice", "name": None}).send_request(PROJECT, {"title": "A title"})
        self.assertEqual(shop.wrote, [])

    def test_the_list_asks_its_opening_questions_side_by_side(self):
        shop, together = Shop(), threading.Barrier(4)
        shop.issue(31)
        asked = Writing(shop)

        def four(req, timeout=None):                     # none of the first four is answered until all four are asked
            path = asked.path(req)
            if path in ("", "contents/factory.yml", "contents/.github/workflows/factory-builder.yml") or path.startswith("issues?"):
                together.wait(20)
            return asked(req, timeout)
        with mock.patch("urllib.request.urlopen", four):
            floor = self.floor()
            floor._page(PROJECT)._builder_limit = lambda gh, projects: FREE
            floor._page(PROJECT)._writes = lambda gh: lambda login: True
            self.assertEqual([(r["number"], r["status"]) for r in floor.my_requests(PROJECT)["requests"]], [(31, "asked")])

    def test_only_an_admin_changes_how_many_may_be_in_operation(self):
        shop, where = Shop(), f"/api/v1/projects/{PROJECT}/requests-most"
        get, rights = shop.get, {"push": True}
        shop.get = lambda path: {**get(path), "id": 9, "permissions": rights} if path == "" else get(path)
        with mock.patch("urllib.request.urlopen", Writing(shop)):
            floor = self.floor()
            floor.talk_store = store.Memory()
            self.assertEqual(floor.requests_most(PROJECT), 5)
            self.assertEqual(app.act(floor, where, {}, b'{"most": 9}')[0], 409)
            rights["admin"] = True
            for wrong in (b'{"most": 0}', b'{"most": 51}', b'{"most": "9"}', b'{"most": true}', b"{}"):
                self.assertEqual(app.act(floor, where, {}, wrong)[0], 409, wrong)
            self.assertEqual(floor.requests_most(PROJECT), 5)
            self.assertEqual(app.act(floor, where, {}, b'{"most": 9}'), (200, {"most": 9}))
            self.assertEqual((floor.requests_most(PROJECT), floor.my_requests(PROJECT)["most"]), (9, 9))
            looking = self.floor(deciding=False)
            looking.talk_store = floor.talk_store
            self.assertEqual(app.act(looking, where, {}, b'{"most": 3}')[0], 409)
        self.assertEqual(shop.wrote, [])

    def test_a_send_through_the_floor(self):
        shop = Shop()
        with mock.patch("urllib.request.urlopen", Writing(shop)):
            floor = self.floor()
            floor._page(PROJECT)._builder_limit = lambda gh, projects: FREE
            said = floor.send_request(PROJECT, {"title": "A title", "body": "Do it."})
            self.assertEqual((said["started"], shop.dispatched), (True, [{"ref": "main", "inputs": {"item": "100"}}]))
            self.assertEqual([r["number"] for r in floor.my_requests(PROJECT)["requests"]], [100])
            self.assertEqual(floor.cancel_request(PROJECT, 100)["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
