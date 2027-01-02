"""Where GitHub's deliveries arrive (factory/github_events.py): what is refused, what is dropped, what little is kept,
and what is said. Every secret, number and name here is made up."""
import base64
import contextlib
import hashlib
import hmac
import io
import json
import os
import pathlib
import sys
import types
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import made_up_aws  # noqa: E402
from factory import github_events as ge  # noqa: E402
from factory import secret, served, signin, store  # noqa: E402

SECRET, NEXT = "made-up-webhook-secret-" + "a" * 20, "made-up-webhook-secret-" + "b" * 20
OURS, THEIRS, APP, SHOP, NUMBER = 7001, 7002, 4242, "example/shop", 101
HOST = "floor.example.com"
PRIVATE = ("example", "shop", "101", "7001", "7002", "A private title", "somebody", "11111111-", SECRET, NEXT)      # what no log line may hold


def guid(n=1):
    return f"11111111-1111-1111-1111-{n:012d}"


def event(installation=OURS, repository=(SHOP, NUMBER), action="edited", **more):
    return {"action": action, "sender": {"login": "somebody", "id": 5, "title": "A private title"},
            **({"installation": {"id": installation}} if installation is not None else {}),
            **({"repository": {"id": repository[1], "full_name": repository[0], "private": True}} if repository else {}), **more}


def repos(*found):
    return [{"id": number, "full_name": name} for name, number in found]


# One delivery of each kind that marks something, and whether it says who may see the project may have changed.
MARKS = [("pull_request", event(action="synchronize"), False), ("pull_request_review", event(action="submitted"), False), ("issues", event(action="labeled"), False),
         ("issue_comment", event(action="created", comment={"body": "<!-- independent-review sha=1 verdict=pass -->"}), False), ("push", event(ref="refs/heads/main"), False),
         ("status", event(state="success"), False), ("check_suite", event(action="completed"), False), ("workflow_run", event(action="completed"), False),
         ("repository", event(action="renamed"), False), ("repository", event(action="privatized"), True), ("repository", event(action="transferred"), True),
         ("installation", event(repository=None, action="deleted", repositories=repos((SHOP, NUMBER))), True),
         ("installation", event(repository=None, action="suspend", repositories=repos((SHOP, NUMBER))), True),
         ("installation_repositories", event(repository=None, action="removed", repositories_removed=repos((SHOP, NUMBER))), True)]


def headers_for(name, body, key=SECRET, n=1, **more):
    return {"x-github-event": name, "x-github-delivery": guid(n), "x-hub-signature-256": "sha256=" + hmac.new(key.encode(), body, hashlib.sha256).hexdigest(),
            "x-github-hook-installation-target-id": str(APP), "x-github-hook-installation-target-type": "integration", **more}


class Endpoint:
    def __init__(self, installations=(OURS,), secrets=(SECRET,)):
        self.at, self.said = [1_800_000_000.0], []
        self.records, self.marks = store.Memory(lambda: self.at[0]), store.Memory(lambda: self.at[0])
        self.records.put(served.key(SHOP), served.record(SHOP, NUMBER, "always", False, None))
        self.door = ge.Door(secrets, installations, APP, served.Listed(self.records, clock=lambda: self.at[0]), self.marks, self.said.append, lambda: self.at[0])

    def send(self, name, what, **how):
        body = what if isinstance(what, bytes) else json.dumps(what).encode()
        return self.door.take("POST", headers_for(name, body, **how), body)

    def kept(self):
        return {key: json.loads(one["value"]) for key, one in self.marks.held.items()}


