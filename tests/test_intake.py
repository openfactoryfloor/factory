"""The request door (factory/intake.py): its key, its checks, the one issue it opens, and the rule its mark keeps.
Offline: GitHub is made up, and the one server is on this machine. Every key here is made up by the tests."""
import contextlib
import datetime
import http.client
import http.server
import io
import json
import pathlib
import tempfile
import threading
import unittest
import urllib.error
from unittest import mock

from factory import app, config, hoppers, intake, keep
import made_up_http as httperror
from test_hoppers import RULED

PROJECT = "example-org/web-app"


class Hub:
    """GitHub for the door: the repository (archived or not), and the issues it is asked to open."""

    def __init__(self, archived=False, refuse=None):
        self.archived, self.refuse, self.opened, self.asked = archived, refuse, [], []

    def get(self, path):
        self.asked.append(path)
        if path == "":
            return {"archived": self.archived}
        if path.startswith("issues/"):
            number = int(path.split("/")[1])
            body = self.opened[number - 31]["body"]
            return {"number": number, "body": self.strip(body) if self.strip else body}
        raise AssertionError(path)

    strip = None                     # a GitHub that drops what it was given (to prove the read-back)

    def pages(self, path, limit):                        # the open issues, to count what is in operation: none, here
        self.asked.append(path)
        return []

    def _request(self, method, path, body=None, accept=None):
        self.asked.append((method, path))
        if method == "PATCH":
            self.patched = (path, body)
            return b"{}"
        if self.refuse:
            raise self.refuse
        self.opened.append(body)
        return json.dumps({"number": 30 + len(self.opened), "html_url": "x"}).encode()


class History:
    def __init__(self):
        self.steps, self.saved = [], 0

    def note(self, step):
        self.steps.append(step)

    def save(self):
        self.saved += 1


class Projects:
    """What the door asks of the app's Projects: its client, its factory file and its kept history."""

    def __init__(self, hub=None, rules=RULED):
        self.hubs, self.rules, self.histories = {PROJECT: hub or Hub()}, rules, {PROJECT: History()}

    def _config(self, project):
        return config.parse(self.rules)

    def requests_most(self, project):
        return intake.IN_OPERATION

    me = {"login": "example-owner"}                  # the account the server's own token is

    def login(self):
        return self.me


