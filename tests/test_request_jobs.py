"""Request office, step 1: asking where a request filed through the door stands, and cancelling it (intake.Door.job;
docs/REQUESTS.md). Only the key that filed a request may ask about it or cancel it; the issue is believed only as the
door's own; a refusal asks GitHub nothing; and a request cancelled while it is being built gets nothing pushed or
opened. Against a made-up GitHub; nothing reaches the network."""
import io
import json
import pathlib
import tempfile
import unittest
import urllib.error

from factory import hoppers, intake, keep
import made_up_http as httperror
from test_intake import PROJECT, Projects

ME = "example-owner"                 # the account the server's own token is
REPO_URL = f"https://api.github.com/repos/{PROJECT}"


class JobHub:
    """GitHub for the door's issues, the pull requests built for them, and the builder's runs."""

    def __init__(self):
        self.issues, self.pulls, self.runs, self.asked, self.wrote = {}, [], [], [], []

    def get(self, path):
        self.asked.append(path)
        if path == "":
            return {"archived": False}
        if path.startswith("issues/") and path.split("/")[1].isdigit():
            number = int(path.split("/")[1])
            if number not in self.issues:
                raise httperror.HTTPError(path, 404, "Not Found", {}, io.BytesIO(b""))
            return dict(self.issues[number])
        if path.startswith("pulls?state=all&head="):
            wanted = path.split("head=", 1)[1].split("&", 1)[0].split(":", 1)[1]
            return [dict(p) for p in self.pulls if p["head"]["ref"] == wanted]
        if path.startswith("actions/workflows/factory-builder.yml/runs?status="):
            state = path.split("status=", 1)[1].split("&", 1)[0]
            return {"workflow_runs": [r for r in self.runs if r["status"] == state]}
        if path.startswith("collaborators/") and path.endswith("/permission"):
            return {"permission": "write"}                  # the server's own account, which opens the door's issues, may write
        raise AssertionError(path)

    def pages(self, path, limit):
        self.asked.append(path)
        return [dict(i) for i in self.issues.values() if i["state"] == "open"]

    def _request(self, method, path, body=None, accept=None):
        self.asked.append((method, path))
        self.wrote.append((method, path, body))
        if method == "POST" and path == "issues":
            number = 31 + len([i for i in self.issues if i >= 31])
            self.issues[number] = {"number": number, "title": body["title"], "body": body["body"], "state": "open", "state_reason": None,
                                   "labels": [{"name": n} for n in body.get("labels") or []], "user": {"login": ME},
                                   "repository_url": REPO_URL, "html_url": f"https://github.com/{PROJECT}/issues/{number}"}
            return json.dumps({"number": number}).encode()
        if method == "PATCH" and path.startswith("issues/"):
            self.issues[int(path.split("/")[1])].update(body)
            return b"{}"
        if method == "PATCH" and path.startswith("pulls/"):
            for p in self.pulls:
                if p["number"] == int(path.split("/")[1]):
                    p.update(body)
            return b"{}"
        if method == "DELETE" and "/labels/" in path:
            number, label = int(path.split("/")[1]), path.split("/labels/", 1)[1]
            self.issues[number]["labels"] = [x for x in self.issues[number]["labels"] if x["name"] != label]
            return b"{}"
        if method == "POST" and path.endswith("/comments"):
            return b"{}"
        raise AssertionError((method, path))

    def built(self, item, number=60, state="open", merged=False, labels=()):
        self.pulls.append({"number": number, "state": state, "merged_at": "2026-01-15T12:00:00Z" if merged else None,
                           "head": {"ref": f"factory/item-{item}", "repo": {"full_name": PROJECT}}, "labels": [{"name": n} for n in labels]})