class WhatIsMarked(unittest.TestCase):
    def test_each_kind_marks_that_something_happened_and_nothing_of_what(self):
        for name, what, moved in MARKS:
            with self.subTest(name=name, action=what["action"]):
                floor = Endpoint()
                self.assertEqual((floor.send(name, what), floor.said), (202, [ge.KEPT]))
                mark = {"at": floor.at[0]}
                self.assertEqual(floor.kept(), {f"seen/{guid()}": {}, f"news/{NUMBER}": mark, **({f"moved/{NUMBER}": mark} if moved else {})})
                self.assertEqual({one["until"] - floor.at[0] for one in floor.marks.held.values()}, {86_400})      # each for a day

    def test_what_changes_nothing_on_a_floor_marks_nothing(self):
        for name, what in (("workflow_run", event(action="requested")), ("workflow_run", event(action="in_progress")), ("check_suite", event(action="requested")),
                           ("issue_comment", event(action="created", comment={"body": "Thanks."})), ("issue_comment", event(action="created")), ("star", event(action="created")),
                           ("installation", event(repository=None, action="created", repositories=repos((SHOP, NUMBER)))),
                           ("installation", event(repository=None, action="deleted")), ("installation_repositories", event(repository=None, action="added", repositories_added=repos((SHOP, NUMBER))))):
            floor = Endpoint()
            self.assertEqual((floor.send(name, what), floor.said, floor.kept()), (202, [ge.NO_USE], {}), (name, what["action"]))

    def test_the_numbers_a_delivery_was_about_are_kept_and_nothing_else_of_it(self):
        sha, private = "c" * 40, {"title": "A private title", "user": {"login": "somebody"}, "head": {"ref": "a-private-branch"}}
        for name, what, wanted in (("pull_request", event(pull_request={"number": 7, **private}), {"changes": [7]}), ("pull_request_review", event(pull_request={"number": 7, **private}), {"changes": [7]}),
                                   ("issues", event(issue={"number": 8, **private}), {"changes": [8]}), ("status", event(sha=sha, description="A private title"), {"commits": [sha]}),
                                   ("check_suite", event(action="completed", check_suite={"head_sha": sha, **private}), {"commits": [sha]}),
                                   ("workflow_run", event(action="completed", workflow_run={"id": 9, "head_sha": sha, "display_title": "A private title"}), {"commits": [sha], "runs": [9]})):
            floor = Endpoint()
            floor.send(name, what)
            now = floor.at[0]
            self.assertEqual(floor.kept()[f"what/{NUMBER}"], {"from": now, **{kind: [[one, now] for one in wanted.get(kind, [])] for kind in ("changes", "commits", "runs")}}, name)
            self.assertFalse([word for word in ("private", "somebody", "shop") if word in json.dumps(floor.kept())], name)

    def test_what_is_not_such_a_number_is_dropped_whole_and_only_that_it_came_is_marked(self):
        bad = ("7", "A private title", 7.0, True, -1, 0, 10 ** 18, None, [7], {"n": 7}, "C" * 40, "c" * 39, "c" * 40 + "\n")
        for value in bad:
            for name, what in (("pull_request", event(pull_request={"number": value})), ("issues", event(issue={"number": value})), ("status", event(sha=value)),
                               ("workflow_run", event(action="completed", workflow_run={"id": 9, "head_sha": value})), ("workflow_run", event(action="completed", workflow_run={"id": value, "head_sha": "c" * 40}))):
                floor = Endpoint()
                self.assertEqual(floor.send(name, what), 202)
                self.assertEqual(set(floor.kept()), {f"seen/{guid()}", f"news/{NUMBER}"}, (name, value))
        for about in ({"titles": ["A private title"]}, {"changes": 7}, {"changes": [7], "note": []}, ["changes"], {"commits": ["c" * 40, "somebody"]}):      # (whoever calls it)
            self.assertEqual(ge.news.numbers_of(about), {}, about)

    def test_what_cannot_be_said_in_numbers_begins_it_afresh(self):
        floor, main = Endpoint(), {"id": NUMBER, "full_name": SHOP, "default_branch": "main"}
        for n, (name, what, changes) in enumerate((("issues", event(issue={"number": 8}), 1), ("push", event(repository=None, ref="refs/heads/change-7", after="c" * 40), 1),
                                                   ("push", event(repository=None, ref="refs/heads/main", after="c" * 40), 0), ("issues", event(issue={"number": 9}), 1)), 1):
            floor.at[0] += 5
            floor.send(name, {**what, "repository": what.get("repository") or main}, n=n)
            kept = floor.kept()[f"what/{NUMBER}"]
            self.assertEqual(len(kept.get("changes", [])), changes, name)
        self.assertEqual(kept["from"], floor.at[0] - 5)

    def test_the_numbers_are_kept_a_short_while_and_not_many_and_two_at_once_are_both_kept(self):
        marks, news = store.Memory(lambda: 5000.0), ge.news
        read = news.News(marks, clock=lambda: 5000.0)
        for n in range(1, news.MOST + 51):
            news.leave(marks, 1, 1000.0 + n, about={"changes": [n]})
        self.assertEqual(len(marks.get("what/1").value["changes"]), news.MOST)
        self.assertIsNone(read.numbers_since(1, 1049.0))                          # not all that came since then is there
        self.assertEqual(len(read.numbers_since(1, 1051.0)["changes"]), news.MOST)
        news.leave(marks, 1, 4000.0, about={"changes": [7]})
        self.assertEqual(marks.get("what/1").value, {"from": 4000.0 - news.WHILE, "changes": [[7, 4000.0]], "commits": [], "runs": []})
        real, once = marks.put_if, [True]

        def beaten(*a, **k):
            if once:
                once.clear()
                news.leave(marks, 1, 4001.0, about={"changes": [8]})
            return real(*a, **k)
        with mock.patch.object(marks, "put_if", beaten):
            news.leave(marks, 1, 4002.0, about={"changes": [9]})
        self.assertEqual(read.numbers_since(1, 3999.0)["changes"], {7, 8, 9})
        with mock.patch.object(marks, "put_if", lambda *a, **k: None):            # always beaten: nothing is told, rather than something left out
            news.leave(marks, 1, 4003.0, about={"changes": [10]})
        self.assertEqual(marks.get("what/1").value, {"from": 4003.0})
        with mock.patch.object(marks, "put_if", side_effect=store.StoreError("made up")), self.assertRaises(store.StoreError):
            news.leave(marks, 1, 4004.0, about={"changes": [11]})                 # the numbers cannot be written: that something came is marked all the same
        self.assertEqual([marks.get(name).value for name in ("news/1", "what/1")], [{"at": 4004.0}, {"from": 4004.0}])
        for wrong in ({"from": 1.0, "changes": [["A title", 2.0]]}, {"from": 1.0, "changes": "7"}, {"from": "1"}, {}):
            marks.put("what/1", wrong)
            self.assertIsNone(read.numbers_since(1, 5.0))

    def test_a_record_edited_into_an_ordinary_comment_is_marked(self):
        floor = Endpoint()
        floor.send("issue_comment", event(comment={"body": "Never mind."}, changes={"body": {"from": "<!-- independent-review sha=1 verdict=pass -->"}}))
        self.assertEqual(floor.said, [ge.KEPT])