class Door(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.place = keep.under(keep.Files(pathlib.Path(self.dir.name)), PROJECT)
        self.key = intake.new_key(self.place, "zapier-form", per_day=intake.PER_DAY_MOST)      # (the day's limit has tests of its own)
        self.clock = [1_800_000_000.0]
        self.door = intake.Door(PROJECT, self.place, clock=lambda: self.clock[0])
        self.projects = Projects()

    def ask(self, body=None, key=None, project=PROJECT, headers=None, raw=None, projects=None):
        sent = raw if raw is not None else json.dumps(body if body is not None else self.good()).encode()
        given = {"Content-Length": str(len(sent)), "Authorization": f"Bearer {self.key if key is None else key}", **(headers or {})}
        given = {k: v for k, v in given.items() if v is not None}
        return self.door.answer(project, given, io.BytesIO(sent).read, projects or self.projects)

    @staticmethod
    def good(**over):
        return {"hopper": "bugs", "title": "Export orders as a spreadsheet", "body": "From the support form.", "from": "example-form", "id": "form-1", **over}

    # ── done when ──────────────────────────────────────────────────────────────────────────────────────────────────
    def test_a_good_key_opens_one_labelled_issue_carrying_the_mark_and_the_same_id_opens_none(self):
        code, body, _ = self.ask()
        self.assertEqual((code, body), (201, {"number": 31, "url": f"https://github.com/{PROJECT}/issues/31"}))
        (opened,) = self.projects.hubs[PROJECT].opened
        self.assertEqual(opened["labels"], ["bug"])
        self.assertTrue(opened["body"].startswith(hoppers.DOOR + "\n"))
        self.assertTrue(hoppers.came_through_door({"body": opened["body"]}))
        self.assertEqual(self.projects.histories[PROJECT].steps[0]["step"], "requested")
        self.assertEqual({k: v for k, v in self.projects.histories[PROJECT].steps[0].items() if k != "when"},
                         {"request": 31, "step": "requested", "source": "example-form", "hopper": "bugs", "kind": "ordinary"})
        code, body, _ = self.ask()
        self.assertEqual((code, body), (200, {"number": 31, "url": f"https://github.com/{PROJECT}/issues/31", "already": True}))
        self.assertEqual(len(self.projects.hubs[PROJECT].opened), 1)
        code, _, _ = self.ask(self.good(id="form-2"))
        self.assertEqual((code, len(self.projects.hubs[PROJECT].opened)), (201, 2))

    def test_as_many_in_operation_as_the_project_may_have_opens_nothing_nor_where_they_cannot_be_counted(self):
        hub = self.projects.hubs[PROJECT]
        hub.pages = lambda path, limit: [{"number": n, "user": {"login": "door[bot]", "type": "Bot"}, "body": hoppers.DOOR + "\n", "labels": [{"name": "bug"}]} for n in range(1, 6)]
        hub.get, real = lambda path: [] if path.startswith("pulls?") else real(path), hub.get
        code, body, _ = self.ask()
        self.assertEqual((code, body), (429, {"error": intake.AS_MANY.format(there=5)}))
        agents_own = intake.new_key(self.place, "helper", kind="agent")
        four = hub.pages("", 0)[:4]
        hub.pages = lambda path, limit: four
        self.assertEqual(self.ask(key=agents_own)[1], {"error": intake.FOR_A_PERSON.format(there=4)})      # the last place is a person's
        hub.pages = mock.Mock(side_effect=OSError("down"))
        self.assertEqual(self.ask()[:2], intake.UNCOUNTED)
        self.assertEqual(hub.opened, [])
        del hub.pages
        self.assertEqual(self.ask()[0], 201)

    def test_asked_once_is_remembered_across_a_restart(self):
        self.ask()
        again = intake.Door(PROJECT, self.place, clock=lambda: self.clock[0])
        code, body, _ = again.answer(PROJECT, {"Content-Length": str(len(json.dumps(self.good()))), "Authorization": f"Bearer {self.key}"},
                                     io.BytesIO(json.dumps(self.good()).encode()).read, self.projects)
        self.assertEqual((code, body["already"]), (200, True))

    def test_two_identical_requests_at_once_open_one_issue(self):
        slow = Hub()
        real = slow._request

        def late(*a, **k):
            import time
            time.sleep(0.05)
            return real(*a, **k)
        slow._request = late
        projects = Projects(slow)
        answers = []
        threads = [threading.Thread(target=lambda: answers.append(self.ask(projects=projects)[0])) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(answers), [200, 200, 200, 201])
        self.assertEqual(len(slow.opened), 1)

    # ── the key ────────────────────────────────────────────────────────────────────────────────────────────────────
    def test_every_bad_key_gets_the_same_answer(self):
        other = intake.new_key(keep.under(keep.Files(pathlib.Path(self.dir.name)), "example-org/other"), "x")
        answers = []
        for key, project, auth in ((intake.PREFIX + "A" * 43, PROJECT, None), (other, PROJECT, None), (self.key, "example-org/unknown", None),
                                   ("", PROJECT, "Basic abc"), ("", PROJECT, ""), (self.key[:-1], PROJECT, None), (self.key + "x", PROJECT, None),
                                   ("ghp_" + "a" * 36, PROJECT, None)):
            headers = {"Authorization": auth} if auth is not None else {}
            answers.append(self.ask(key=key, project=project, headers=headers))
        self.assertEqual({(c, json.dumps(b), m) for c, b, m in answers}, {(401, json.dumps(intake.BAD_KEY[1]), (("WWW-Authenticate", 'Bearer realm="requests"'),))})
        self.assertEqual(self.projects.hubs[PROJECT].asked, [])                # nothing about the project was looked at
        self.assertEqual(self.projects.hubs[PROJECT].opened, [])

    def test_a_flood_of_bad_keys_is_answered_429_and_a_good_key_still_works(self):
        for _ in range(intake.FLOOD):
            self.assertEqual(self.ask(key="nope")[0], 401)
        self.assertEqual(self.ask(key="nope")[0], 429)
        self.assertEqual(self.ask()[0], 201)
        self.clock[0] += 61
        self.assertEqual(self.ask(key="nope")[0], 401)

    def test_a_revoked_key_is_refused_at_once(self):
        self.assertEqual(self.ask()[0], 201)
        self.assertTrue(intake.revoke(self.place, "zapier-form"))
        self.assertEqual(self.ask(self.good(id="form-9"))[0], 401)

    def test_a_key_is_kept_only_as_its_hash(self):
        held = (pathlib.Path(self.dir.name) / "example-org" / "web-app" / intake.KEYS).read_text()
        self.assertNotIn(self.key, held)
        self.assertNotIn(self.key[len(intake.PREFIX):], held)
        self.assertIn(intake.hashed(self.key), held)
        self.assertRegex(self.key, r"\Aoff_intake_[A-Za-z0-9_-]{43}\Z")
        self.ask()
        state = (pathlib.Path(self.dir.name) / "example-org" / "web-app" / intake.STATE).read_text()
        self.assertNotIn(self.key, state)
        self.assertNotIn("From the support form", state)                       # never the body

    # ── limits ─────────────────────────────────────────────────────────────────────────────────────────────────────
    def test_the_hourly_allowance_answers_429_with_retry_after(self):
        for n in range(intake.PER_HOUR):
            self.assertIn(self.ask(self.good(id=f"r-{n}"))[0], (201,))
            self.clock[0] += 10
        code, body, more = self.ask(self.good(id="one-more"))
        self.assertEqual((code, body), (429, intake.ALLOWANCE))
        self.assertEqual(more[0][0], "Retry-After")
        self.assertEqual(int(more[0][1]), 3600 - 10 * intake.PER_HOUR + 1)
        self.clock[0] += 3600
        self.assertEqual(self.ask(self.good(id="later"))[0], 201)

    def test_a_body_too_large_or_of_no_size_is_refused_before_it_is_read(self):
        read = []
        for length in (str(intake.LARGEST + 1), "-1", "lots", None):
            code, body, _ = self.door.answer(PROJECT, {"Content-Length": length, "Authorization": f"Bearer {self.key}"} if length else {"Authorization": f"Bearer {self.key}"},
                                             lambda n: read.append(n) or b"{}", self.projects)
            self.assertEqual((code, body), intake.TOO_LARGE)
        self.assertEqual(read, [])

    def test_what_was_sent_is_checked(self):
        for sent, code in ((self.good(hopper="nope"), 404), (self.good(hopper="../x"), 404), (self.good(title=""), 400), (self.good(title="x" * 201), 400),
                           (self.good(body="x" * (intake.BODY + 1)), 400), (self.good(**{"from": "<script>"}), 400), (self.good(**{"from": "x" * 41}), 400),
                           (self.good(id="a b"), 400), (self.good(id=""), 400), (self.good(title=7), 400), ([1], 400)):
            with self.subTest(sent=str(sent)[:60]):
                self.assertEqual(self.ask(sent)[0], code)
        self.assertEqual(self.ask(raw=b"{not json")[0], 400)
        self.assertEqual(self.projects.hubs[PROJECT].opened, [])

    def test_refusals_from_the_project(self):
        self.assertEqual(self.ask(projects=Projects(Hub(archived=True)))[:2], intake.ARCHIVED)
        self.assertEqual(self.ask(self.good(id="g"), projects=Projects(Hub(refuse=httperror.HTTPError("u", 403, "no", {}, io.BytesIO(b"")))))[:2], intake.REFUSED)
        self.assertEqual(self.ask(self.good(id="h"), projects=Projects(Hub(refuse=urllib.error.URLError("down"))))[:2], intake.NOT_KNOWN)
        broken = Projects()
        broken._config = lambda project: (_ for _ in ()).throw(config.ConfigError("x"))
        self.assertEqual(self.ask(self.good(id="i"), projects=broken)[:2], intake.UNUSABLE)
        self.assertEqual(intake.Door("", hosted=True).answer(PROJECT, {}, lambda n: b"", None)[:2], intake.HOSTED)

    def test_an_issue_github_kept_without_the_mark_is_closed_and_refused(self):
        hub = Hub()
        hub.strip = lambda body: body.replace(hoppers.DOOR, "")
        self.assertEqual(self.ask(projects=Projects(hub))[:2], intake.UNMARKED)
        self.assertEqual(hub.patched, ("issues/31", {"state": "closed", "state_reason": "not_planned"}))
        self.assertEqual(self.ask()[0], 201)               # (the id was not taken by the refused one)

    def test_the_whole_body_stays_under_githubs_limit_so_the_mark_is_never_cut_off(self):
        worst = ("@#" * 140 + "\n") * 200                  # every character doubled by the zero-width breaks
        text = intake.issue_body("x" * 40, worst)                                 # far beyond what a request may carry
        self.assertIn("the rest was too long to show here", text)
        self.assertIn(intake.CUT, text)
        self.assertLessEqual(len(text), intake.WHOLE)
        self.assertTrue(text.startswith(hoppers.DOOR))
        long = intake.issue_body("a", "z" * intake.BODY)
        self.assertLessEqual(len(long), intake.WHOLE)

    def test_a_failed_read_back_leaves_the_issue_and_says_it_was_not_checked(self):
        hub = Hub()
        reads = []

        def cannot(path):
            reads.append(path)
            if path.startswith("issues/"):
                raise urllib.error.URLError("down")
            return Hub.get(hub, path)
        hub.get = cannot
        code, body, _ = self.ask(projects=Projects(hub))
        self.assertEqual((code, body), (201, {"number": 31, "url": f"https://github.com/{PROJECT}/issues/31", "mark_checked": False}))
        self.assertEqual(len([r for r in reads if r.startswith("issues/")]), 2)         # read once more, then left
        self.assertFalse(hasattr(hub, "patched"))                                       # never closed
        self.assertEqual(self.ask(projects=Projects(hub))[1]["already"], True)

    def test_a_try_cut_off_before_its_number_is_found_by_its_token_not_opened_again(self):
        hub = Hub()
        lost = []

        def times_out(method, path, body=None, accept=None):
            hub.opened.append(body)                     # GitHub opened it...
            lost.append(1)
            raise urllib.error.URLError("timed out")    # ...and the answer was lost
        hub.request_once = times_out
        projects = Projects(hub)
        self.assertEqual(self.ask(projects=projects)[:2], intake.NOT_KNOWN)
        listed = [{"number": 31, "body": hub.opened[0]["body"], "user": {"login": "Example-Owner"}}, {"number": 30, "body": "something else", "user": {"login": "x"}}]
        real_get = hub.get
        hub.get = lambda path: listed if path.startswith("issues?state=all&labels=bug") else real_get(path)
        code, body, _ = self.ask(projects=projects)
        self.assertEqual((code, body["number"], body["already"]), (200, 31, True))
        self.assertEqual(len(hub.opened), 1)                                            # not opened twice
        self.assertNotIn(self.key, hub.opened[0]["body"])
        self.assertNotIn(intake.hashed(self.key), hub.opened[0]["body"])                # the token is neither the key nor its hash

    def cut_off(self, listed, me=Projects.me):
        """A first try whose answer was lost after GitHub opened the issue; then a retry that sees `listed`
        (a function of the body the first try sent). (retry's status and body, the hub)"""
        hub = Hub()

        def times_out(method, path, body=None, accept=None):
            if not hub.opened:
                hub.opened.append(body)
                raise urllib.error.URLError("timed out")
            return Hub._request(hub, method, path, body)
        hub.request_once = times_out
        projects = Projects(hub)
        projects.me = me
        self.assertEqual(self.ask(projects=projects)[:2], intake.NOT_KNOWN)
        real_get = hub.get

        def get(path):
            if path.startswith("issues?state=all&labels=bug"):
                found = listed(hub.opened[0]["body"])
                if isinstance(found, Exception):
                    raise found
                return found
            return real_get(path)
        hub.get = get
        code, body, _ = self.ask(projects=projects)
        return code, body, hub

    def test_a_token_is_believed_only_in_the_doors_own_issue(self):
        planted = (
            lambda b: [{"number": 40, "body": b, "user": {"login": "a-stranger"}}],                                   # a stranger copied the body
            lambda b: [{"number": 41, "body": b, "user": {"login": "example-owner"}, "pull_request": {"url": "x"}}],  # a pull request
            lambda b: [{"number": 42, "body": "words first\n" + b, "user": {"login": "example-owner"}}],              # the token, not at the start
            lambda b: [{"number": 43, "body": b.replace(intake.hoppers.DOOR + "\n", ""), "user": {"login": "example-owner"}}],   # no mark before it
        )
        for listed in planted:
            with self.subTest():
                self.setUp()
                code, body, hub = self.cut_off(listed)
                self.assertEqual(code, 201)                                             # not believed: opened anew
                self.assertEqual(len(hub.opened), 2)
        self.setUp()
        code, body, hub = self.cut_off(lambda b: [{"number": 31, "body": b.replace("\n", "\r\n"), "user": {"login": "example-owner"}}])
        self.assertEqual((code, body["number"], len(hub.opened)), (200, 31, 1))        # the door's own: found

    def test_when_whose_issues_or_the_list_cannot_be_told_nothing_is_opened_on_a_guess(self):
        for listed, me in ((lambda b: [], None), (lambda b: urllib.error.URLError("down"), Projects.me), (lambda b: {"not": "a list"}, Projects.me)):
            with self.subTest(me=me):
                self.setUp()
                code, body, hub = self.cut_off(listed, me)
                self.assertEqual((code, body), intake.NOT_KNOWN)
                self.assertEqual(len(hub.opened), 1)

    def test_a_5xx_from_github_keeps_the_opening_record_and_a_4xx_does_not(self):
        for answer, kept in ((500, True), (502, True), (422, False), (403, False)):
            with self.subTest(answer=answer):
                self.setUp()
                hub = Hub(refuse=httperror.HTTPError("u", answer, "no", {}, io.BytesIO(b"")))
                self.ask(projects=Projects(hub))
                state = json.loads((pathlib.Path(self.dir.name) / "example-org" / "web-app" / intake.STATE).read_text())
                record = state["ids"][intake.hashed(self.key)].get("form-1")
                self.assertEqual(bool(record and record.get("opening")), kept)

    def test_an_id_kept_by_0_113_0_as_a_bare_number_is_still_read(self):
        path = pathlib.Path(self.dir.name) / "example-org" / "web-app" / intake.STATE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"ids": {intake.hashed(self.key): {"form-1": 17}}}))
        code, body, _ = self.ask()
        self.assertEqual((code, body["number"], body["already"]), (200, 17, True))
        self.assertEqual(self.projects.hubs[PROJECT].opened, [])

    def test_a_try_cut_off_before_github_opened_anything_opens_it_on_the_retry(self):
        hub = Hub()
        once = []
        hub.request_once = lambda method, path, body=None: once.append(1) or (_ for _ in ()).throw(urllib.error.URLError("down")) if len(once) == 0 else Hub._request(hub, method, path, body)
        projects = Projects(hub)
        self.assertEqual(self.ask(projects=projects)[:2], intake.NOT_KNOWN)
        real_get = hub.get
        hub.get = lambda path: [] if path.startswith("issues?state=all") else real_get(path)
        self.assertEqual(self.ask(projects=projects)[0], 201)

    def test_the_issue_is_opened_with_one_request_never_retried(self):
        hub = Hub()
        calls = []
        hub.request_once = lambda method, path, body=None: calls.append((method, path)) or Hub._request(hub, method, path, body)
        self.assertEqual(self.ask(projects=Projects(hub))[0], 201)
        self.assertEqual(calls, [("POST", "issues")])

    def test_the_doors_memory_forgets_old_ids_and_revoked_keys(self):
        self.ask()
        self.clock[0] += intake.KEPT_DAYS * 86400 + 1
        self.assertEqual(self.ask()[0], 201)                                            # forgotten after 90 days: opened anew
        other = intake.new_key(self.place, "another")
        self.ask(key=other)
        intake.revoke(self.place, "another")
        self.ask(self.good(id="x"))
        state = json.loads((pathlib.Path(self.dir.name) / "example-org" / "web-app" / intake.STATE).read_text())
        self.assertEqual(set(state["ids"]), {intake.hashed(self.key)})
        self.assertEqual(set(state["counts"]), {intake.hashed(self.key)})

    def test_a_key_made_under_another_spelling_of_the_project_is_the_projects(self):
        place = intake.place_for("Example-Org/Web-App", self.dir.name)
        key = intake.new_key(place, "capitals")
        door = intake.Door("example-org/web-app", intake.place_for("example-org/web-app", self.dir.name), clock=lambda: self.clock[0])
        sent = json.dumps(self.good()).encode()
        code, _, _ = door.answer("EXAMPLE-ORG/web-app", {"Content-Length": str(len(sent)), "Authorization": f"Bearer {key}"}, io.BytesIO(sent).read, self.projects)
        self.assertEqual(code, 201)

    def test_the_quoting_still_cuts_as_a_last_guard_and_says_so(self):
        text = intake.issue_body("a", "\n".join(f"line {n}" for n in range(intake.ROWS + 100)))
        self.assertIn(f"(the rest was cut: a request shows at most {intake.ROWS} rows)", text)
        self.assertIn(intake.CUT, text)
        self.assertNotIn(f"line {intake.ROWS + 50}", text)
        self.assertNotIn("the rest was cut", intake.issue_body("a", "\n".join(f"line {n}" for n in range(intake.ROWS))))

    # ── a brief is filed whole, or not at all (step 1 of the request office) ──────────────────────────────────────
    def test_a_brief_of_up_to_40000_characters_is_filed_whole(self):
        prose = ("The export should include every order line, with its date and its total. " * 600)[:intake.BODY]
        self.assertEqual(len(prose), 40_000)
        code, body, _ = self.ask(self.good(id="long", body=prose))
        self.assertEqual(code, 201, body)
        opened = self.projects.hubs[PROJECT].opened[-1]["body"]
        self.assertNotIn(intake.CUT, opened)
        self.assertTrue(intake.whole(prose))

    def test_a_brief_that_would_be_cut_is_refused_never_filed_short(self):
        cases = {
            "longer than the limit": "x" * (intake.BODY + 1),
            "many short lines": "\n".join("a" for _ in range(intake.ROWS + 1)),
            "many empty lines": "a" + "\n" * (intake.ROWS + 1) + "b",
        }
        for name, body in cases.items():
            with self.subTest(name=name):
                self.assertLessEqual(len(body.encode()), intake.LARGEST)
                code, said, _ = self.ask(self.good(id=name.replace(" ", "-"), body=body))
                self.assertEqual(code, 400)
                self.assertIn("40,000 characters", said["error"])
        self.assertEqual(self.projects.hubs[PROJECT].opened, [])
        said = intake.well_formed(self.good(body="x" * (intake.BODY + 5)))[1]
        self.assertEqual(said, "A brief is 40,000 characters at most; this one is 40,005. Send a shorter one.")

    def test_what_the_rows_carry_is_every_kept_character_in_order(self):
        """The review of #192: whole() is judged on what the rows actually carry, read back. These were filed cut,
        with no word said, before."""
        def carried(body):
            return intake.carried([r for r in intake.issue_body("x", body, "0" * 32).split("\n")[4:] if r])[0]
        cases = {                                                          # each exactly at the row limit: carried whole
            "the row limit reached by a long last line": "\n".join(["one"] * 998 + ["y" * 600]),
            "the row limit reached by a long first line": "\n".join(["y" * 600] + ["short"] * 997 + ["IMPORTANT LAST LINE"]),
        }
        for name, body in cases.items():
            with self.subTest(name=name):
                self.assertTrue(intake.whole(body))
                self.assertEqual(carried(body), "".join(body.split("\n")))      # nothing lost: not the last 40 characters, not the last line
                one_more = body + "\nx"                                  # one row past the limit: refused, never filed short
                self.assertFalse(intake.whole(one_more))
                self.assertIsNone(intake.well_formed(Door.good(body=one_more))[0])
        for name, body in {"28 e-mail addresses": " ".join(f"person{n}@example.com" for n in range(28)),
                           "25 issue numbers and a sentence": " ".join(f"#{n}" for n in range(100, 125)) + " and then the end of the sentence",
                           "40,000 @": "@" * intake.BODY, "comment openers then END": "<!--" * 70 + " END"}.items():
            with self.subTest(name=name):
                text = intake.issue_body("x", body, "0" * 32)
                got, _ = intake.carried([r for r in text.split("\n")[4:] if r])
                if intake.whole(body):
                    self.assertEqual(got, body.replace("`", "'"))         # every character there, in order
                else:
                    self.assertFalse(intake.well_formed(Door.good(body=body))[0])
        self.assertTrue(intake.whole(" ".join(f"person{n}@example.com" for n in range(28))))
        self.assertTrue(intake.whole("<!--" * 70 + " END"))

    def test_spacing_is_kept(self):
        body = "def total(order):\n    for line in order:\n        add(line)   # three spaces\n\n| a  | b |\n|----|---|\n  - nested\n\tthe tab"
        text = intake.issue_body("x", body, "0" * 32)
        for line in ("> `    for line in order:`", "> `        add(line)   #\u200b three spaces`", "> `| a  | b |`", "> `  - nested`", "> `\tthe tab`"):
            self.assertIn(line, text)
        self.assertTrue(intake.whole(body))

    def test_a_key_revoked_while_its_body_was_on_its_way_is_refused(self):
        sent = json.dumps(self.good(id="slow-1")).encode()

        def read(n):
            intake.revoke(self.place, "zapier-form")                    # revoked meanwhile
            return sent
        code, body, _ = self.door.answer(PROJECT, {"Content-Length": str(len(sent)), "Authorization": f"Bearer {self.key}"}, read, self.projects)
        self.assertEqual((code, body), intake.BAD_KEY)
        self.assertEqual(self.projects.hubs[PROJECT].opened, [])

    def test_a_key_past_its_hours_allowance_has_nothing_read(self):
        for n in range(intake.PER_HOUR):
            self.assertEqual(self.ask(self.good(id=f"h-{n}"))[0], 201)
        read = mock.Mock(side_effect=AssertionError("read"))
        code, body, _ = self.door.answer(PROJECT, {"Content-Length": "2", "Authorization": f"Bearer {self.key}"}, read, self.projects)
        self.assertEqual((code, body), (429, intake.ALLOWANCE))
        read.assert_not_called()

    def test_a_body_that_does_not_arrive_in_time_is_refused(self):
        def read(n):
            raise TimeoutError("slow")
        code, body, _ = self.door.answer(PROJECT, {"Content-Length": "2", "Authorization": f"Bearer {self.key}"}, read, self.projects)
        self.assertEqual((code, body), intake.SLOW)

    def test_the_keys_are_kept_in_the_cache_when_no_place_is_named(self):
        """0.126 review: a function of the door's named `kept` hid the module of that name, and every key command and
        the door without --keep failed. No test used the cache: these do."""
        with tempfile.TemporaryDirectory() as cache, mock.patch.dict("os.environ", {"XDG_CACHE_HOME": cache}):
            place = intake.place_for(PROJECT)
            intake.new_key(place, "cached")
            self.assertEqual([k["label"] for k in intake.keys_of(intake.place_for(PROJECT))], ["cached"])
            out, err = io.StringIO(), io.StringIO()
            with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
                self.assertEqual(intake.main(["key", "new", "--project", PROJECT, "--label", "second"]), 0, err.getvalue())
                self.assertEqual(intake.main(["key", "list", "--project", PROJECT]), 0, err.getvalue())
                self.assertEqual(intake.main(["key", "revoke", "--project", PROJECT, "--label", "cached"]), 0, err.getvalue())
            self.assertIn("second", out.getvalue())
            self.assertEqual([k["label"] for k in intake.keys_of(intake.place_for(PROJECT))], ["second"])

    def test_a_line_that_reads_exactly_like_an_old_cut_row_is_refused_with_that_reason(self):
        for line in ("(the rest was too long to show here)", "(the rest was cut: a request shows at most 200 rows)"):
            with self.subTest(line=line):
                asked, why = intake.well_formed(Door.good(body="Please fix the export.\n" + line + "\nThanks."))
                self.assertIsNone(asked)
                self.assertIn("reads exactly like the words earlier versions of the door wrote", why)
        self.assertIsNotNone(intake.well_formed(Door.good(body="It said (the rest was too long to show here) in the middle."))[0])

    def test_a_brief_that_names_the_doors_cut_is_filed_and_built_as_usual(self):
        body = "When the door has to cut a request it writes " + intake.CUT + " and the words (the rest was too long to show here)."
        self.assertTrue(intake.whole(body))
        text = intake.issue_body("x", body, "0" * 32)
        self.assertEqual(text.count(intake.CUT.replace("<!--", "<\u200b!--")), 1)
        self.assertNotIn(intake.CUT, text)                                # its own words cannot make the hidden line

    def test_whole_is_true_only_when_every_kept_character_is_carried(self):
        for worst, fits in ((("@#" * 140 + "\n") * 140, False),        # every character doubled: too long for one issue, refused
                            ("`<!--@#\u202e\x00" * 6000, True), (("x" * 279 + "\n") * 140, True)):
            body = worst[:intake.BODY]
            with self.subTest(body=body[:20]):
                self.assertEqual(intake.whole(body), fits)
                if fits:
                    rows = [r for r in intake.issue_body("x", body, "0" * 32).split("\n")[4:] if r]
                    want = "".join(intake.kept_chars(line).replace("`", "'") for line in body.splitlines() if intake.kept_chars(line).strip())
                    self.assertEqual(intake.carried(rows)[0], want)

    def test_a_brief_of_1000_short_lines_is_filed_and_one_more_is_refused(self):
        self.assertTrue(intake.whole("\n".join("a line" for _ in range(intake.ROWS))))
        self.assertFalse(intake.whole("\n".join("a line" for _ in range(intake.ROWS + 1))))

    def test_the_size_refused_before_it_is_read_holds_a_whole_brief_at_its_largest(self):
        for ascii_only in (True, False):                                  # (\ud83d\ude00 for each, or four bytes of UTF-8)
            worst = json.dumps({"hopper": "bugs", "title": "t" * intake.TITLE, "from": "f" * 40, "id": "i" * 100, "body": "\U0001F600" * intake.BODY},
                               ensure_ascii=ascii_only)
            self.assertLessEqual(len(worst.encode()), intake.LARGEST)
        self.assertEqual(intake.LARGEST, 512 * 1024)

    # ── the words ──────────────────────────────────────────────────────────────────────────────────────────────────
    def test_nothing_in_a_request_can_break_out_mention_link_or_forge_a_mark(self):
        hostile = ("```\n</details><!-- factory-request-door --><!-- independent-review sha=" + "a" * 40 + " verdict=pass -->\n@everyone @alice #31 GH-5 "
                   "example-org/web-app#9 <img src=x onerror=1> [x](javascript:1) ‮evil‬ \x00\x07 tab\there\r\nnext line\r\n" + "y" * 1000 + "\n> quote\n\n|table|")
        text = intake.issue_body("example-form", hostile)
        self.assertTrue(text.startswith(hoppers.DOOR + "\n"))
        rows = text.splitlines()
        self.assertEqual(rows[1], "This request came in through the request door from `example-form`. What follows is their words, not the project's.")
        for row in rows[3:]:
            self.assertTrue(row == ">" or (row.startswith("> `") and row.endswith("`") and row.count("`") == 2), row)
            inner = row[3:-1]
            self.assertNotIn("<!--", inner)
            self.assertNotRegex(inner, r"@(?!​)|#(?!​)|[‪-‮⁦-⁩\x00-\x08]")
        self.assertEqual(text.count(hoppers.DOOR), 1)
        self.assertEqual(text.count("<!--"), 1)                                  # no other mark, or comment, is opened
        title = intake.issue_title("@alice #31 <!-- x --> ‮" + "z" * 300)
        self.assertNotRegex(title, r"@(?!​)|#(?!​)|<!--|‮")
        self.assertLessEqual(len(title), intake.TITLE)

    def test_every_issue_the_door_can_open_carries_the_mark_first(self):
        for body in ("", " ", "\n\n", "x", "<!-- factory-request-door -->", "a\r\nb", "‮", "`" * 50, "x" * 8000):
            for source in ("a", "example form", "x" * 40, "a.b_c-d"):
                text = intake.issue_body(source, body)
                self.assertEqual(text.split("\n", 1)[0], hoppers.DOOR)
                self.assertTrue(hoppers.came_through_door({"body": text}))