class Jobs(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.place = keep.under(keep.Files(pathlib.Path(self.dir.name)), PROJECT)
        self.key = intake.new_key(self.place, "form")
        self.other = intake.new_key(self.place, "another")
        self.clock = [1_800_000_000.0]
        self.door = intake.Door(PROJECT, self.place, clock=lambda: self.clock[0])
        self.hub = JobHub()
        self.projects = Projects(self.hub)
        # Where an open change stands, as the status report reads it from its events (status.stand): made up here.
        self.door._change = lambda gh, projects, pr: {"number": pr["number"], "labels": [x["name"].lower() for x in pr.get("labels") or []],
                                                     "sent_back": pr.get("sent_back", 0), "stands": pr.get("stands", "waiting"),
                                                     "since": "2027-01-15T12:00:00Z", "draft": False}
        self.number = self.file()

    def file(self, key=None, request_id="form-1"):
        sent = json.dumps({"hopper": "bugs", "title": "Export orders", "body": "From the support form.", "from": "example-form", "id": request_id}).encode()
        code, body, _ = self.door.answer(PROJECT, {"Content-Length": str(len(sent)), "Authorization": f"Bearer {key or self.key}"}, io.BytesIO(sent).read, self.projects)
        self.assertEqual(code, 201, body)
        return body["number"]

    def ask(self, number=None, key=None, cancel=False, project=PROJECT):
        return self.door.job(project, number or self.number, {"Authorization": f"Bearer {key or self.key}"}, self.projects, cancel)

    # ── asking ─────────────────────────────────────────────────────────────────────────────────────────────────────
    def test_each_status_is_worked_out_from_github(self):
        code, body, _ = self.ask()
        self.assertEqual((code, body["status"]), (200, "asked"))
        self.assertIn("waits for a person's go-ahead", body["why"])
        self.hub.runs.append({"status": "in_progress", "display_title": f"build item {self.number}"})
        self.assertEqual(self.ask()[1]["status"], "being built")
        self.hub.runs.clear()
        from unittest import mock
        from factory import builder
        self.hub.issues[self.number]["labels"].append({"name": "factory-go"})
        self.hub.runs.append({"status": "in_progress", "display_title": "build the next item"})       # a run started for no item
        with mock.patch.object(builder, "pick", lambda *a, **k: {"why": "x", "said": {"stopped": "", "full": "", "held": {}}}):
            body = self.ask()[1]
        self.assertEqual(body["status"], "asked")
        self.assertIn("may be building this one or another", body["why"])
        self.hub.runs.clear()
        self.hub.issues[self.number]["labels"] = [x for x in self.hub.issues[self.number]["labels"] if x["name"] != "factory-go"]
        self.hub.built(self.number)
        self.assertEqual((self.ask()[1]["status"], self.ask()[1]["pr"]), ("being built", 60))
        self.hub.pulls[0].update(sent_back=3, stands="sent_back")          # sent back as often as the project allows, no label yet
        self.assertEqual(self.ask()[1]["status"], "stuck")
        self.assertIn("sent back 3 times", self.ask()[1]["why"])               # the bin's own words, as the report gives them
        self.hub.pulls[0].update(sent_back=0, stands="waiting", labels=[{"name": "factory-bin"}])
        self.assertEqual(self.ask()[1]["status"], "stuck")
        self.hub.pulls[0].update(state="closed", merged_at="2026-01-15T12:00:00Z", labels=[])
        self.assertEqual(self.ask()[1]["status"], "done")
        self.hub.pulls.clear()
        self.hub.issues[self.number].update(state="closed", state_reason="not_planned")
        self.assertEqual(self.ask()[1]["status"], "cancelled")
        self.hub.issues[self.number].update(state="closed", state_reason="completed")
        self.assertEqual(self.ask()[1]["status"], "done")

    def test_asked_repeats_the_builders_limits_in_its_own_words_from_one_reading_a_minute(self):
        from unittest import mock
        from factory import builder
        self.hub.issues[self.number]["labels"].append({"name": "factory-go"})               # a person gave the go-ahead
        mine = f"{ME}#" + intake.requester_key(intake.hashed(self.key))
        self.assertEqual(hoppers.requester(self.hub.issues[self.number]), mine)
        scans = []
        theirs = "no new request of this requester's is started while 3 of their requests' built changes are in the bin (#70, #71, #72)"

        def pick(*a, **k):
            scans.append(1)
            return {"why": "x", "said": said}
        for said, words in (({"stopped": "", "full": "", "held": {mine: theirs}}, "no new request of yours is started while 3 of your requests' built changes"),
                            ({"stopped": "no new item is started for anybody: 10 of the builder's items", "full": "", "held": {}}, "for anybody")):
            with self.subTest(words=words), mock.patch.object(builder, "pick", pick):
                scans.clear()
                self.clock[0] += intake.LIMIT_SECONDS + 1                                   # a fresh reading
                for _ in range(5):
                    code, body, _ = self.ask()
                    self.assertEqual((code, body["status"]), (200, "asked"))
                    self.assertIn(words, body["why"])
                self.assertEqual(len(scans), 1)                                              # five asks in the minute: one scan
                self.clock[0] += intake.LIMIT_SECONDS + 1
                self.ask()
                self.assertEqual(len(scans), 2)
        # Another requester's limit is never handed out, nor named.
        self.clock[0] += intake.LIMIT_SECONDS + 1
        with mock.patch.object(builder, "pick", lambda *a, **k: {"why": "x", "said": {"stopped": "", "full": "", "held": {"alice": theirs}}}):
            why = self.ask()[1]["why"]
        self.assertIn("in turn between requesters", why)
        self.assertNotIn("#70", why)

    def test_filing_is_not_held_up_by_a_slow_status_read(self):
        import threading
        import time
        from unittest import mock
        from factory import builder
        self.hub.issues[self.number]["labels"].append({"name": "factory-go"})
        going, release = threading.Event(), threading.Event()

        def slow(*a, **k):
            going.set()
            release.wait(5)
            return {"why": "", "limit": False}
        with mock.patch.object(builder, "pick", slow):
            asker = threading.Thread(target=self.ask)
            asker.start()
            self.assertTrue(going.wait(5))                                                    # the ask is in its slow reading
            started = time.monotonic()
            self.file(request_id="while-asking")                                             # filing goes ahead meanwhile
            self.assertLess(time.monotonic() - started, 2)
            release.set()
            asker.join(5)

    def test_only_the_key_that_filed_it_may_ask_and_a_refusal_asks_github_nothing(self):
        mine = self.file(self.other, "other-1")
        before = len(self.hub.asked)
        for number, key, project in ((mine, self.key, PROJECT),                     # another key's request
                                     (999, self.key, PROJECT),                      # one nobody filed
                                     (self.number, intake.PREFIX + "A" * 43, PROJECT),     # no such key
                                     (self.number, self.key, "example-org/other")):          # another project
            with self.subTest(number=number, project=project):
                self.assertEqual(self.ask(number, key, project=project)[:2], intake.BAD_KEY)
        self.assertEqual(len(self.hub.asked), before)                                # GitHub was not asked at all
        intake.revoke(self.place, "form")
        self.assertEqual(self.ask()[:2], intake.BAD_KEY)                              # a revoked key's record goes with it
        self.assertEqual(len(self.hub.asked), before)

    def test_a_key_revoked_before_the_lock_is_taken_is_refused(self):
        from unittest import mock
        real, calls = intake.keys_of, []

        def gone_the_second_time(place):
            calls.append(1)
            return real(place) if len(calls) == 1 else []
        before = len(self.hub.asked)
        with mock.patch.object(intake, "keys_of", gone_the_second_time):
            self.assertEqual(self.ask()[:2], intake.BAD_KEY)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(self.hub.asked), before)

    def test_asking_has_its_own_allowance(self):
        for _ in range(intake.ASKS_PER_HOUR):
            self.assertEqual(self.ask()[0], 200)
        before = len(self.hub.asked)
        code, body, more = self.ask()
        self.assertEqual((code, body), (429, intake.ASK_ALLOWANCE))
        self.assertEqual(more[0][0], "Retry-After")
        self.assertEqual(len(self.hub.asked), before)

    def test_the_issue_is_believed_only_as_the_doors_own(self):
        issue = self.hub.issues[self.number]
        for change in ({"user": {"login": "somebody-else"}},                                        # not the server's account
                       {"repository_url": "https://api.github.com/repos/example-org/elsewhere"},    # moved to another repository
                       {"body": issue["body"].replace(intake.token_line(intake.request_token(intake.hashed(self.key), "form-1")), "")},   # its token taken out
                       {"body": "Somebody's words.\n" + issue["body"]},                             # the mark no longer first
                       {"pull_request": {"url": "x"}}):                                             # a pull request
            with self.subTest(change=str(change)[:50]):
                self.hub.issues[self.number] = {**issue, **change}
                self.assertEqual(self.ask()[:2], intake.GONE)
                self.assertEqual(self.ask(cancel=True)[:2], intake.GONE)
                self.assertEqual(self.hub.issues[self.number].get("state"), "open")        # nothing done
        self.hub.issues.pop(self.number)
        self.assertEqual(self.ask()[:2], intake.GONE)                                         # deleted

    def test_where_the_count_cannot_be_written_down_nothing_is_asked_of_github(self):
        from unittest import mock
        real = self.place.save

        def refused(name, text):
            if name == intake.STATE:
                raise keep.KeepError("full")
            return real(name, text)
        before = len(self.hub.asked)
        with mock.patch.object(self.place, "save", refused):
            for _ in range(intake.ASKS_PER_HOUR + 10):
                self.assertEqual(self.ask()[:2], intake.UNSAVED)
                self.assertEqual(self.ask(cancel=True)[:2], intake.UNSAVED)
        self.assertEqual(len(self.hub.asked), before)
        self.assertEqual(self.hub.issues[self.number]["state"], "open")

    def test_a_state_that_cannot_be_read_or_understood_asks_github_nothing_and_is_not_written_over(self):
        found = list(pathlib.Path(self.dir.name).rglob(intake.STATE))
        self.assertEqual(len(found), 1)
        before = len(self.hub.asked)
        for bad in (b"{not json", b"[1]"):
            found[0].write_bytes(bad)
            self.assertEqual(self.ask()[:2], intake.UNSAVED)
            self.assertEqual(self.ask(cancel=True)[:2], intake.UNSAVED)
            self.assertEqual(found[0].read_bytes(), bad)
        self.assertEqual(len(self.hub.asked), before)

    def test_good_asks_are_not_counted_as_refused_keys(self):
        for _ in range(intake.FLOOD + 10):                                   # more good asks in a minute than refusals allowed
            self.assertEqual(self.ask()[0], 200)
        self.assertEqual(self.ask(key=intake.PREFIX + "A" * 43)[:2], intake.BAD_KEY)      # a wrong key: told it is wrong, not "too many"
        self.assertEqual(self.ask()[0], 200)

    def test_where_the_servers_own_account_cannot_be_read_it_says_so(self):
        def no_login():
            raise urllib.error.URLError("down")
        self.projects.login = no_login
        self.assertEqual(self.ask()[:2], intake.NO_ACCOUNT)
        self.projects.login = lambda: {}
        self.assertEqual(self.ask(cancel=True)[:2], intake.NO_ACCOUNT)
        self.assertEqual(self.hub.issues[self.number]["state"], "open")

    # ── cancelling ─────────────────────────────────────────────────────────────────────────────────────────────────
    def test_a_waiting_request_is_closed_as_not_planned_and_its_go_ahead_taken_off(self):
        self.hub.issues[self.number]["labels"].append({"name": "factory-go"})
        code, body, _ = self.ask(cancel=True)
        self.assertEqual((code, body["status"]), (200, "cancelled"))
        issue = self.hub.issues[self.number]
        self.assertEqual((issue["state"], issue["state_reason"]), ("closed", "not_planned"))
        self.assertNotIn("factory-go", [x["name"] for x in issue["labels"]])
        self.assertEqual(self.ask(cancel=True)[1]["status"], "cancelled")                    # twice: the same
        self.assertEqual(self.ask()[1]["status"], "cancelled")

    def test_once_a_pull_request_exists_only_an_owners_key_may_cancel(self):
        self.hub.built(self.number)
        self.assertEqual(self.ask(cancel=True)[:2], intake.NOT_YOURS_NOW)
        self.assertEqual(self.hub.issues[self.number]["state"], "open")                      # nothing done
        record = json.loads(self.place.load(intake.KEYS))
        for k in record["keys"]:
            if k["label"] == "form":
                k["kind"] = "own"                                                            # (an owner's key: made so in a later version)
        self.place.save(intake.KEYS, json.dumps(record))
        code, body, _ = self.ask(cancel=True)
        self.assertEqual((code, body["status"]), (200, "cancelled"))
        self.assertEqual(self.hub.pulls[0]["state"], "closed")
        self.assertFalse([w for w in self.hub.wrote if w[0] == "DELETE" and "git/refs" in w[1]])        # its branch is left
        for odd in ("OWN", "own ", ["own"]):                                                 # exactly the word, or ordinary
            with self.subTest(odd=odd):
                for k in record["keys"]:
                    if k["label"] == "form":
                        k["kind"] = odd
                self.place.save(intake.KEYS, json.dumps(record))
                self.hub.pulls[0]["state"] = "open"
                self.hub.issues[self.number].update(state="open", state_reason=None)          # (not cancelled already)
                self.assertEqual(self.ask(cancel=True)[:2], intake.NOT_YOURS_NOW)

    def test_a_pull_request_opened_after_a_cancel_is_closed_by_cancelling_again(self):
        self.assertEqual(self.ask(cancel=True)[1]["status"], "cancelled")          # waiting: cancelled
        self.hub.built(self.number, labels=("factory-bin",))                      # then opened as a build ended, and binned
        self.assertEqual(self.ask()[1]["status"], "being built")
        code, body, _ = self.ask(cancel=True)                                       # an ordinary key: finishing its own cancel
        self.assertEqual((code, body["status"]), (200, "cancelled"))
        self.assertEqual(self.hub.pulls[0]["state"], "closed")

    def test_a_request_a_person_closed_with_its_pull_request_left_open_is_not_the_keys_to_finish(self):
        self.hub.built(self.number)
        self.hub.issues[self.number].update(state="closed", state_reason="not_planned")      # a person's doing, not the door's
        self.assertEqual(self.ask(cancel=True)[:2], intake.NOT_YOURS_NOW)
        self.assertEqual(self.hub.pulls[0]["state"], "open")

    def test_two_cancels_at_the_same_moment_say_cancelled_once(self):
        issue = dict(self.hub.issues[self.number])                         # both read it open, before either closed it
        for _ in range(2):
            self.door._close_all(self.hub, {"builder": {}}, issue, self.number)
        said = [w for w in self.hub.wrote if w[0] == "POST" and w[1] == f"issues/{self.number}/comments"]
        self.assertEqual(len(said), 1)

    def test_what_was_said_cancelled_is_forgotten_with_the_ids(self):
        self.door._close_all(self.hub, {"builder": {}}, dict(self.hub.issues[self.number]), self.number)
        self.assertIn(self.number, self.door._said_cancelled)
        self.clock[0] += intake.KEPT_DAYS * 86400 + 1
        self.hub.issues[998] = {**self.hub.issues[self.number], "number": 998, "state": "open"}
        self.door._close_all(self.hub, {"builder": {}}, dict(self.hub.issues[998]), 998)
        self.assertNotIn(self.number, self.door._said_cancelled)                    # past KEPT_DAYS: gone
        self.assertIn(998, self.door._said_cancelled)
        from unittest import mock
        with mock.patch.object(intake, "SAID_MOST", 3):
            for n in range(900, 906):
                self.hub.issues[n] = {**self.hub.issues[self.number], "number": n, "state": "open"}
                self.door._close_all(self.hub, {"builder": {}}, dict(self.hub.issues[n]), n)
        self.assertLessEqual(len(self.door._said_cancelled), 3)                       # and bounded

    def test_done_is_never_cancelled(self):
        self.hub.built(self.number, state="closed", merged=True)
        self.assertEqual(self.ask(cancel=True)[:2], intake.DONE)
        self.hub.pulls.clear()
        self.hub.issues[self.number].update(state="closed", state_reason="completed")
        self.assertEqual(self.ask(cancel=True)[:2], intake.DONE)

    def test_cancelled_is_said_only_when_no_pull_request_is_open(self):
        record = json.loads(self.place.load(intake.KEYS))
        record["keys"][0]["kind"] = "own"
        self.place.save(intake.KEYS, json.dumps(record))
        self.hub.built(self.number)
        real = self.hub._request

        def stubborn(method, path, body=None, accept=None):
            if method == "PATCH" and path.startswith("pulls/"):
                return b"{}"                                                                 # GitHub says yes and keeps it open
            return real(method, path, body, accept)
        self.hub._request = stubborn
        code, body, _ = self.ask(cancel=True)
        self.assertEqual(code, 502)
        self.assertIn("pull request #60 is still open", body["error"])
        self.assertEqual(self.ask()[1]["status"], "being built")                             # its issue closed, its pull request open