class WhatIsRefused(unittest.TestCase):
    def refused(self, method="POST", body=b"{}", **headers):
        floor = Endpoint()
        given = {k: v for k, v in {**headers_for("push", body), **headers}.items() if v is not None}
        self.assertEqual(floor.door.take(method, given, body), 400)
        self.assertEqual((floor.said, floor.kept()), ([ge.REFUSED], {}))        # one count, always the same; nothing marked

    def test_everything_not_signed_or_not_in_form_is_refused_alike_and_marks_nothing(self):
        for name in ("x-github-event", "x-github-delivery", "x-hub-signature-256"):
            self.refused(**{name: None})
        self.refused(method="GET")
        self.refused(method="PUT")
        self.refused(origin="https://" + HOST)
        self.refused(origin="")
        self.refused(**{"x-github-delivery": "not-a-guid"})
        self.refused(**{"x-github-event": "push\npush"})
        self.refused(body=b"x" * (ge.LARGEST + 1))                               # (signed, and still not taken)
        good = headers_for("push", b"{}")["x-hub-signature-256"]
        for wrong in ("sha256=" + "0" * 64, good.upper(), good[7:], good[:-1], good + "0", " " + good, "sha1=" + "0" * 40, "sha256=" + "é" * 64):
            self.refused(**{"x-hub-signature-256": wrong})
        old = "sha1=" + hmac.new(SECRET.encode(), b"{}", hashlib.sha1).hexdigest()
        self.refused(**{"x-hub-signature-256": None, "x-hub-signature": old})    # the older header is never looked at

    def test_the_signature_is_over_the_exact_bytes_and_is_checked_before_anything_is_read_as_json(self):
        floor, body = Endpoint(), json.dumps(event()).encode()
        self.assertEqual(floor.door.take("POST", headers_for("push", body), body + b" "), 400)
        with mock.patch.object(ge.json, "loads", side_effect=AssertionError("read before it was checked")):
            self.assertEqual(floor.door.take("POST", headers_for("push", body, key=NEXT), body), 400)

    def test_it_is_compared_in_constant_time_with_every_secret_held(self):
        floor, compared = Endpoint(secrets=(SECRET, NEXT)), []
        real = hmac.compare_digest
        with mock.patch.object(ge.hmac, "compare_digest", lambda a, b: compared.append(1) or real(a, b)):
            self.assertEqual(floor.send("push", event(), key=SECRET), 202)
        self.assertEqual(len(compared), 2)
        self.assertEqual(floor.send("push", event(), key=NEXT, n=2), 202)         # either, while one is being changed
        self.assertEqual(floor.said, [ge.KEPT, ge.KEPT])
        self.assertEqual(Endpoint().send("push", event(), key=NEXT), 400)

    def test_signed_bytes_that_are_no_delivery_are_dropped(self):
        for body in (b"", b"[]", b"null", b"not json", b"\xff", b"[" * 100_000, b'{"installation": 7001}', b'{"installation": {"id": "7001"}}', b'{"installation": {"id": true}}'):
            floor = Endpoint(installations=(OURS, 1))
            self.assertEqual((floor.send("push", body), floor.said, floor.kept()), (202, [ge.UNLISTED], {}), body[:40])