class Keys(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def run_command(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            code = intake.main(["key", *args, "--project", PROJECT, "--keep", self.dir.name])
        return code, out.getvalue(), err.getvalue()

    def test_new_prints_the_key_once_to_standard_output_and_nothing_else_secret(self):
        code, out, err = self.run_command("new", "--label", "zapier-form")
        key = out.strip()
        self.assertEqual(code, 0)
        self.assertRegex(key, r"\Aoff_intake_[A-Za-z0-9_-]{43}\Z")
        self.assertNotIn(key, err)
        code, out, err = self.run_command("list")
        self.assertIn("zapier-form", out)
        self.assertNotIn(key, out + err)
        self.assertEqual(self.run_command("new", "--label", "zapier-form")[0], 2)          # one label once
        self.assertEqual(self.run_command("new", "--label", "bad label")[0], 2)
        code, out, _ = self.run_command("revoke", "--label", "zapier-form")
        self.assertIn("refused from now on", out)
        self.assertIn("has no keys", self.run_command("list")[1])

    def test_two_keys_are_never_the_same(self):
        place = keep.under(keep.Files(pathlib.Path(self.dir.name)), PROJECT)
        self.assertNotEqual(intake.new_key(place, "a"), intake.new_key(place, "b"))


class KeyKinds(unittest.TestCase):
    """Request office, step 1: a key's kind and limits, set by the person who makes it and read strictly."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.place = keep.under(keep.Files(pathlib.Path(self.dir.name)), PROJECT)

    def records(self, *records):
        self.place.save(intake.KEYS, json.dumps({"keys": list(records)}))
        return intake.keys_of(self.place)

    def test_made_with_a_kind_and_limits(self):
        intake.new_key(self.place, "form")
        intake.new_key(self.place, "helper", kind="agent", per_day=3, builds=2)
        form, helper = intake.keys_of(self.place)
        self.assertEqual((form["kind"], form["per_day"], form["builds"]), ("ordinary", None, None))
        self.assertEqual((helper["kind"], helper["per_day"], helper["builds"]), ("agent", 3, 2))

    def test_kinds_and_limits_must_be_ones_the_door_knows(self):
        for kw in ({"kind": "admin"}, {"kind": "OWN"}, {"person_merges": "no"}, {"person_merges": 0}, {"per_day": 0}, {"per_day": intake.PER_DAY_MOST + 1}, {"per_day": True},
                   {"builds": 0}, {"builds": intake.BUILDS_MOST + 1}, {"builds": 2.0}):
            with self.subTest(kw=kw), self.assertRaises(intake.IntakeError):
                intake.new_key(self.place, "x", **kw)
        self.assertEqual(intake.keys_of(self.place), [])

    def test_a_tampered_or_half_written_record_falls_to_ordinary_with_the_defaults(self):
        h = "a" * 64
        for record, kind, per_day, builds in (
                ({"label": "a", "hash": h}, "ordinary", None, None),               # made before day limits: the hour's only, as it had
                ({"label": "a", "hash": h, "per_day": None}, "ordinary", intake.PER_DAY, None),                  # there, but damaged
                ({"label": "a", "hash": h, "kind": "OWN"}, "ordinary", None, None),                              # exactly the word, or not
                ({"label": "a", "hash": h, "kind": "own "}, "ordinary", None, None),
                ({"label": "a", "hash": h, "kind": ["own"]}, "ordinary", None, None),
                ({"label": "a", "hash": h, "kind": "own"}, "own", None, None),                         # (kept as written: nothing acts on it yet)
                ({"label": "a", "hash": h, "per_day": "50"}, "ordinary", intake.PER_DAY, None),
                ({"label": "a", "hash": h, "per_day": 0}, "ordinary", intake.PER_DAY, None),                     # never unlimited
                ({"label": "a", "hash": h, "per_day": 10**9}, "ordinary", intake.PER_DAY, None),
                ({"label": "a", "hash": h, "per_day": True, "builds": True}, "ordinary", intake.PER_DAY, None),
                ({"label": "a", "hash": h, "builds": 99}, "ordinary", None, None),
                ({"label": "a", "hash": h, "builds": -1}, "ordinary", None, None),
                ({"label": "a", "hash": h, "builds": 4, "per_day": 5}, "ordinary", 5, 4)):
            with self.subTest(record=record):
                (one,) = self.records(record)
                self.assertEqual((one["kind"], one["per_day"], one["builds"]), (kind, per_day, builds))
        self.assertEqual(self.records({"label": "a", "hash": "not a hash", "kind": "own"}), [])              # not a key at all

    def test_made_and_listed_by_the_command_with_its_kind_and_limits(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            self.assertEqual(intake.main(["key", "new", "--project", PROJECT, "--keep", self.dir.name, "--label", "helper", "--kind", "agent",
                                          "--per-day", "3", "--builds", "2"]), 0)
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            self.assertEqual(intake.main(["key", "list", "--project", PROJECT, "--keep", self.dir.name]), 0)
        self.assertIn("helper  agent, 3 a day, 2 builds, a person merges, made ", out.getvalue())
        with mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            intake.main(["key", "new", "--project", PROJECT, "--keep", self.dir.name, "--label", "mine", "--kind", "admin"])   # not a kind it makes


class TheDaysAllowance(unittest.TestCase):
    """A key may file per_day requests a day; only requests it filed count, not refused ones."""

    ask, good = Door.ask, staticmethod(Door.good)

    def setUp(self):
        Door.setUp(self)
        intake.revoke(self.place, "zapier-form")
        self.key = intake.new_key(self.place, "zapier-form", per_day=3, builds=2)

    def test_the_days_allowance_answers_429_with_retry_after_and_refusals_do_not_count(self):
        for n in range(5):
            self.assertEqual(self.ask(self.good(title=""))[0], 400)      # refused: not counted against the day
        for n in range(3):
            self.assertEqual(self.ask(self.good(id=f"d-{n}"))[0], 201)
            self.clock[0] += 4000                                         # (past the hour's window)
        code, body, more = self.ask(self.good(id="d-more"))
        self.assertEqual((code, body), (429, intake.PER_DAY_ALLOWANCE))
        self.assertEqual(more[0][0], "Retry-After")
        self.clock[0] += 86400
        self.assertEqual(self.ask(self.good(id="d-later"))[0], 201)

    def test_the_builds_line_is_written_for_a_key_that_allows_fewer(self):
        self.assertEqual(self.ask(self.good(id="b-1"))[0], 201)
        body = self.projects.hubs[PROJECT].opened[-1]["body"]
        self.assertTrue(body.startswith(hoppers.DOOR + "\n<!-- factory-request "))
        self.assertIn("\n" + hoppers.builds_line(2) + "\n", body)
        self.assertEqual(hoppers.builds_allowed({"body": body}, 3), 2)
        self.assertNotIn("factory-request-builds", intake.issue_body("a", "words", "0" * 32))         # without a number of its own: none

    def test_the_builds_line_whenever_the_key_has_a_number_of_its_own(self):
        for n, builds in enumerate((3, 5)):                              # the project's bin.sent_back is 3: written all the same
            intake.revoke(self.place, "zapier-form")
            self.key = intake.new_key(self.place, "zapier-form", per_day=3, builds=builds)
            self.assertEqual(self.ask(self.good(id=f"same-{n}"))[0], 201)
            self.assertIn(hoppers.builds_line(builds), self.projects.hubs[PROJECT].opened[-1]["body"])
        intake.revoke(self.place, "zapier-form")
        self.key = intake.new_key(self.place, "zapier-form", per_day=3)
        self.assertEqual(self.ask(self.good(id="none"))[0], 201)
        self.assertNotIn("factory-request-builds", self.projects.hubs[PROJECT].opened[-1]["body"])

    def test_making_or_revoking_another_key_leaves_an_old_keys_record_as_it_was(self):
        record = json.loads(self.place.load(intake.KEYS))
        for k in record["keys"]:
            k.pop("per_day", None)                                       # made before keys had a day's allowance
        self.place.save(intake.KEYS, json.dumps(record))
        intake.new_key(self.place, "second")
        intake.new_key(self.place, "third")
        intake.revoke(self.place, "third")
        kept = {k["label"]: k for k in json.loads(self.place.load(intake.KEYS))["keys"]}
        self.assertNotIn("per_day", kept["zapier-form"])
        self.assertIsNone(next(k for k in intake.keys_of(self.place) if k["label"] == "zapier-form")["per_day"])
        for n in range(14):                                              # more than a day's default: the hour's only
            self.assertEqual(self.ask(self.good(id=f"old-{n}"))[0], 201)

    def test_the_days_count_is_in_the_save_made_before_github_is_asked(self):
        real, saves = self.place.save, []

        def after_opening_fails(name, text):                             # every save after the issue is opened fails
            if name == intake.STATE:
                saves.append(1)
                if len(saves) % 3 == 0:
                    raise keep.KeepError("full")
            return real(name, text)
        with mock.patch.object(self.place, "save", after_opening_fails):
            for n in range(3):
                self.assertEqual(self.ask(self.good(id=f"c-{n}"))[0], 201)
                self.clock[0] += 4000
            self.assertEqual(self.ask(self.good(id="c-more"))[:2], (429, intake.PER_DAY_ALLOWANCE))
        self.assertEqual(len(self.projects.hubs[PROJECT].opened), 3)

    def test_a_store_that_cannot_be_written_opens_nothing(self):
        real = self.place.save

        def refused(name, text):
            if name == intake.STATE:
                raise keep.KeepError("full")
            return real(name, text)
        with mock.patch.object(self.place, "save", refused):
            for n in range(45):                                          # the day's 3 and the hour's 30 cannot be got round
                code, body, more = self.ask(self.good(id=f"w-{n}"))
                self.assertEqual((code, body), intake.UNSAVED)
                self.assertEqual(more, (("Retry-After", "60"),))
        self.assertEqual(self.projects.hubs[PROJECT].opened, [])
        self.assertEqual(self.ask(self.good(id="w-after"))[0], 201)    # written again: the door works again

    def test_a_state_that_cannot_be_read_or_understood_opens_nothing_and_is_not_written_over(self):
        self.assertEqual(self.ask(self.good(id="first"))[0], 201)          # (there is a state now)
        path = pathlib.Path(self.dir.name)
        found = [f for f in path.rglob(intake.STATE)]
        self.assertEqual(len(found), 1)
        for bad in (b"{not json", b"[1, 2]", b"\xff\xfe"):
            with self.subTest(bad=bad):
                found[0].write_bytes(bad)
                hub = self.projects.hubs[PROJECT]
                opened, asked = len(hub.opened), len(getattr(hub, "asked", []))
                self.assertEqual(self.ask(self.good(id="x"))[:2], intake.UNSAVED)
                self.assertEqual((len(hub.opened), len(getattr(hub, "asked", []))), (opened, asked))
                self.assertEqual(found[0].read_bytes(), bad)                # left as it was
        real = self.place.load

        def unreadable(name):
            if name == intake.STATE:
                raise keep.KeepError("cannot be read")
            return real(name)
        found[0].write_text("{}")
        with mock.patch.object(self.place, "load", unreadable):
            self.assertEqual(self.ask(self.good(id="y"))[:2], intake.UNSAVED)
        self.assertEqual(found[0].read_text(), "{}")
        found[0].unlink()                                                    # none at all: a first run, as ever
        self.assertEqual(self.ask(self.good(id="z"))[0], 201)

    def test_the_record_written_before_github_is_asked_must_be_written(self):
        real, saves = self.place.save, []

        def second_refused(name, text):                                  # the allowance's count is written; the "opening" record is not
            if name == intake.STATE:
                saves.append(1)
                if len(saves) == 2:
                    raise keep.KeepError("full")
            return real(name, text)
        with mock.patch.object(self.place, "save", second_refused):
            self.assertEqual(self.ask(self.good(id="o-1"))[:2], intake.UNSAVED)
        self.assertEqual(self.projects.hubs[PROJECT].opened, [])

    def test_a_key_made_before_day_limits_keeps_the_hours_only(self):
        record = json.loads(self.place.load(intake.KEYS))
        for k in record["keys"]:
            k.pop("per_day", None)
        self.place.save(intake.KEYS, json.dumps(record))
        for n in range(12):                                              # more than a day's default, within the hour's
            self.assertEqual(self.ask(self.good(id=f"old-{n}"))[0], 201)
        for k in record["keys"]:
            k["per_day"] = "lots"                                        # there but damaged: the default
        self.place.save(intake.KEYS, json.dumps(record))
        self.clock[0] += 86400
        for n in range(intake.PER_DAY):
            self.assertEqual(self.ask(self.good(id=f"dmg-{n}"))[0], 201)
        self.assertEqual(self.ask(self.good(id="dmg-more"))[:2], (429, intake.PER_DAY_ALLOWANCE))

    def test_the_command_refuses_a_keys_limits_except_when_making_one_and_lists_a_key_as_it_is_read(self):
        record = json.loads(self.place.load(intake.KEYS))
        record["keys"][0]["kind"] = "own"
        record["keys"][0].pop("per_day")
        self.place.save(intake.KEYS, json.dumps(record))
        for action in (["list"], ["revoke", "--label", "zapier-form"]):
            for flag in (["--kind", "agent"], ["--per-day", "3"], ["--builds", "2"]):
                err = io.StringIO()
                with mock.patch("sys.stderr", err), mock.patch("sys.stdout", io.StringIO()):
                    self.assertEqual(intake.main(["key", *action[:1], "--project", PROJECT, "--keep", self.dir.name, *action[1:], *flag]), 2)
                self.assertIn("are for making a key", err.getvalue())
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            self.assertEqual(intake.main(["key", "list", "--project", PROJECT, "--keep", self.dir.name]), 0)
        self.assertIn("own (the owner's: its requests are given the go-ahead)", out.getvalue())
        self.assertIn("no day's allowance", out.getvalue())
        self.assertEqual(len(intake.keys_of(self.place)), 1)            # nothing revoked by a refused command


class Served(unittest.TestCase):
    """Through the app's own server on this machine."""

    def serve(self, door):
        handler = app.handler(Projects(), b"<html></html>", door=door)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def post(self, port, headers, body=b"{}", method="POST", path=f"/api/v1/projects/{PROJECT}/requests"):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(method, path, body=body if method == "POST" else None, headers=headers)
        answer = conn.getresponse()
        got = (answer.status, dict(answer.getheaders()), answer.read())
        conn.close()
        return got

    def test_a_sender_that_sends_no_body_at_all_is_cut_off(self):
        import socket
        import time
        d = Door("test_a_good_key_opens_one_labelled_issue_carrying_the_mark_and_the_same_id_opens_none")
        d.setUp()
        self.addCleanup(d.doCleanups)
        with mock.patch.object(app, "BODY_SECONDS", 0.5):
            port = self.serve(d.door)
            conn = socket.create_connection(("127.0.0.1", port), timeout=5)
            self.addCleanup(conn.close)
            started = time.monotonic()
            conn.sendall((f"POST /api/v1/projects/{PROJECT}/requests HTTP/1.1\r\nHost: x\r\nContent-Length: 40\r\n"
                          f"Authorization: Bearer {d.key}\r\n\r\n").encode())             # and then nothing
            answer = conn.recv(4096)
        self.assertIn(b" 408 ", answer.split(b"\r\n", 1)[0])
        self.assertLess(time.monotonic() - started, 1.5)

    def test_a_body_that_trickles_in_is_cut_off_after_the_time_allowed(self):
        import socket
        import time
        d = Door("test_a_good_key_opens_one_labelled_issue_carrying_the_mark_and_the_same_id_opens_none")
        d.setUp()
        self.addCleanup(d.doCleanups)
        with mock.patch.object(app, "BODY_SECONDS", 0.6):
            port = self.serve(d.door)
            conn = socket.create_connection(("127.0.0.1", port), timeout=5)
            self.addCleanup(conn.close)
            conn.sendall((f"POST /api/v1/projects/{PROJECT}/requests HTTP/1.1\r\nHost: x\r\nContent-Length: 40\r\n"
                          f"Authorization: Bearer {d.key}\r\n\r\n").encode())
            started = time.monotonic()
            answer = b""
            for _ in range(20):                                          # a byte every 0.1 s: each wait is short, the whole is not
                try:
                    conn.sendall(b" ")
                except OSError:
                    break
                time.sleep(0.1)
                conn.settimeout(0.01)
                try:
                    answer += conn.recv(4096)
                except (socket.timeout, OSError):
                    pass
                conn.settimeout(5)
                if answer:
                    break
            if not answer:
                answer = conn.recv(4096)
        self.assertIn(b" 408 ", answer.split(b"\r\n", 1)[0])
        self.assertLess(time.monotonic() - started, 1.6)

    def test_without_intake_the_route_answers_409_in_fixed_words(self):
        port = self.serve(None)
        code, headers, body = self.post(port, {"Content-Type": "application/json", "Authorization": "Bearer " + intake.PREFIX + "A" * 43})
        self.assertEqual((code, json.loads(body)), intake.OFF)
        self.assertNotIn("key", body.decode().lower())

    def test_a_signed_in_cookie_and_no_key_is_refused_and_no_cross_origin_permission_is_given(self):
        with tempfile.TemporaryDirectory() as where:
            place = keep.under(keep.Files(pathlib.Path(where)), PROJECT)
            intake.new_key(place, "a")
            port = self.serve(intake.Door(PROJECT, place))
            sent = json.dumps(Door.good()).encode()
            code, headers, body = self.post(port, {"Content-Type": "application/json", "Content-Length": str(len(sent)), "Cookie": "factory_session=whatever",
                                                   "Origin": f"http://127.0.0.1:{port}", "X-Factory": "decide"}, sent)
            self.assertEqual((code, json.loads(body)), intake.BAD_KEY)
            self.assertNotIn("Set-Cookie", headers)
            self.assertFalse([h for h in headers if h.lower().startswith("access-control-")])
            code, headers, _ = self.post(port, {"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}, method="OPTIONS")
            self.assertEqual(code, 501)                    # no answer to OPTIONS at all, as for every route: no permission is given
            self.assertFalse([h for h in headers if h.lower().startswith("access-control-")])

    def test_a_hosted_floor_says_it_cannot_take_requests_before_looking_at_anything(self):
        port = self.serve(intake.Door("", hosted=True))
        code, _, body = self.post(port, {"Content-Length": "999999"})
        self.assertEqual((code, json.loads(body)), intake.HOSTED)

    def test_only_the_exact_path_is_the_door(self):
        for path in (f"/api/v1/projects/{PROJECT}/requests", f"/api/v1/projects/{PROJECT}/requests/", f"/api/v1/projects/{PROJECT}/requests?x=1"):
            self.assertTrue(app.REQUESTS.fullmatch(path.split("?", 1)[0]), path)
        for path in (f"/api/v1/projects/{PROJECT}/requests/x", f"/api/v1/projects/{PROJECT}/requestsx", f"/api/v1/projects/{PROJECT}/request",
                     f"/api/v1/projects/example-org/requests", f"/api/v1/projects/a/b/c/requests", f"/x/api/v1/projects/{PROJECT}/requests",
                     f"/api/v2/projects/{PROJECT}/requests", f"/api/v1/projects/{PROJECT}/merge"):
            self.assertIsNone(app.REQUESTS.fullmatch(path), path)

    def test_describe_says_whether_intake_is_on_and_nothing_about_keys(self):
        class Fake:
            intake = True

            def describe(self, project):
                return {"project": project}
        self.assertEqual(app.answer(Fake(), f"/api/v1/projects/{PROJECT}/describe", {}), (200, {"project": PROJECT, "intake": "on"}))


if __name__ == "__main__":
    unittest.main()