class ReadAsTheReportReadsIt(unittest.TestCase):
    """With the status report's own reading of the open change (events.export, status.stand), not a stand-in."""

    file, ask = Jobs.file, Jobs.ask

    def setUp(self):
        Jobs.setUp(self)
        del self.door._change                                            # the real one
        hub = self.hub
        real_get, sha = hub.get, "b" * 40

        def get(path):
            if path.startswith("pulls/") and path.split("/")[1].isdigit():
                pr = next(p for p in hub.pulls if p["number"] == int(path.split("/")[1]))
                return {"title": "Built", "created_at": "2027-01-15T12:00:00Z", "updated_at": "2027-01-15T12:00:00Z", "html_url": "u", "draft": False,
                        "user": {"login": "github-actions[bot]", "type": "Bot"}, "base": {"ref": "main"}, "merged_at": None, "closed_at": None,
                        **pr, "head": {**pr["head"], "sha": sha}}
            if path.startswith("commits/") and ("/check-runs" in path):
                return {"check_runs": []}
            if path.startswith("commits/") and "/status" in path:
                return {"statuses": []}
            return real_get(path)
        hub.get = get
        hub.pages = lambda path, limit: [{"sha": sha, "commit": {"committer": {"date": "2027-01-15T12:00:00Z"}}}] if path.endswith("/commits") else []

    def test_status_with_the_reports_reading(self):
        self.hub.built(self.number)
        code, body, _ = self.ask()
        self.assertEqual((code, body["status"], body["pr"]), (200, "being built", 60))
        self.hub.pulls[0]["labels"] = [{"name": "factory-bin"}]
        self.assertEqual(self.ask()[1]["status"], "stuck")