class TheList(unittest.TestCase):
    def test_an_installation_not_on_the_list_leaves_one_count_and_nothing_else_whatever_it_sends(self):
        everything = [(name, {**what, "installation": {"id": THEIRS}}) for name, what, _ in MARKS]
        everything += [("github_app_authorization", event(installation=None, repository=None, action="revoked"))]      # (it names no installation, so it is on no list)
        self.assertEqual({name for name, _ in everything}, set(ge.EVENTS) | set(ge.INSTALLED) | {"github_app_authorization"})
        for name, what in everything:
            floor = Endpoint()
            with mock.patch.object(ge.Door, "about", side_effect=AssertionError("cut into fields")), mock.patch.object(floor.records, "get", side_effect=AssertionError("looked up")):
                self.assertEqual((floor.send(name, what), floor.said, floor.kept()), (202, [ge.UNLISTED], {}), name)

    def test_somebody_else_installing_the_app_is_counted_apart_and_still_names_nobody(self):
        floor = Endpoint()
        self.assertEqual(floor.send("installation", event(installation=THEIRS, repository=None, action="created")), 202)
        self.assertEqual((floor.said, floor.kept()), ([ge.STRANGER], {}))

    def test_a_list_that_is_missing_empty_or_not_whole_is_no_list_and_drops_the_owners_own(self):
        for text in (None, "", " ", ",", "all", "*", "7001,", "7001,all", "7001;7002", "-7001", "07001", "7001.0", "7001 7002"):
            self.assertEqual(ge.listed(text), frozenset(), text)
            floor = Endpoint(installations=ge.listed(text))
            self.assertEqual((floor.send("push", event()), floor.said, floor.kept()), (202, [ge.UNLISTED], {}), text)
        self.assertEqual(ge.listed("7001, 7003"), {7001, 7003})

    def test_there_is_no_way_to_be_open_to_everybody(self):
        # The list may be taken away only by a reviewed change of its own, once customers have been told. Until then
        # a floor whose settings do not give one drops everything, and nothing else in the settings changes that.
        env = {"FACTORY_HOSTED": "https://" + HOST, "FACTORY_STORE": "dynamodb://factory-floor", "FACTORY_GITHUB_NEWS": "dynamodb://factory-inbox", "FACTORY_GITHUB_APP": str(APP),
               "FACTORY_GITHUB_SECRET_FROM": "floor/github-webhook", "AWS_REGION": "eu-west-2", "FACTORY_GITHUB_OPEN": "1", "FACTORY_OPEN_TO_CUSTOMERS": "1"}
        door, _ = ge.door_from(env, say=lambda text: None, fetch=lambda named, environ: SECRET)
        self.assertEqual(door.installations, frozenset())

    def test_nothing_in_a_delivery_widens_it(self):
        floor = Endpoint()
        for n, more in enumerate(({"installations": [OURS]}, {"FACTORY_GITHUB_INSTALLATIONS": "7002"}, {"allow": THEIRS}, {"repositories": repos((SHOP, NUMBER))}), 1):
            floor.send("installation", event(installation=THEIRS, action="created", **more), n=n)
            floor.send("push", event(installation=THEIRS, **more), n=n + 50)
        self.assertEqual((floor.kept(), floor.door.installations), ({}, {OURS}))

    def test_what_is_listed_and_not_served_here_leaves_one_count(self):
        for name, number in (("example/other", 102), (SHOP, 102), ("../..", NUMBER), ("", NUMBER)):      # (another repository at a served one's name is not it)
            floor = Endpoint()
            self.assertEqual((floor.send("push", event(repository=(name, number))), floor.said, floor.kept()), (202, [ge.UNSERVED], {}))
        floor = Endpoint()
        floor.records.delete(served.key(SHOP))
        floor.send("push", event())
        self.assertEqual(floor.said, [ge.UNSERVED])

    def test_only_what_was_sent_for_this_very_app(self):
        for wrong in ({"x-github-hook-installation-target-id": "4243"}, {"x-github-hook-installation-target-type": "repository"}, {"x-github-hook-installation-target-id": None}):
            floor, body = Endpoint(), json.dumps(event()).encode()
            given = {k: v for k, v in headers_for("push", body, **wrong).items() if v is not None}
            self.assertEqual((floor.door.take("POST", given, body), floor.said, floor.kept()), (202, [ge.NOT_APP], {}))