class StoppedPartWay(Jobs):
    """A cancel that GitHub stops part-way, once the issue is closed: what is left is read back and named (502)."""

    def test_a_cancel_stopped_after_the_issue_was_closed_names_what_is_still_open(self):
        record = json.loads(self.place.load(intake.KEYS))
        record["keys"][0]["kind"] = "own"
        self.place.save(intake.KEYS, json.dumps(record))
        self.hub.built(self.number)
        real = self.hub._request

        def fails_on_the_pull_request(method, path, body=None, accept=None):
            if method == "PATCH" and path.startswith("pulls/"):
                raise httperror.HTTPError(path, 500, "Server Error", {}, io.BytesIO(b""))
            return real(method, path, body, accept)
        self.hub._request = fails_on_the_pull_request
        code, body, _ = self.ask(cancel=True)
        self.assertEqual(code, 502)
        self.assertIn("pull request #60 is still open", body["error"])
        self.assertEqual(self.hub.issues[self.number]["state"], "closed")

    def test_where_even_the_read_back_fails_it_says_cancelling_was_begun(self):
        real_get = self.hub.get
        calls = []

        def get(path):
            if path.startswith("pulls?state=all"):
                calls.append(path)
                if len(calls) > 1:
                    raise urllib.error.URLError("down")
            return real_get(path)
        self.hub.get = get
        code, body, _ = self.ask(cancel=True)
        self.assertEqual(code, 502)
        self.assertIn("Cancelling was begun", body["error"])
        self.assertEqual(self.hub.issues[self.number]["state"], "closed")


class Served(unittest.TestCase):
    """Through the app's own server: the two routes take the key and nothing else, under any address."""

    def test_asked_and_cancelled_through_the_server_with_no_cookie_and_no_cross_origin_permission(self):
        import http.client
        import http.server
        import threading
        from factory import app
        jobs = Jobs("test_each_status_is_worked_out_from_github")
        jobs.setUp()
        self.addCleanup(jobs.doCleanups)
        handler = app.handler(jobs.projects, b"<html></html>", door=jobs.door)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def call(method, path, headers):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
            conn.request(method, path, headers=headers)
            answer = conn.getresponse()
            got = (answer.status, dict(answer.getheaders()), json.loads(answer.read() or b"null"))
            conn.close()
            return got
        route = f"/api/v1/projects/{PROJECT}/requests/{jobs.number}"
        code, headers, body = call("GET", route, {"Authorization": f"Bearer {jobs.key}", "Host": "requests.example.com"})
        self.assertEqual((code, body["status"]), (200, "asked"))
        self.assertFalse([h for h in headers if h.lower().startswith("access-control-")])
        code, _, body = call("GET", route, {"Cookie": "factory_session=whatever", "Host": "requests.example.com"})
        self.assertEqual((code, body), intake.BAD_KEY)                                       # a session's cookie is no key
        code, _, body = call("POST", route + "/cancel", {"Authorization": f"Bearer {jobs.key}", "Content-Length": "0"})
        self.assertEqual((code, body["status"]), (200, "cancelled"))


class BuiltWhileCancelled(unittest.TestCase):
    """The record job asks the rule, then pushes: a request cancelled in between gets nothing pushed or opened."""

    def test_the_record_job_looks_at_the_issue_just_before_it_pushes_and_after_it_opens(self):
        from factory import builder
        gh = type("G", (), {})()
        state = {"state": "open"}
        gh.get = lambda path: {"number": 3, "state": state["state"]}
        self.assertFalse(builder.closed(gh, 3))
        state["state"] = "closed"
        self.assertTrue(builder.closed(gh, 3))

        def gone(path):
            raise httperror.HTTPError(path, 404, "Not Found", {}, io.BytesIO(b""))
        gh.get = gone
        self.assertIsNone(builder.closed(gh, 3))                                             # not to be read: not known, never "closed"


if __name__ == "__main__":
    unittest.main()