class SentAgain(unittest.TestCase):
    def test_a_delivery_that_came_before_is_dropped_and_marks_nothing_new(self):
        floor = Endpoint()
        floor.send("push", event())
        was = floor.kept()
        floor.at[0] += 3600
        self.assertEqual((floor.send("push", event()), floor.said[-1], floor.kept()), (202, ge.AGAIN, was))
        body = json.dumps(event()).encode()
        floor.door.take("POST", {**headers_for("push", body), "x-github-delivery": guid().upper()}, body)      # the same id, in capitals
        self.assertEqual(floor.said[-1], ge.AGAIN)

    def test_a_table_that_cannot_be_written_is_answered_503_and_said(self):
        floor = Endpoint()
        with mock.patch.object(floor.marks, "get", side_effect=store.Unreachable("no")):
            self.assertEqual((floor.send("push", event()), floor.said, floor.kept()), (503, [ge.NOT_KEPT], {}))
        floor.at[0] += served.CACHE_SECONDS + 1
        with mock.patch.object(floor.records, "get", side_effect=store.Unreachable("no")):
            self.assertEqual((floor.send("push", event()), floor.said[-1], floor.kept()), (503, ge.NOT_KEPT, {}))      # (nothing was remembered: sent again by hand, it is taken)
        self.assertEqual((floor.send("push", event()), floor.said[-1]), (202, ge.KEPT))


    def test_a_delivery_cut_short_anywhere_leaves_its_marks_when_it_is_sent_again(self):
        gone = event(action="privatized")
        for good in range(3):                                                    # the store fails at the first, the second and the third thing written
            floor, wrote = Endpoint(), []
            real = floor.marks.put

            def put(key, *a, **k):
                if len(wrote) == good:
                    raise store.Unreachable("no")
                wrote.append(key)
                return real(key, *a, **k)
            with mock.patch.object(floor.marks, "put", put):
                self.assertEqual((floor.send("repository", gone), floor.said), (503, [ge.NOT_KEPT]))
            self.assertNotIn("seen/" + guid(), floor.kept())
            floor.at[0] += 60
            self.assertEqual((floor.send("repository", gone), floor.said[-1]), (202, ge.KEPT))
            self.assertEqual(floor.kept()[f"moved/{NUMBER}"], {"at": floor.at[0]})
            self.assertEqual((floor.send("repository", gone), floor.said[-1]), (202, ge.AGAIN))


class MovedOrRenamed(unittest.TestCase):
    """The floor's record is under the name the repository had; GitHub's delivery comes under the one it has now."""

    NEW = ("new-owner/shop", NUMBER)

    def sent(self, name, what, marks, said=ge.KEPT):
        floor = Endpoint()
        self.assertEqual((floor.send(name, what), floor.said), (202, [said]))
        self.assertEqual(set(floor.kept()) - {"seen/" + guid()}, {f"{one}/{NUMBER}" for one in marks})

    def test_moved_to_another_owner(self):
        for whose in ("user", "organization"):
            was = {"owner": {"from": {whose: {"login": "example"}}}}
            self.sent("repository", event(repository=self.NEW, action="transferred", changes=was), ("news", "moved"))
            self.sent("repository", event(repository=(self.NEW[0], 102), action="transferred", changes=was), (), ge.UNSERVED)      # another repository: the number decides
            self.sent("repository", event(installation=THEIRS, repository=self.NEW, action="transferred", changes=was), (), ge.UNLISTED)      # told by the new owner's installation alone

    def test_the_old_owners_installation_says_it_was_removed_under_either_name(self):
        for name in (self.NEW[0], SHOP):
            what = event(repository=None, action="removed", repositories_removed=repos((name, NUMBER)))
            what["installation"]["account"] = {"login": "example"}
            self.sent("installation_repositories", what, ("news", "moved"))

    def test_renamed(self):
        self.sent("repository", event(repository=("example/store", NUMBER), action="renamed", changes={"repository": {"name": {"from": "shop"}}}), ("news",))

    def test_what_was_before_is_read_only_in_its_own_form(self):
        for changes in (None, [], {"owner": "example"}, {"owner": {"from": {"user": {"login": 5}}}}, {"owner": {"from": {"user": {"login": "../example"}}}}):
            self.sent("repository", event(repository=self.NEW, action="transferred", changes=changes), (), ge.UNSERVED)


SETTINGS = {"AWS_REGION": "eu-west-2", "AWS_ACCESS_KEY_ID": made_up_aws.ACCESS["id"], "AWS_SECRET_ACCESS_KEY": made_up_aws.ACCESS["secret"], "AWS_SESSION_TOKEN": made_up_aws.ACCESS["token"],
            "FACTORY_HOSTED": "https://" + HOST, "FACTORY_STORE": "dynamodb://factory-floor", "FACTORY_GITHUB_NEWS": "dynamodb://factory-inbox", "FACTORY_GITHUB_APP": str(APP),
            "FACTORY_GITHUB_INSTALLATIONS": str(OURS), "FACTORY_GITHUB_SECRET_FROM": "floor/github-webhook"}


class OnLambda(unittest.TestCase):
    """The function whole, from its settings, over a made-up AWS: three tables, so what it writes and where is seen."""

    def setUp(self):
        self.floors, self.inbox = made_up_aws.Table("factory-floor"), made_up_aws.Table("factory-inbox")
        self.copies = made_up_aws.Table("factory-copy")
        self.secrets = made_up_aws.Secrets({"floor/github-webhook": SECRET})
        record = served.record(SHOP, NUMBER, "always", False, None)
        self.floors.items[f"{HOST}|project/{SHOP}"] = {"name": {"S": f"{HOST}|project/{SHOP}"}, "value": {"S": json.dumps(record)}, "version": {"S": "v"}}

        def route(req, timeout=30):
            host = urllib.parse.urlsplit(req.full_url).netloc
            if host.startswith("secretsmanager."):
                return self.secrets(req, timeout)
            assert host.startswith("dynamodb."), host                            # GitHub is asked nothing, and no function is run
            return {"factory-inbox": self.inbox, "factory-copy": self.copies}.get((said := json.loads(req.data)).get("TableName") or next(iter(said["RequestItems"])), self.floors)(req, timeout)
        self.out = io.StringIO()
        for patch in (mock.patch.dict(os.environ, SETTINGS, clear=True), mock.patch.object(signin, "_straight", types.SimpleNamespace(open=route))):
            patch.start()
            self.addCleanup(patch.stop)
        for stream in (contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out)):
            stream.__enter__()
            self.addCleanup(stream.__exit__, None, None, None)
        self.copy = ge.Copy()

    def send(self, name="push", what=None, n=1, key=SECRET, packed=True, copy=None, **change):
        body = json.dumps(what or event()).encode()
        given = {"version": "2.0", "rawPath": ge.PATH, "rawQueryString": "", "headers": {k.title(): v for k, v in headers_for(name, body, key, n).items()},
                 "requestContext": {"domainName": HOST, "http": {"method": "POST", "sourceIp": "192.0.2.1"}},
                 "body": base64.b64encode(body).decode() if packed else body.decode(), "isBase64Encoded": packed, **change}
        return (copy or self.copy)(given)

    def test_a_delivery_is_taken_whole_and_only_the_inbox_is_written(self):
        for n, packed in ((1, True), (2, False)):
            found = self.send(n=n, packed=packed)
            self.assertEqual((found["statusCode"], json.loads(found["body"]), found["cookies"]), (202, {"taken": True}, []))
        self.assertEqual(self.floors.writes(), [])
        self.assertEqual({one[0] for one in self.inbox.asked}, {"GetItem", "PutItem"})      # its role needs no leave to change, remove or list
        self.assertEqual({one[1] for one in self.floors.asked}, {f"{HOST}|project/{SHOP}"})      # of the floor's own table, the record and nothing else
        self.assertEqual(sorted(self.inbox.items), [f"{HOST}|news/{NUMBER}", f"{HOST}|seen/{guid(1)}", f"{HOST}|seen/{guid(2)}"])

    def test_the_stored_copy_of_what_is_taken_away_is_deleted_and_nothing_else_is_asked_of_its_table(self):
        """To the request: one for them all, by name, of the one kind AWS takes no condition with and answers with nothing of what it deleted. The copy of another project, and of another floor in the same table, stay."""
        for n in (NUMBER, 102, 103):
            for host in (HOST, "other.example.com"):
                name = f"{host}|copy/{n}"
                self.copies.items[name] = {"name": {"S": name}, "value": {"S": '{"title": "A private title"}'}, "version": {"S": "v"}}
        with mock.patch.dict(os.environ, {"FACTORY_COPY": "dynamodb://factory-copy"}), mock.patch.object(ge.time, "sleep") as slept:
            copy = ge.Copy()
            for n, (name, what, _) in enumerate(MARKS[:10], 1):      # everything that happens, and one made private: nothing of it touches a copy
                self.send(name, what, n=n, copy=copy)
            self.assertEqual((self.copies.asked, slept.mock_calls), ([], []))
            what = event(repository=None, action="removed", repositories_removed=repos((SHOP, NUMBER), ("example/unserved", 102)))
            self.assertEqual(self.send("installation_repositories", what, n=20, copy=copy)["statusCode"], 202)
            self.assertEqual(self.send("installation_repositories", {**what, "installation": {"id": THEIRS}, "repositories_removed": repos((SHOP, 103))}, n=21, copy=copy)["statusCode"], 202)      # nor an installation that is not on the list
        self.assertEqual([(target, body) for target, _, body, _ in self.copies.asked],
                         [("BatchWriteItem", {"RequestItems": {"factory-copy": [{"DeleteRequest": {"Key": {"name": {"S": f"{HOST}|{kind}/{n}"}}}} for n in (NUMBER, 102)
                                                                                 for kind in ("copy", "reader/turn", "reader/reading", "reader/copy", "reader/again", "copy/asks")]}})])      # (the reader's, on the owner's word of 1 January 2027)
        self.assertEqual(sorted(self.copies.items), [f"{HOST}|copy/103", *(f"other.example.com|copy/{n}" for n in (NUMBER, 102, 103))])
        self.assertIn(f"github-events: {ge.FORGOTTEN} (2 repositories)", self.out.getvalue().splitlines())
        self.assertGreater(slept.mock_calls[0].args[0], ge.news.REMEMBERED)      # past what a floor remembers of the marks

    def test_a_copy_that_cannot_be_deleted_is_said_and_taken_whole_when_it_is_sent_again(self):
        """Its role lacks the leave, say. What can go goes, the marks stand, and GitHub is told it was not taken."""
        name, what = f"{HOST}|copy/{NUMBER}", event(repository=None, action="deleted", repositories=repos((SHOP, NUMBER)))
        self.copies.items[name] = {"name": {"S": name}, "value": {"S": "{}"}, "version": {"S": "v"}}
        self.copies.how = "AccessDeniedException"
        with mock.patch.dict(os.environ, {"FACTORY_COPY": "dynamodb://factory-copy"}), mock.patch.object(ge.time, "sleep"):
            copy = ge.Copy()
            self.assertEqual((self.send("installation", what, copy=copy)["statusCode"], name in self.copies.items, f"{HOST}|moved/{NUMBER}" in self.inbox.items), (503, True, True))
            self.assertNotIn(ge.FORGOTTEN, self.out.getvalue())
            self.copies.how, self.copies.busy = None, 1      # and AWS may do some of what it is asked, and say so
            self.assertEqual((self.send("installation", what, copy=copy)["statusCode"], name in self.copies.items), (503, True))
            self.copies.busy = 0
            self.assertEqual((self.send("installation", what, copy=copy)["statusCode"], name in self.copies.items), (202, False))

    def test_everything_an_account_takes_away_goes_and_is_marked_first(self):
        """Six hundred at once, more than are looked for here, and one of them served: past those there is no telling, so all are marked before any copy goes."""
        many = [(f"example/other-{n}", 10_000 + n) for n in range(600)] + [(SHOP, NUMBER)]
        order = []
        for _, n in many:
            name = f"{HOST}|copy/{n}"
            self.copies.items[name] = {"name": {"S": name}, "value": {"S": "{}"}, "version": {"S": "v"}}
        self.copies.before = lambda *a: order.append(sum("|moved/" in name for name in self.inbox.items))
        with mock.patch.dict(os.environ, {"FACTORY_COPY": "dynamodb://factory-copy"}), mock.patch.object(ge.time, "sleep") as slept:
            self.assertEqual(self.send("installation", event(repository=None, action="deleted", repositories=repos(*many)), copy=ge.Copy())["statusCode"], 202)
        self.assertEqual((self.copies.items, len(order), min(order), len(slept.mock_calls)), ({}, 145, 601 - ge.REPOSITORIES, 1))      # (six names of each of 601, 25 in a request; the first hundred were looked for, and are not served)
        self.assertIn(f"{HOST}|moved/{NUMBER}", self.inbox.items)
        self.assertNotIn(f"{HOST}|moved/10000", self.inbox.items)

    def test_the_copy_of_a_project_whose_record_went_first_goes_all_the_same(self):
        name = f"{HOST}|copy/102"
        self.copies.items[name] = {"name": {"S": name}, "value": {"S": "{}"}, "version": {"S": "v"}}
        with mock.patch.dict(os.environ, {"FACTORY_COPY": "dynamodb://factory-copy"}), mock.patch.object(ge.time, "sleep"):
            self.assertEqual(self.send("installation", event(repository=None, action="deleted", repositories=repos(("example/unserved", 102))), copy=ge.Copy())["statusCode"], 202)
        self.assertEqual((self.copies.items, self.inbox.items), ({}, {}))

    def test_the_secret_is_read_once_and_nothing_of_it_or_of_any_delivery_is_said(self):
        for n in range(5):
            self.send(n=n)
        self.send(key="x" * 40)
        self.send(what=event(installation=THEIRS), n=9)
        self.send("installation", event(installation=THEIRS, action="created"), n=10)
        self.assertEqual([one[0] for one in self.secrets.asked], ["floor/github-webhook", "floor/github-webhook-next"])
        lines = self.out.getvalue().splitlines()
        self.assertEqual(lines, ["github-events: " + w for w in [ge.KEPT] * 5 + [ge.REFUSED, ge.UNLISTED, ge.STRANGER]])
        for word in PRIVATE:
            self.assertNotIn(word, self.out.getvalue())
        for word in ("A private title", "somebody", SECRET):
            self.assertNotIn(word, self.inbox.texts())

    def test_both_secrets_are_taken_while_one_is_being_changed(self):
        self.secrets.held["floor/github-webhook-next"] = NEXT
        self.assertEqual([self.send(n=1)["statusCode"], self.send(n=2, key=NEXT)["statusCode"], self.send(n=3, key="x" * 40)["statusCode"]], [202, 202, 400])

    def test_without_every_setting_or_its_secret_every_delivery_is_503_and_the_log_names_no_value(self):
        for name in ("FACTORY_HOSTED", "FACTORY_STORE", "FACTORY_GITHUB_NEWS", "FACTORY_GITHUB_APP", "FACTORY_GITHUB_SECRET_FROM"):
            with mock.patch.dict(os.environ):
                del os.environ[name]
                self.assertEqual(self.send(copy=ge.Copy())["statusCode"], 503, name)
        for name, value in (("FACTORY_GITHUB_APP", "all"), ("FACTORY_GITHUB_NEWS", "inbox"), ("FACTORY_HOSTED", "http://floor")):
            with mock.patch.dict(os.environ, {name: value}):
                self.assertEqual(self.send(copy=ge.Copy())["statusCode"], 503, name)
        for held in ({}, {"floor/github-webhook": "tiny-one"}):
            self.secrets.held = held
            copy = ge.Copy()
            self.assertEqual([self.send(copy=copy)["statusCode"] for _ in range(3)], [503] * 3)
        self.assertEqual(self.inbox.asked, [])
        self.assertNotIn("tiny-one", self.out.getvalue())
        before = len(self.secrets.asked)
        self.send(copy=copy)
        self.assertEqual(len(self.secrets.asked), before)                        # not asked again at every delivery

    def test_it_is_reached_by_a_route_of_its_own(self):
        route = "POST " + ge.PATH                        # (the floor's own function refuses whatever came by one: on_lambda.front)
        found = self.send(routeKey=route, requestContext={"domainName": HOST, "stage": "$default", "routeKey": route, "http": {"method": "POST", "sourceIp": "192.0.2.1"}})
        self.assertEqual(found["statusCode"], 202)

    def test_it_answers_at_the_floors_address_and_that_path_alone(self):
        for change in ({"rawPath": "/"}, {"rawPath": "/prod" + ge.PATH}, {"rawPath": "/api/v1/me"}, {"version": "1.0"},
                       {"requestContext": {"domainName": "other.example.com", "http": {"method": "POST"}}}):
            self.assertEqual(self.send(**change)["statusCode"], 404, change)
        self.assertEqual(self.copy({"factory": "jobs"})["statusCode"], 404)
        self.assertEqual(self.send(body="%%%", isBase64Encoded=True)["statusCode"], 400)
        self.assertEqual((self.inbox.asked, self.floors.asked), ([], []))


if __name__ == "__main__":
    unittest.main()
