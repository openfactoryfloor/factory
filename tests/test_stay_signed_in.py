"""Staying signed in across a restart (factory/stay.py, factory/kms.py, app.SignIns): what is kept, in what form,
and every way a kept sign-in is refused. KMS, S3 and GitHub are all made up here; every token is a made-up string."""
import base64
import contextlib
import datetime
import hashlib
import http.client
import http.server
import io
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from factory import app, keep, kms, signin, stay  # noqa: E402
import made_up_http as httperror

NAME = "floor.example.com"
SERVER = "https://" + NAME
KEY = "arn:aws:kms:eu-west-2:123456789012:key/11111111-2222-3333-4444-555555555555"      # made up
ACCESS = {"id": "AKIAIOSFODNN7EXAMPLE", "secret": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "token": "MADE-UP-SESSION-TOKEN", "until": None}      # AWS's own published example
SECRET_MARK = "made-up-client-secret-0123456789abcdef"
TOKEN_MARK = "ghu_MADEUPTOKEN"
REFRESH_MARK = "ghr_MADEUPREFRESH"
KMS_WORDS = "words of KMS's own that nobody should repeat"
WEEK = app.RENEWED_SECONDS
HOURS = 28800
T0 = 1_800_000_000.0


class Resp:
    def __init__(self, body):
        self.body = json.dumps(body).encode() if not isinstance(body, bytes) else body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, most=-1):
        return self.body if most < 0 else self.body[:most]


class GitHub:
    """GitHub's sign-in addresses, made up. What it is asked is written down; what it answers is taken from
    `answers`, in order. With nothing left to answer it says the code is no good."""

    def __init__(self):
        self.asked, self.answers, self.gate, self.asking = [], [], None, threading.Event()

    def __call__(self, req, timeout):
        fields = dict(urllib.parse.parse_qsl(req.data.decode()))
        self.asked.append((req.full_url, fields))
        if req.full_url == signin.DEVICE:
            return Resp({"device_code": "dev-1", "user_code": "ABCD-1234", "verification_uri": "https://github.com/login/device", "interval": 5, "expires_in": 900})
        if self.gate is not None and fields.get("grant_type") == "refresh_token":
            self.asking.set()
            self.gate.wait(5)
        found = self.answers.pop(0) if self.answers else {"error": "bad_verification_code"}
        if isinstance(found, Exception):
            raise found
        return Resp(found)

    def renewals(self):
        return [fields for _, fields in self.asked if fields.get("grant_type") == "refresh_token"]


def pair(mark="A", lasts=HOURS, refresh=True):
    return {"access_token": TOKEN_MARK + mark, **({"expires_in": lasts} if lasts else {}),
            **({"refresh_token": REFRESH_MARK + mark, "refresh_token_expires_in": 15897600} if refresh else {})}


NO = {"error": "bad_refresh_token"}


class Kms:
    """AWS KMS, made up. It locks by remembering: what it hands back says nothing of what was locked, and it
    unlocks only for the same key and the very same words. Every request is written down."""

    def __init__(self):
        self.asked, self.held, self.how, self.gate, self.hung, self.hangs_on = [], {}, None, threading.Event(), threading.Event(), None
        self.denies = set()          # locked things it says "access denied" of, whoever asks and whatever words are sent: NOT as AWS documents it, for the tests of a KMS that surprises

    def __call__(self, req, timeout):
        headers = {k.lower(): v for k, v in req.header_items()}
        target, body = headers["x-amz-target"].rsplit(".", 1)[-1], json.loads(req.data)
        self.asked.append((target, req.full_url, headers, body, timeout))
        if target == "Decrypt" and body.get("CiphertextBlob") in self.denies:
            raise self.no(req, 400, "AccessDeniedException")
        if self.how == "down":
            raise urllib.error.URLError("no route, and " + ACCESS["secret"])
        if self.how in ("ThrottlingException", "AccessDeniedException", "DisabledException", "SomethingNew"):
            raise self.no(req, 400, self.how)
        if self.how == "KMSInternalException":
            raise self.no(req, 500, self.how)
        if target == "Encrypt":
            locked = base64.b64encode(f"locked-by-made-up-kms-{len(self.held):06d}".encode()).decode()
            self.held[locked] = (body["KeyId"], body["EncryptionContext"], body["Plaintext"])
            return Resp({"CiphertextBlob": locked, "KeyId": KEY, "EncryptionAlgorithm": "SYMMETRIC_DEFAULT"})
        if self.hangs_on == body["CiphertextBlob"]:      # says nothing until it is let go, and then that it took too long
            self.hung.set()
            self.gate.wait(10)
            raise TimeoutError("timed out")
        key, said, plain = self.held.get(body["CiphertextBlob"], (None, None, None))
        if key != body["KeyId"] or said != body.get("EncryptionContext"):
            raise self.no(req, 400, "InvalidCiphertextException")
        return Resp({"Plaintext": plain, "KeyId": KEY, "EncryptionAlgorithm": "SYMMETRIC_DEFAULT"})

    @staticmethod
    def no(req, code, kind):
        return httperror.HTTPError(req.full_url, code, "no", {}, io.BytesIO(json.dumps({"__type": kind, "message": f"{KMS_WORDS}: {REFRESH_MARK}"}).encode()))

    def did(self, target):
        return [asked for asked in self.asked if asked[0] == target]

    def opened(self, locked):
        """What a locked thing holds, as only KMS knows."""
        return base64.b64decode(self.held[locked][2]).decode()


class HeldTo:
    """A floor's role, as IAM holds it when its leave to use the key carries a condition on the words sent
    (`kms:EncryptionContext:server` equal to the floor's own address, hosting/aws_serverless.py). It stands
    between one floor and the made-up KMS and does what AWS documents: a request whose words name another
    address, or no address, or that sends no words at all, is refused with AccessDeniedException BEFORE KMS looks
    at what was sent. A request that passes goes on to KMS, which answers InvalidCiphertextException when the
    words are not the ones the bytes were locked for (`Kms`)."""

    def __init__(self, kms, server):
        self.kms, self.server, self.refused, self.sent = kms, server, [], []

    def __call__(self, req, timeout):
        body = json.loads(req.data)
        self.sent.append(body)
        if (body.get("EncryptionContext") or {}).get("server") != self.server:
            self.refused.append(body)
            raise Kms.no(req, 400, "AccessDeniedException")
        return self.kms(req, timeout)


class Place:
    """A kept place in memory. It outlives the server."""

    def __init__(self):
        self.held, self.saves, self.fail, self.gate = {}, [], False, None

    def __str__(self):
        return "a made-up place"

    def load(self, name):
        if self.fail:
            raise keep.KeepError("S3 refused to give back it (HTTP 403).")
        return self.held.get(name)

    def save(self, name, text):
        if self.gate:
            self.gate.wait(5)
        if self.fail:
            raise keep.KeepError("S3 refused to keep it (HTTP 403).")
        self.saves.append(text)
        self.held[name] = text


class Person:
    """A signed-in person's floors, in place of the real thing: it remembers its token, and is told of a new one."""

    def __init__(self, token, who="octocat"):
        self.token, self.who, self.deciding, self.renewer, self.told = token, who, False, None, []

    def renew(self, token):
        self.told.append(token)
        self.token = token

    def names(self):
        return ["example/shop"]

    def login(self):
        return {"login": self.who, "name": None}


def hash_of(sid):
    return hashlib.sha256(sid.encode()).hexdigest()


class Floor:
    """A hosted server, made up, that can be started again. The kept place, KMS and GitHub outlive it; nothing in
    its memory does."""

    def __init__(self, one_click=True):
        self.now, self.gh, self.kms, self.place, self.said, self.made = [T0], GitHub(), Kms(), Place(), [], []
        self.one_click, self.standings, self.who_is = one_click, {}, {}
        self.door_gate, self.at_the_door = None, threading.Event()      # to hold somebody at the door while something else happens
        self.start()

    def key(self):
        return kms.Key(KEY, "eu-west-2", access=lambda: ACCESS, opener=self.kms, clock=lambda: datetime.datetime.fromtimestamp(self.now[0], datetime.timezone.utc))

    def start(self, server=SERVER, keeps=True, one_click=None, behind=None):
        self.one_click = self.one_click if one_click is None else one_click
        self.staying = stay.Stay(self.place, self.key(), server, WEEK, clock=lambda: self.now[0], say=self.said.append, start=behind or (lambda work: work())) if keeps else None

        def make(token):
            self.made.append(Person(token, self.who_is.get(token[-1], "octocat")))
            return self.made[-1]

        def standing(mine):
            if self.door_gate is not None:
                self.at_the_door.set()
                self.door_gate.wait(5)
            found = self.standings.get(mine.token[-1], "write")
            if found == "down":
                raise OSError("GitHub would not say")
            return found
        self.signins = app.SignIns("Iv1.client", "example/shop", opener=self.gh, clock=lambda: self.now[0], make=make, let_in="write", standing=standing, staying=self.staying,
                                   **({"secret": SECRET_MARK, "address": server} if self.one_click else {}))
        return self.signins

    restart = start

    def sign_in(self, mark="A", answer=None):
        self.gh.answers = [answer or pair(mark)]
        if self.one_click:
            held, url = self.signins.start()
            how, sid, _ = self.signins.came_back(held, dict(urllib.parse.parse_qsl(url.partition("?")[2]))["state"], "the-code")
            assert how == "", how
            return sid
        sid, _ = self.signins.begin()
        self.now[0] += 6
        assert self.signins.check(sid) == "signed_in"
        return sid

    def text(self):
        return self.place.held.get(stay.NAME)

    def kept(self):
        return json.loads(self.text())["sessions"] if self.text() else []

    def put_back(self, sessions, server=SERVER):
        self.place.held[stay.NAME] = json.dumps({"format": 1, "server": server, "sessions": sessions})


class Kept(unittest.TestCase):
    """Every test here ends by looking for anything secret where it must never be: the server's log lines."""

    def setUp(self):
        self.floor = Floor()
        self.addCleanup(self.nothing_secret_was_said)

    def nothing_secret_was_said(self):
        self.floor.kms.gate.set()
        said = "\n".join(self.floor.said)
        for mark in (TOKEN_MARK, REFRESH_MARK, SECRET_MARK, ACCESS["secret"], ACCESS["token"], ACCESS["id"], KMS_WORDS, *self.floor.kms.held):
            self.assertNotIn(mark, said)
        for mark in (TOKEN_MARK, REFRESH_MARK, SECRET_MARK, ACCESS["secret"], ACCESS["token"]):      # nor is anything kept that is not locked
            self.assertNotIn(mark, json.dumps(self.floor.place.held))


class WhatIsKept(Kept):
    def test_a_sign_in_is_kept_as_a_hash_a_name_when_it_began_and_ends_and_a_locked_refresh_token_and_nothing_else(self):
        floor = self.floor
        sid = floor.sign_in("A")
        whole = json.loads(floor.text())
        self.assertEqual(sorted(whole), ["format", "server", "sessions"])
        self.assertEqual((whole["format"], whole["server"], len(whole["sessions"])), (1, SERVER, 1))
        record = whole["sessions"][0]
        self.assertEqual(sorted(record), ["began", "how", "login", "refresh", "session", "until"])
        self.assertEqual((record["session"], record["login"], record["how"], record["began"], record["until"]), (hash_of(sid), "octocat", "click", int(T0), int(T0) + WEEK))
        self.assertNotIn(sid, floor.text())                                     # the cookie's value is not kept: what is kept cannot be used as a cookie
        self.assertEqual(floor.kms.opened(record["refresh"]), REFRESH_MARK + "A")      # the refresh token, as only KMS can read it
        self.assertEqual(len(floor.kms.did("Encrypt")), 1)                      # and nothing else was locked: not the access token

    def test_the_lock_is_tied_to_this_server_this_session_and_when_it_ends(self):
        sid = self.floor.sign_in("A")
        _, _, _, body, _ = self.floor.kms.did("Encrypt")[0]
        self.assertEqual(body["EncryptionContext"], {"factory": "sign-in", "server": SERVER, "session": hash_of(sid), "how": "click", "began": str(int(T0)), "until": str(int(T0) + WEEK)})
        self.assertNotIn("octocat", json.dumps(body["EncryptionContext"]))      # AWS writes these words in its own record: nobody is named in them
        self.assertEqual(body["KeyId"], KEY)

    def test_without_the_setting_nothing_of_a_sign_in_is_kept_and_kms_is_never_asked(self):
        floor = self.floor
        floor.start(keeps=False)
        sid = floor.sign_in("A")
        floor.now[0] += HOURS
        floor.gh.answers = [pair("B")]
        self.assertEqual(floor.signins.projects_for(sid).token, TOKEN_MARK + "B")
        floor.signins.out(sid)
        self.assertEqual((floor.place.held, floor.place.saves, floor.kms.asked), ({}, [], []))

    def test_a_sign_in_whose_token_does_not_lapse_has_no_refresh_token_and_is_not_kept(self):
        self.floor.sign_in("A", pair("A", lasts=None, refresh=False))
        self.assertEqual((self.floor.kept(), self.floor.kms.asked), ([], []))

    def test_a_sign_in_by_code_is_kept_as_one(self):
        floor = Floor(one_click=False)
        self.floor = floor
        sid = floor.sign_in("A")
        self.assertEqual([(r["session"], r["how"]) for r in floor.kept()], [(hash_of(sid), "code")])

    def test_a_renewal_puts_the_new_refresh_token_in_the_old_ones_place(self):
        floor = self.floor
        sid = floor.sign_in("A")
        old = floor.kept()[0]
        floor.now[0] += HOURS
        floor.gh.answers = [pair("B")]
        floor.signins.projects_for(sid)
        new = floor.kept()[0]
        self.assertEqual(floor.kms.opened(new["refresh"]), REFRESH_MARK + "B")
        self.assertNotIn(old["refresh"], floor.text())                          # the spent one is not kept beside it
        self.assertEqual({k: new[k] for k in new if k != "refresh"}, {k: old[k] for k in old if k != "refresh"})      # a renewal moves neither its beginning nor its end

    def test_signing_out_removes_the_record_at_once(self):
        sid = self.floor.sign_in("A")
        other = self.floor.sign_in("B")
        self.floor.signins.out(sid)
        self.assertEqual([r["session"] for r in self.floor.kept()], [hash_of(other)])
        self.floor.signins.out(other)
        self.assertEqual(self.floor.text(), stay.NOTHING)

    def test_a_renewal_github_refuses_removes_the_record(self):
        sid = self.floor.sign_in("A")
        self.floor.now[0] += HOURS
        self.floor.gh.answers = [NO]
        self.assertIsNone(self.floor.signins.projects_for(sid))
        self.assertEqual(self.floor.kept(), [])

    def test_somebody_github_no_longer_lets_in_to_anything_has_their_record_removed(self):
        sid = self.floor.sign_in("A")
        self.floor.signins._close(self.floor.signins.signed[sid])               # what a person's floors do when GitHub says no on every project (Floors._all_no)
        self.assertEqual((self.floor.kept(), self.floor.signins.signed), ([], {}))

    def test_the_end_of_the_week_removes_the_record(self):
        sid = self.floor.sign_in("A")
        other = self.floor.sign_in("B")
        self.floor.signins.out(other)
        self.floor.now[0] += WEEK + 1
        self.assertIsNone(self.floor.signins.projects_for(sid))
        self.assertEqual(self.floor.text(), stay.NOTHING)

    def test_a_renewal_under_way_when_somebody_signs_out_brings_nothing_back(self):
        floor = self.floor
        sid = floor.sign_in("A")
        held = floor.signins.signed[sid]
        floor.now[0] += HOURS
        floor.gh.gate, floor.gh.answers = threading.Event(), [pair("B")]
        renewing = threading.Thread(target=lambda: floor.signins._renew(held))
        renewing.start()
        self.assertTrue(floor.gh.asking.wait(5))
        floor.signins.out(sid)                                                  # while GitHub is being asked
        floor.gh.gate.set()
        renewing.join(5)
        self.assertEqual(floor.kept(), [])

    def test_a_failure_to_keep_never_fails_a_sign_in_and_is_tried_again(self):
        floor = self.floor
        for how in ("down", "ThrottlingException", "KMSInternalException"):
            floor.kms.how = how
            sid = floor.sign_in("A")                                            # signed in all the same
            self.assertEqual(floor.signins.projects_for(sid).token, TOKEN_MARK + "A")
            self.assertEqual(floor.kept(), [])                                  # but a restart now would sign them out, as it always did
            floor.kms.how = None
            floor.now[0] += stay.AGAIN_SECONDS + 1
            floor.signins.projects_for(sid)                                     # their next request, a little later, has it tried again
            self.assertEqual([r["session"] for r in floor.kept()], [hash_of(sid)])
            floor.signins.out(sid)
        self.assertEqual(len([line for line in floor.said if "could not be kept yet" in line]), 3)
        floor.place.fail = True                                                 # and the same when it is the kept place that fails
        sid = floor.sign_in("B")
        self.assertEqual(floor.signins.projects_for(sid).token, TOKEN_MARK + "B")
        floor.place.fail = False
        floor.now[0] += stay.AGAIN_SECONDS + 1
        floor.signins.projects_for(sid)
        self.assertEqual([r["session"] for r in floor.kept()], [hash_of(sid)])

    def test_a_key_that_cannot_be_used_keeps_nothing_yet_says_so_once_and_is_tried_again(self):
        floor = self.floor
        floor.kms.how = "AccessDeniedException"                                 # the role's leave is not there yet, say, part-way through a rollout
        sids = [floor.sign_in(mark) for mark in "AB"]
        for sid in sids:
            self.assertIsNotNone(floor.signins.projects_for(sid))               # signed in all the same
        self.assertEqual(floor.kept(), [])
        self.assertEqual([line for line in floor.said if "could not be kept" in line], ["A sign-in could not be kept yet: KMS will not just now (AccessDeniedException). It will be tried again."])
        asked = len(floor.kms.did("Encrypt"))
        floor.now[0] += stay.AGAIN_SECONDS + 1
        floor.signins.projects_for(sids[0])                                     # tried again: the key is asked once, not once for everybody waiting,
        self.assertEqual(len(floor.kms.did("Encrypt")), asked + 2)              # and once more with the server's own test value, before the others are made to wait on that no
        self.assertEqual(floor.kms.did("Encrypt")[-1][3]["EncryptionContext"], {"factory": "test", "server": SERVER})
        floor.kms.how = None
        floor.now[0] += stay.AGAIN_SECONDS + 1
        floor.signins.projects_for(sids[0])
        self.assertEqual(sorted(r["session"] for r in floor.kept()), sorted(hash_of(sid) for sid in sids))      # and when it may be used, everybody's is kept

    def test_changes_are_written_one_at_a_time_and_only_the_newest(self):
        floor, gate, waiting = self.floor, threading.Event(), []
        floor.start(behind=lambda work: (waiting.append(threading.Thread(target=work, daemon=True)), waiting[-1].start()))
        floor.place.gate = gate                                                 # the first write is held up
        sids = [floor.sign_in(mark) for mark in "ABCD"]
        for _ in range(200):
            if len(floor.kms.did("Encrypt")) == 4:
                break
            time.sleep(0.01)
        gate.set()
        for thread in waiting:
            thread.join(5)
        self.assertEqual(len(waiting), 1)                                       # one writer
        self.assertLessEqual(len(floor.place.saves), 3)                         # and not a write for every change
        self.assertEqual(sorted(r["session"] for r in floor.kept()), sorted(hash_of(sid) for sid in sids))


class AfterARestart(Kept):
    def test_a_person_signed_in_by_one_click_or_by_a_code_is_still_signed_in(self):
        for one_click in (True, False):
            floor = self.floor = Floor(one_click=one_click)
            sid = floor.sign_in("A")
            floor.restart()
            self.assertEqual((floor.signins.signed, floor.kms.did("Decrypt"), floor.gh.renewals()), ({}, [], []))      # nothing is unlocked or asked until the cookie arrives
            floor.gh.answers = [pair("B")]
            mine = floor.signins.projects_for(sid)
            self.assertEqual(mine.token, TOKEN_MARK + "B")                      # a fresh token: the old one was never kept
            asked = {"client_id": "Iv1.client", "grant_type": "refresh_token", "refresh_token": REFRESH_MARK + "A", **({"client_secret": SECRET_MARK} if one_click else {})}
            self.assertEqual(floor.gh.renewals(), [asked])
            self.assertEqual(floor.kms.opened(floor.kept()[0]["refresh"]), REFRESH_MARK + "B")      # and the new refresh token is kept in the spent one's place
            self.assertIs(floor.signins.projects_for(sid), mine)
            self.assertEqual((len(floor.kms.did("Decrypt")), len(floor.gh.renewals())), (1, 1))
            self.nothing_secret_was_said()

    def test_the_door_is_asked_afresh_before_anybody_is_let_back_in(self):
        floor = self.floor
        sid = floor.sign_in("A")
        floor.restart()
        floor.standings["B"] = "read"                                           # GitHub no longer lets them write, and this server lets in those who may
        floor.gh.answers = [pair("B")]
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertEqual((floor.signins.signed, floor.kept()), ({}, []))        # not signed in, and nothing of theirs stays kept
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertEqual(len(floor.gh.renewals()), 1)

    def test_when_github_will_not_say_at_the_door_nobody_comes_in_on_a_guess_and_it_is_tried_again(self):
        floor = self.floor
        sid = floor.sign_in("A")
        floor.restart()
        floor.standings["B"] = "down"
        floor.gh.answers = [pair("B")]
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertEqual(floor.signins.signed, {})
        self.assertEqual(floor.kms.opened(floor.kept()[0]["refresh"]), REFRESH_MARK + "B")      # GitHub spent the old refresh token: the new one is what is kept
        self.assertIsNone(floor.signins.projects_for(sid))                      # not asked again at once
        self.assertEqual(len(floor.gh.renewals()), 1)
        floor.now[0] += app.RENEW_AGAIN + 1
        floor.gh.answers = [pair("C")]
        self.assertEqual(floor.signins.projects_for(sid).token, TOKEN_MARK + "C")
        self.assertEqual(floor.gh.renewals()[1]["refresh_token"], REFRESH_MARK + "B")

    def test_github_refusing_the_renewal_ends_it_and_the_person_signs_in_again(self):
        floor = self.floor
        sid = floor.sign_in("A")
        floor.restart()
        floor.gh.answers = [NO]
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertEqual((floor.signins.signed, floor.kept(), floor.made[1:]), ({}, [], []))
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertEqual((len(floor.gh.renewals()), len(floor.kms.did("Decrypt"))), (1, 1))

    def test_a_github_that_cannot_be_asked_leaves_the_record_and_is_asked_again_later(self):
        floor = self.floor
        sid = floor.sign_in("A")
        floor.restart()
        floor.gh.answers = [urllib.error.URLError("down")]
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertEqual((len(floor.gh.renewals()), len(floor.kept())), (1, 1))
        floor.now[0] += app.RENEW_AGAIN + 1
        floor.gh.answers = [pair("B")]
        self.assertEqual(floor.signins.projects_for(sid).token, TOKEN_MARK + "B")

    def test_a_restart_never_makes_a_sign_in_longer(self):
        floor = self.floor
        sid = floor.sign_in("A")
        for day, mark in ((2, "B"), (4, "C"), (6, "D")):                        # restarted again and again, and brought back each time
            floor.now[0] = T0 + day * 86400
            floor.restart()
            floor.gh.answers = [pair(mark)]
            self.assertEqual(floor.signins.projects_for(sid).token, TOKEN_MARK + mark)
            self.assertEqual((floor.signins.signed[sid]["until"], floor.kept()[0]["until"], floor.kept()[0]["began"]), (int(T0) + WEEK, int(T0) + WEEK, int(T0)))
        floor.now[0] = T0 + WEEK - 1
        floor.gh.answers = [pair("E")]
        self.assertIsNotNone(floor.signins.projects_for(sid))
        floor.now[0] = T0 + WEEK + 1                                            # the week is the week it was at the start
        self.assertIsNone(floor.signins.projects_for(sid))
        floor.restart()
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertEqual((floor.text(), len(floor.gh.renewals())), (stay.NOTHING, 4))

    def test_a_record_whose_week_is_up_is_dropped_at_the_start_and_never_unlocked(self):
        floor = self.floor
        sid = floor.sign_in("A")
        floor.now[0] += WEEK + 1
        floor.restart()
        self.assertEqual((floor.staying.read_back, floor.text()), (0, stay.NOTHING))
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertEqual((floor.kms.did("Decrypt"), floor.gh.renewals()), ([], []))

    def test_a_cookie_that_matches_nothing_kept_costs_nothing(self):
        floor = self.floor
        floor.sign_in("A")
        floor.restart()
        for cookie in ("x" * 43, "", None, "y" * 5000, 7, hash_of("x")):
            self.assertIsNone(floor.signins.projects_for(cookie))
        self.assertEqual((floor.kms.did("Decrypt"), floor.gh.renewals(), floor.signins.waking), ([], [], {}))

    def test_the_hash_that_is_kept_is_not_a_cookie(self):
        floor = self.floor
        sid = floor.sign_in("A")
        floor.restart()
        self.assertIsNone(floor.signins.projects_for(hash_of(sid)))             # somebody who read the kept object and sends what it holds
        self.assertEqual(floor.kms.did("Decrypt"), [])

    def test_a_record_moved_under_another_cookies_hash_does_not_open(self):
        floor = self.floor
        floor.sign_in("A")
        mine = "a-cookie-of-the-thiefs-own-choosing-0123456789"
        floor.put_back([{**floor.kept()[0], "session": hash_of(mine)}])
        floor.restart()
        self.assertIsNone(floor.signins.projects_for(mine))
        self.assertEqual((len(floor.kms.did("Decrypt")), floor.gh.renewals(), floor.kept()), (1, [], []))      # KMS said no; GitHub was never asked; the record is dropped

    def test_a_locked_token_swapped_with_another_sessions_does_not_open_for_either(self):
        floor = self.floor
        first, second = floor.sign_in("A"), floor.sign_in("B")
        one, two = floor.kept()
        floor.put_back([{**one, "refresh": two["refresh"]}, {**two, "refresh": one["refresh"]}])
        floor.restart()
        self.assertEqual(floor.staying.read_back, 2)                            # each is well made, to look at
        self.assertIsNone(floor.signins.projects_for(first))
        self.assertIsNone(floor.signins.projects_for(second))
        self.assertEqual((floor.gh.renewals(), floor.kept(), floor.signins.signed), ([], [], {}))

    def test_a_record_given_a_later_end_does_not_open(self):
        floor = self.floor
        sid = floor.sign_in("A")
        floor.now[0] += 2 * 86400
        record = floor.kept()[0]
        floor.put_back([{**record, "began": record["began"] + 86400, "until": record["until"] + 86400}])      # still a week long, to look at
        floor.restart()
        self.assertEqual(floor.staying.read_back, 1)
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertEqual((floor.gh.renewals(), floor.kept()), ([], []))
        floor.put_back([{**record, "until": record["until"] + 86400}])          # and one made longer than a sign-in may last is not even read back
        floor.restart()
        self.assertEqual(floor.staying.read_back, 0)

    def test_what_another_server_kept_is_not_read_back_and_would_not_open(self):
        floor, other = self.floor, "https://other.example.com"
        sid = floor.sign_in("A")
        kept = floor.kept()
        floor.restart(server=other)                                             # this server's object, found by a server at another address
        self.assertEqual(floor.staying.read_back, 0)
        self.assertIsNone(floor.signins.projects_for(sid))
        floor.put_back(kept, server=other)                                      # and the same records relabelled as the other server's own
        floor.restart(server=other)
        self.assertEqual(floor.staying.read_back, 1)
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertEqual((floor.gh.renewals(), floor.kept()), ([], []))

    def test_a_token_locked_with_another_key_does_not_open(self):
        floor = self.floor
        sid = floor.sign_in("A")
        locked = floor.kept()[0]["refresh"]
        floor.kms.held[locked] = ("arn:aws:kms:eu-west-2:123456789012:key/another", *floor.kms.held[locked][1:])
        floor.restart()
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertEqual((floor.kms.did("Decrypt")[0][3]["KeyId"], floor.gh.renewals()), (KEY, []))      # the key is named when unlocking, so only this one will do

    def test_rubbish_in_the_kept_place_stops_nothing(self):
        floor = self.floor
        good = None
        for text in ("", "not json", "[]", "null", '{"format": 2, "server": "%s", "sessions": []}' % SERVER, '{"format": 1, "server": "%s", "sessions": {"a": 1}}' % SERVER,
                     "[" * 100000, json.dumps({"format": 1, "server": SERVER, "sessions": [None, 7, "x", [], {}, {"session": "short"}, {"session": "a" * 64, "how": "magic"}]}),
                     "\x00\x01", "x" * (stay.LARGEST + 1)):
            floor.place.held[stay.NAME] = text
            floor.restart()
            self.assertEqual(floor.staying.read_back, 0)
            sid = floor.sign_in("A")                                            # and people sign in as ever
            self.assertEqual([r["session"] for r in floor.kept()], [hash_of(sid)])
            good = floor.kept()[0]
        ill = [{**good, "began": True}, {**good, "until": float(good["until"])}, {**good, "until": str(good["until"])}, {**good, "refresh": ""}, {**good, "refresh": "not base64 !!"},
               {**good, "refresh": None}, {**good, "session": good["session"].upper()}, {**good, "how": None}, {**good, "began": good["began"] + 1000, "until": good["until"] + 1000},
               {**good, "began": good["until"]}, {k: v for k, v in good.items() if k != "began"}]
        floor.put_back(ill)
        floor.restart()
        self.assertEqual((floor.staying.read_back, floor.text()), (0, stay.NOTHING))      # each of them left out, and the object written again without
        floor.put_back([{**good, "login": "<script>"}, good])                   # a name that is no GitHub name is not kept as one; the record twice is one record
        floor.restart()
        self.assertEqual((floor.staying.read_back, floor.staying.find(good["session"])["login"]), (1, None))

    def test_ten_thousand_records_are_read_back_as_no_more_than_the_server_keeps_and_none_is_unlocked(self):
        floor = self.floor
        real = floor.sign_in("A")
        mine = floor.kept()[0]
        many = [{"session": hash_of(f"somebody-{n}"), "login": None, "how": "click", "began": int(T0) - 86400, "until": int(T0) + 86400 + n, "refresh": mine["refresh"]} for n in range(10000)]
        floor.put_back([*many, mine])
        began = time.monotonic()
        floor.restart()
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual(floor.staying.read_back, stay.MOST)
        self.assertEqual((floor.kms.did("Decrypt"), floor.gh.renewals()), ([], []))
        self.assertIsNotNone(floor.staying.find(mine["session"]))               # the ones that end last are the ones kept
        self.assertEqual(len(floor.kept()), stay.MOST)
        floor.gh.answers = [pair("B")]
        self.assertIsNotNone(floor.signins.projects_for(real))
        newcomer = floor.sign_in("C")                                           # and a newcomer is still kept: one left over from before makes way
        self.assertIn(hash_of(newcomer), [r["session"] for r in floor.kept()])
        self.assertEqual(len(floor.kept()), stay.MOST)

    def test_only_a_no_about_the_locked_token_itself_drops_the_record(self):
        floor = self.floor
        sid = floor.sign_in("A")
        record = floor.kept()[0]
        floor.put_back([{**record, "refresh": base64.b64encode(b"never locked by any KMS at all").decode()}])      # put there by somebody who can write the place
        floor.restart()
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertEqual((len(floor.kms.did("Decrypt")), floor.gh.renewals(), floor.text()), (1, [], stay.NOTHING))      # asked once, and gone: asking again could not help

    def test_a_key_switched_off_for_a_while_costs_nobody_their_sign_in(self):
        for how in ("AccessDeniedException", "DisabledException"):
            floor = self.floor = Floor()
            sids = [floor.sign_in(mark) for mark in "ABCDE"]
            floor.restart()
            floor.kms.how = how
            for sid in sids:                                                    # everybody arrives while the key cannot be used
                self.assertIsNone(floor.signins.projects_for(sid))              # each sees the sign-in card
            self.assertEqual((len(floor.kms.did("Decrypt")), floor.gh.renewals(), len(floor.kept())), (1, [], 5))      # the key was asked once for all of them, and nobody's record is gone
            floor.now[0] += app.RENEW_AGAIN + 1
            for sid in sids:
                self.assertIsNone(floor.signins.projects_for(sid))
            self.assertEqual(len(floor.kms.did("Decrypt")), 2)                  # and once more half a minute on, not five times
            self.assertEqual(len([line for line in floor.said if "cannot be opened just now" in line]), 1)
            floor.kms.how = None                                                # the key is switched on again
            floor.now[0] += app.RENEW_AGAIN + 1
            floor.gh.answers = [pair(mark) for mark in "VWXYZ"]
            for sid in sids:
                self.assertIsNotNone(floor.signins.projects_for(sid))           # and each is back on the cookie they had
            self.assertEqual((len(floor.signins.signed), len(floor.kept())), (5, 5))
            self.nothing_secret_was_said()

    def test_one_record_that_draws_access_denied_from_a_key_in_good_order_holds_nobody_else_out(self):
        floor = self.floor
        planted, other = floor.sign_in("A"), floor.sign_in("B")
        floor.restart()
        floor.kms.denies = {r["refresh"] for r in floor.kept() if r["session"] == hash_of(planted)}      # KMS says "access denied" of this one record, and of nothing else
        self.assertIsNone(floor.signins.projects_for(planted))
        asked = [(target, body.get("EncryptionContext", {}).get("factory")) for target, _, _, body, _ in floor.kms.asked[-3:]]
        self.assertEqual(asked, [("Decrypt", "sign-in"), ("Encrypt", "test"), ("Decrypt", "test")])      # the no was put to the test with the server's own value, which opened
        floor.gh.answers = [pair("C")]
        self.assertEqual(floor.signins.projects_for(other).token, TOKEN_MARK + "C")      # so nobody else waits: the other person is back at once
        before = len(floor.kms.asked)
        for _ in range(5):                                                      # the record presented again and again within the half minute: KMS is not asked
            self.assertIsNone(floor.signins.projects_for(planted))
        self.assertEqual((len(floor.kms.asked), len(floor.kept())), (before, 2))      # and it is not dropped: a no about leave says nothing about the record
        self.assertEqual([line for line in floor.said if "cannot be opened just now" in line], [])      # nothing is said of the key: the key is in good order
        floor.kms.denies = set()
        floor.now[0] += app.RENEW_AGAIN + 1
        floor.gh.answers = [pair("D")]
        self.assertEqual(floor.signins.projects_for(planted).token, TOKEN_MARK + "D")
        self.nothing_secret_was_said()

    def test_a_server_held_to_its_own_address_keeps_sign_ins_as_before_and_another_servers_record_is_dropped_not_denied(self):
        floor = self.floor
        role = HeldTo(floor.kms, SERVER)                                        # the leave carries the condition: only words that name this server's address
        floor.key = lambda: kms.Key(KEY, "eu-west-2", access=lambda: ACCESS, opener=role, clock=lambda: datetime.datetime.fromtimestamp(floor.now[0], datetime.timezone.utc))
        floor.restart()
        sid = floor.sign_in("A")
        mine = floor.kept()[0]
        # Another server sharing the key locks a token of its own, for its own address...
        theirs = kms.Key(KEY, "eu-west-2", access=lambda: ACCESS, opener=HeldTo(floor.kms, "https://other.example.com")).lock(b"ghr_another-servers", {**stay.words("https://other.example.com", mine)})
        cookie = "a-cookie-the-other-server-holds"
        floor.put_back([mine, {**mine, "session": hash_of(cookie), "refresh": theirs}])      # ...and its record is put in this server's kept place
        floor.restart()
        self.assertIsNone(floor.signins.projects_for(cookie))
        self.assertEqual(role.refused, [])                                      # this server sent its own address, so IAM let the request through,
        self.assertEqual([r["session"] for r in floor.kept()], [hash_of(sid)])  # KMS said the bytes were not locked for those words, and the record is gone
        floor.gh.answers = [pair("B")]
        self.assertEqual(floor.signins.projects_for(sid).token, TOKEN_MARK + "B")      # with nobody else made to wait
        self.assertGreater(len(role.sent), 3)
        for body in role.sent:                                                  # and every lock and unlock this server ever asked for named its own address
            self.assertEqual(body["EncryptionContext"]["server"], SERVER)
        self.nothing_secret_was_said()

    def test_four_hundred_records_of_somebodys_own_making_cannot_make_the_server_hammer_kms(self):
        floor = self.floor
        floor.sign_in("A")
        mine = floor.kept()[0]
        cookies = [f"a-cookie-of-the-forgers-own-{n:04d}" for n in range(stay.MOST)]
        forged = [{**mine, "session": hash_of(cookie)} for cookie in cookies]   # well made to look at, each under a cookie the forger holds
        for how, each_round in (("DisabledException", 1), ("AccessDeniedException", 1), ("SomethingNew", stay.MOST), ("ThrottlingException", stay.MOST)):
            floor.put_back(forged)
            floor.restart()
            floor.kms.how = how
            before = len(floor.kms.did("Decrypt"))
            for _ in range(3):                                                  # every cookie sent, three times over, within the half minute
                for cookie in cookies:
                    self.assertIsNone(floor.signins.projects_for(cookie))
            self.assertEqual(len(floor.kms.did("Decrypt")) - before, each_round, how)      # a no about the key: once for the whole server. Otherwise once for each record, never more
            floor.now[0] += app.RENEW_AGAIN + 1
            for cookie in cookies:
                floor.signins.projects_for(cookie)
            self.assertEqual(len(floor.kms.did("Decrypt")) - before, 2 * each_round, how)
            self.assertEqual(floor.gh.renewals(), [])
        floor.put_back(forged)
        floor.restart()
        floor.kms.how = None                                                    # and when KMS answers, each is asked about once and dropped
        before = len(floor.kms.did("Decrypt"))
        for _ in range(2):
            for cookie in cookies:
                self.assertIsNone(floor.signins.projects_for(cookie))
        self.assertEqual((len(floor.kms.did("Decrypt")) - before, floor.text(), floor.gh.renewals()), (stay.MOST, stay.NOTHING, []))

    def test_kms_failing_or_saying_something_unknown_says_nothing_either_way_and_the_person_is_back_when_it_is(self):
        for how in ("down", "ThrottlingException", "KMSInternalException", "SomethingNew", "AccessDeniedException", "DisabledException"):
            floor = self.floor = Floor()
            sid = floor.sign_in("A")
            floor.restart()
            floor.kms.how = how
            self.assertIsNone(floor.signins.projects_for(sid))                  # not signed in for now: the page shows the sign-in card
            self.assertIsNone(floor.signins.projects_for(sid))
            self.assertEqual((len(floor.kms.did("Decrypt")), floor.gh.renewals(), len(floor.kept())), (1, [], 1))      # asked once, GitHub not at all, and the record stays
            floor.kms.how = None
            self.assertIsNone(floor.signins.projects_for(sid))                  # not asked again at once
            floor.now[0] += app.RENEW_AGAIN + 1
            floor.gh.answers = [pair("B")]
            self.assertEqual(floor.signins.projects_for(sid).token, TOKEN_MARK + "B")
            self.nothing_secret_was_said()

    def test_a_kms_that_hangs_holds_up_nobody_else(self):
        floor = self.floor
        slow, quick = floor.sign_in("A"), floor.sign_in("B")
        floor.restart()
        floor.kms.hangs_on = next(r["refresh"] for r in floor.kept() if r["session"] == hash_of(slow))
        got = []
        waiting = threading.Thread(target=lambda: got.append(floor.signins.projects_for(slow)))
        waiting.start()
        self.assertTrue(floor.kms.hung.wait(5))                                 # one person's unlocking says nothing
        floor.gh.answers = [pair("C")]
        self.assertEqual(floor.signins.projects_for(quick).token, TOKEN_MARK + "C")      # another person is brought back meanwhile
        newcomer = floor.sign_in("D")                                           # somebody signs in
        self.assertIsNotNone(floor.signins.projects_for(newcomer))
        floor.signins.out(newcomer)                                             # and out
        self.assertTrue(waiting.is_alive())
        self.assertEqual(floor.kms.did("Decrypt")[0][4], kms.TIMEOUT)           # and the one who waits, waits five seconds at most: that is all KMS is given
        self.assertLessEqual(kms.TIMEOUT, 5)
        floor.kms.gate.set()
        waiting.join(5)
        self.assertEqual(got, [None])
        self.assertEqual(len(floor.kept()), 2)                                  # their record stays, for when KMS answers

    def test_two_requests_on_one_cookie_arriving_together_make_one_unlocking_and_one_renewal(self):
        floor = self.floor
        sid = floor.sign_in("A")
        floor.restart()
        floor.gh.gate = threading.Event()
        floor.gh.answers = [pair("B"), NO]                                      # a second use of the refresh token would be refused
        got = []
        first = threading.Thread(target=lambda: got.append(floor.signins.projects_for(sid)))
        first.start()
        self.assertTrue(floor.gh.asking.wait(5))
        second = threading.Thread(target=lambda: got.append(floor.signins.projects_for(sid)))
        second.start()
        second.join(0.2)
        self.assertTrue(second.is_alive())                                      # the second waits for the first
        floor.gh.gate.set()
        first.join(5), second.join(5)
        self.assertEqual((len(floor.kms.did("Decrypt")), len(floor.gh.renewals())), (1, 1))
        self.assertEqual([mine.token for mine in got], [TOKEN_MARK + "B"] * 2)
        self.assertIs(got[0], got[1])
        self.assertEqual((len(floor.signins.signed), floor.signins.waking), (1, {}))

    def test_a_run_that_dies_between_githubs_answer_and_the_save_costs_a_sign_in_and_nothing_worse(self):
        floor = self.floor
        sid = floor.sign_in("A")
        before = dict(floor.place.held)
        floor.restart()
        floor.place.fail = True                                                 # GitHub answers, and the new refresh token never reaches the kept place
        floor.gh.answers = [pair("B")]
        self.assertEqual(floor.signins.projects_for(sid).token, TOKEN_MARK + "B")      # this run carries on: the person notices nothing
        self.assertEqual(floor.place.held, before)
        floor.place.fail = False
        floor.restart()                                                         # ...and then it dies. The next run finds the spent refresh token
        floor.gh.answers = [NO]                                                 # which GitHub refuses, as it refuses any that was used
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertEqual(floor.gh.renewals()[-1]["refresh_token"], REFRESH_MARK + "A")
        self.assertEqual((floor.signins.signed, floor.kept()), ({}, []))        # the person signs in again; nobody else is signed in as them, and nothing is left kept
        self.assertTrue(any("S3 refused to keep it" in line for line in floor.said))

    def test_signing_out_after_a_restart_removes_the_record_without_unlocking_it(self):
        floor = self.floor
        sid = floor.sign_in("A")
        floor.restart()
        floor.signins.out(sid)                                                  # the first thing this browser does after the restart
        self.assertEqual((floor.text(), floor.kms.did("Decrypt")), (stay.NOTHING, []))
        self.assertIsNone(floor.signins.projects_for(sid))

    def test_signing_out_while_being_brought_back_leaves_nobody_signed_in(self):
        floor = self.floor
        sid = floor.sign_in("A")
        floor.restart()
        floor.gh.gate, floor.gh.answers = threading.Event(), [pair("B")]
        got = []
        waking = threading.Thread(target=lambda: got.append(floor.signins.projects_for(sid)))
        waking.start()
        self.assertTrue(floor.gh.asking.wait(5))
        floor.signins.out(sid)
        floor.gh.gate.set()
        waking.join(5)
        self.assertEqual((got, floor.signins.signed, floor.kept()), ([None], {}, []))

    def test_signing_out_while_the_door_is_being_asked_leaves_nobody_signed_in(self):
        floor = self.floor
        sid = floor.sign_in("A")
        floor.restart()
        floor.door_gate, floor.gh.answers = threading.Event(), [pair("B")]
        got = []
        waking = threading.Thread(target=lambda: got.append(floor.signins.projects_for(sid)))
        waking.start()
        self.assertTrue(floor.at_the_door.wait(5))                              # GitHub has renewed, and the new refresh token is kept
        floor.signins.out(sid)
        floor.door_gate.set()
        waking.join(5)
        self.assertEqual((got, floor.signins.signed, floor.kept()), ([None], {}, []))

    def test_a_renewed_token_that_is_somebody_elses_lets_nobody_in(self):
        floor = self.floor
        sid = floor.sign_in("A")
        floor.restart()
        floor.who_is["B"] = "somebody-else"                                     # GitHub says the renewed token is not the person the record names
        floor.gh.answers = [pair("B")]
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertEqual((floor.signins.signed, floor.kept()), ({}, []))

    def test_a_sign_in_made_one_way_is_not_brought_back_by_a_server_that_now_signs_people_in_the_other(self):
        for was in (True, False):
            floor = self.floor = Floor(one_click=was)
            sid = floor.sign_in("A")
            floor.restart(one_click=not was)
            self.assertIsNone(floor.signins.projects_for(sid))
            self.assertEqual((floor.kms.did("Decrypt"), floor.gh.renewals(), floor.kept()), ([], [], []))

    def test_when_githubs_tokens_no_longer_lapse_the_person_is_brought_back_and_nothing_more_is_kept(self):
        floor = self.floor
        sid = floor.sign_in("A")
        floor.restart()
        floor.gh.answers = [pair("B", lasts=None, refresh=False)]
        self.assertEqual(floor.signins.projects_for(sid).token, TOKEN_MARK + "B")
        self.assertEqual((floor.kept(), floor.signins.signed[sid]["refresh"], floor.signins.signed[sid]["kept"]), ([], None, None))
        self.assertLessEqual(floor.signins.signed[sid]["until"], T0 + WEEK)

    def test_a_full_house_is_not_made_fuller_and_the_record_waits(self):
        floor = self.floor
        sid = floor.sign_in("A")
        floor.restart()
        with mock.patch.object(app, "MAX_SESSIONS", 2):
            others = [floor.sign_in(mark) for mark in "BC"]
            self.assertIsNone(floor.signins.projects_for(sid))                  # every place is a signed-in person's
            self.assertEqual((floor.kms.did("Decrypt"), len(floor.kept()), sorted(floor.signins.signed)), ([], 3, sorted(others)))      # nobody was put out, and nothing was spent
            floor.signins.out(others[0])
            floor.gh.answers = [pair("D")]
            self.assertIsNotNone(floor.signins.projects_for(sid))


class TurnedOff(unittest.TestCase):
    def test_a_server_started_without_the_setting_removes_what_an_earlier_run_kept(self):
        floor, said = Floor(), []
        floor.sign_in("A")
        self.assertEqual(len(floor.kept()), 1)
        stay.forget(floor.place, said.append)
        self.assertEqual(floor.text(), stay.NOTHING)                            # a place that cannot delete has it written empty
        self.assertEqual(said, ["Sign-ins are not kept by this server, so what an earlier run kept of them has been removed."])
        saves = len(floor.place.saves)
        stay.forget(floor.place, said.append)                                   # and the next start finds nothing to do, and says nothing
        self.assertEqual((len(floor.place.saves), len(said)), (saves, 1))
        self.assertEqual(floor.kms.did("Decrypt"), [])                          # nothing was unlocked to do it

    def test_in_a_directory_the_file_itself_is_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            place = keep.Files(pathlib.Path(tmp))
            place.save(stay.NAME, '{"format": 1, "server": "x", "sessions": [{"refresh": "locked"}]}')
            place.save("example__shop.history.json", "{}")
            stay.forget(place)
            self.assertEqual(sorted(os.listdir(tmp)), ["example__shop.history.json"])      # and the history is left alone
            stay.forget(place)                                                  # nothing there: nothing to do

    def test_when_it_cannot_be_told_whether_anything_is_there_it_is_written_empty_anyway(self):
        place, said = Place(), []
        place.load = lambda name: (_ for _ in ()).throw(keep.KeepError("S3 refused to give back it (HTTP 403)."))      # S3's answer for "not there" to a container that may not list
        stay.forget(place, said.append)
        self.assertEqual((place.held, said), ({stay.NAME: stay.NOTHING}, []))

    def test_what_could_not_be_removed_is_said_and_stops_nothing(self):
        place, said = Place(), []
        place.held[stay.NAME] = "something"
        place.save = lambda name, text: (_ for _ in ()).throw(keep.KeepError("S3 refused to keep it (HTTP 403)."))
        stay.forget(place, said.append)
        self.assertEqual(len(said), 1)
        self.assertIn("could not be removed", said[0])

    def test_nobody_is_brought_back_by_a_server_that_does_not_keep_sign_ins(self):
        floor = Floor()
        sid = floor.sign_in("A")
        floor.restart(keeps=False)
        self.assertIsNone(floor.signins.projects_for(sid))
        self.assertEqual((floor.kms.did("Decrypt"), floor.gh.renewals()), ([], []))


class TheKey(unittest.TestCase):
    """factory/kms.py: the request as AWS describes it, and what goes wrong said without anything secret."""

    def key(self, opener, **more):
        return kms.Key(KEY, "eu-west-2", access=lambda: ACCESS, opener=opener, clock=lambda: datetime.datetime(2026, 1, 2, 3, 4, 5, tzinfo=datetime.timezone.utc), **more)

    def test_locking_and_unlocking_are_the_requests_aws_describes(self):
        made_up = Kms()
        key = self.key(made_up)
        locked = key.lock(b"something small", {"server": SERVER, "session": "abc"})
        self.assertEqual(key.unlock(locked, {"server": SERVER, "session": "abc"}), b"something small")
        (target, url, headers, body, timeout), (target2, url2, headers2, body2, _) = made_up.asked
        self.assertEqual((url, url2), ("https://kms.eu-west-2.amazonaws.com/",) * 2)
        self.assertEqual((headers["x-amz-target"], headers2["x-amz-target"]), ("TrentService.Encrypt", "TrentService.Decrypt"))
        self.assertEqual((headers["content-type"], timeout), ("application/x-amz-json-1.1", 5))
        self.assertEqual(body, {"KeyId": KEY, "Plaintext": base64.b64encode(b"something small").decode(), "EncryptionContext": {"server": SERVER, "session": "abc"}})
        self.assertEqual(body2, {"KeyId": KEY, "CiphertextBlob": locked, "EncryptionContext": {"server": SERVER, "session": "abc"}})
        # signed for KMS in the key's region, with the session token the container was given, and every header that matters signed
        self.assertTrue(headers["authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20260102/eu-west-2/kms/aws4_request, SignedHeaders=content-type;host;x-amz-content-sha256;x-amz-date;x-amz-security-token;x-amz-target, Signature="))
        self.assertEqual((headers["x-amz-date"], headers["x-amz-security-token"], headers["host"]), ("20260102T030405Z", ACCESS["token"], "kms.eu-west-2.amazonaws.com"))

    def test_the_one_signer_signs_for_kms_as_it_does_for_s3(self):
        now = datetime.datetime(2026, 1, 2, tzinfo=datetime.timezone.utc)
        s3, for_kms = (keep.sign("POST", "h", "/", {}, "e" * 64, "eu-west-2", ACCESS, now, **more)["Authorization"] for more in ({}, {"service": "kms"}))
        self.assertIn("/eu-west-2/s3/aws4_request", s3)
        self.assertIn("/eu-west-2/kms/aws4_request", for_kms)
        self.assertNotEqual(s3.rsplit("Signature=", 1)[1], for_kms.rsplit("Signature=", 1)[1])

    def test_other_words_another_key_or_other_bytes_do_not_unlock(self):
        made_up = Kms()
        key = self.key(made_up)
        locked = key.lock(b"something small", {"server": SERVER})
        for work in (lambda: key.unlock(locked, {"server": "https://other.example.com"}), lambda: key.unlock(locked, {"server": SERVER, "more": "words"}),
                     lambda: kms.Key("alias/another", "eu-west-2", access=lambda: ACCESS, opener=made_up).unlock(locked, {"server": SERVER}),
                     lambda: key.unlock(base64.b64encode(b"never locked by anybody").decode(), {"server": SERVER})):
            with self.assertRaises(kms.Refused) as said:
                work()
            self.assertEqual(str(said.exception), "KMS refused (InvalidCiphertextException).")

    def test_nothing_is_locked_or_unlocked_without_words_and_nothing_that_is_not_small(self):
        made_up = Kms()
        key = self.key(made_up)
        for work in (lambda: key.lock(b"x", {}), lambda: key.lock(b"x", {"a": 1}), lambda: key.lock(b"", {"a": "b"}), lambda: key.lock(b"x" * 4097, {"a": "b"}), lambda: key.lock("text", {"a": "b"}),
                     lambda: key.unlock("not base64 !!", {"a": "b"}), lambda: key.unlock(None, {"a": "b"}), lambda: key.unlock("QUJDREVGR0hJSktMTU5PUA==", {})):
            with self.assertRaises(kms.Refused):
                work()
        self.assertEqual(made_up.asked, [])

    def test_a_no_about_the_locked_bytes_a_no_about_the_key_and_no_answer_are_told_apart(self):
        made_up = Kms()
        key = self.key(made_up)
        for how, words, about_the_key in (("AccessDeniedException", "KMS will not just now (AccessDeniedException).", True), ("DisabledException", "KMS will not just now (DisabledException).", True),
                                          ("SomethingNew", "KMS will not just now (HTTP 400).", False), ("ThrottlingException", "KMS will not just now (ThrottlingException).", False),
                                          ("KMSInternalException", "KMS will not just now (KMSInternalException).", False), ("down", "KMS could not be reached (URLError).", False)):
            made_up.how = how
            for work in (lambda: key.lock(b"x", {"a": "b"}), lambda: key.unlock("QUJDREVGR0hJSktMTU5PUA==", {"a": "b"})):
                with self.assertRaises(kms.Unreachable) as said:                # none of these says anything about what was to be unlocked
                    work()
                self.assertEqual((str(said.exception), said.exception.about_the_key), (words, about_the_key))
        for kind in ("KMSInvalidStateException", "NotFoundException", "KeyUnavailableException", "InvalidKeyUsageException"):
            self.assertIn(kind, kms.THE_KEY)
        self.assertEqual(kms.SPOILED, ("InvalidCiphertextException", "IncorrectKeyException"))      # the only two that drop anything (the test above this one shows the first)

    def test_what_goes_wrong_is_said_without_the_token_the_access_or_kms_own_words(self):
        def redirect(req, timeout):
            raise httperror.HTTPError(req.full_url, 302, "Found", {"Location": "https://elsewhere.example.com/"}, io.BytesIO(REFRESH_MARK.encode()))

        def no_access():
            raise keep.KeepError("The container's AWS access could not be read (URLError).")
        ways = [(lambda req, timeout: Resp((REFRESH_MARK + " is not json").encode()), {}), (lambda req, timeout: Resp([REFRESH_MARK]), {}), (lambda req, timeout: Resp({"CiphertextBlob": 7, "Plaintext": "!!"}), {}),
                (redirect, {}), (lambda req, timeout: (_ for _ in ()).throw(TimeoutError(ACCESS["secret"])), {}), (Kms(), {"access": no_access})]
        for how in ("AccessDeniedException", "ThrottlingException", "KMSInternalException", "down", "SomethingNew"):
            ways.append((Kms(), {}))
            ways[-1][0].how = how
        for opener, more in ways:
            key = kms.Key(KEY, "eu-west-2", **{"access": lambda: ACCESS, "opener": opener, **more})
            for work in (lambda: key.lock((REFRESH_MARK + "A").encode(), {"server": SERVER}), lambda: key.unlock("QUJDREVGR0hJSktMTU5PUA==", {"server": SERVER})):
                with self.assertRaises((kms.Refused, kms.Unreachable)) as said:
                    work()
                for mark in (REFRESH_MARK, ACCESS["secret"], ACCESS["token"], ACCESS["id"], KMS_WORDS, "QUJDREVGR0hJSktMTU5PUA", "elsewhere"):
                    self.assertNotIn(mark, str(said.exception))
                    self.assertNotIn(mark, repr(said.exception))
                self.assertIsNone(said.exception.__cause__)                     # nothing of what went wrong rides along
                self.assertTrue(said.exception.__suppress_context__ or said.exception.__context__ is None)

    def test_a_redirect_from_kms_is_followed_nowhere(self):
        self.assertIs(kms.Key(KEY, "eu-west-2").opener, signin.straight)

    def test_a_key_is_named_by_its_id_an_alias_or_its_whole_name_and_its_region_is_known(self):
        here = {"AWS_REGION": "eu-west-2"}
        for named in ("11111111-2222-3333-4444-555555555555", "mrk-0123456789abcdef0123456789abcdef", "alias/factory-floor-shop-sign-ins", KEY, "arn:aws:kms:eu-west-2:123456789012:alias/factory-floor-shop-sign-ins"):
            self.assertEqual((kms.key(named, here).key, kms.key(named, here).region), (named, "eu-west-2"))
        self.assertEqual(kms.key(KEY.replace("eu-west-2", "us-east-1"), here).region, "us-east-1")      # a whole name says its own region
        self.assertEqual(kms.key(KEY, {}).region, "eu-west-2")
        for bad, env, words in (("", here, "takes an AWS KMS key"), ("a key with spaces", here, "takes an AWS KMS key"), ("alias/x?y", here, "takes an AWS KMS key"),
                                ("https://kms.example.com/key", here, "takes an AWS KMS key"), ("alias/shop", {}, "needs AWS_REGION"), ("alias/shop", {"AWS_REGION": "nowhere"}, "needs AWS_REGION")):
            with self.assertRaises(ValueError) as said:
                kms.key(bad, env)
            self.assertIn(words, str(said.exception))
            if bad:
                self.assertNotIn(bad, str(said.exception))


class OverTheWire(unittest.TestCase):
    """The real handler, hosted, started again: the same cookie, and what the page is told."""

    def setUp(self):
        self.floor, self.seen = Floor(), []
        self.serve()

    def serve(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.handler(None, b"<p>the page</p>", self.floor.signins, app.Site(SERVER), app.Callers(most=50, seconds=600, clock=lambda: 0.0)))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.port = self.server.server_address[1]
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, sid=None, more=()):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Host": NAME, "X-Forwarded-For": "203.0.113.9", **({"Cookie": "; ".join([*([f"__Host-factory_session={sid}"] if sid else []), *more])} if sid or more else {})}
        if method == "POST":
            headers.update({"Content-Type": "application/json", "X-Factory": "decide", "Origin": SERVER})
        conn.request(method, path, body="{}" if method == "POST" else None, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode()
        conn.close()
        self.seen.append(f"{resp.status} {resp.reason}\n{resp.msg}\n{raw}")
        return resp.status, raw, resp.msg

    @staticmethod
    def session_cookie(headers):
        """(the session's id, its other parts) from the one Set-Cookie that names the session, or (None, None)."""
        for line in headers.get_all("Set-Cookie") or []:
            if line.startswith("__Host-factory_session="):
                first, *parts = line.split("; ")
                return first.split("=", 1)[1], parts
        return None, None

    def by_one_click(self, answer):
        """Signed in over the wire, the way a browser is: off to GitHub and back. -> (the session's id, its cookie's parts)"""
        code, _, headers = self.ask("GET", "/signin/start")
        attempt = next(line.split(";")[0] for line in headers.get_all("Set-Cookie") if line.startswith("__Host-factory_signin="))
        state = dict(urllib.parse.parse_qsl(headers["Location"].partition("?")[2]))["state"]
        self.floor.gh.answers = [answer]
        code, _, headers = self.ask("GET", f"/signin/callback?code=the-code&state={state}", more=[attempt])
        self.assertEqual(code, 200)
        return self.session_cookie(headers)

    def test_the_session_cookie_lasts_as_long_as_the_session_may_and_no_longer(self):
        for answer, lasts in ((pair("A"), WEEK),                                                    # renewable: the week
                              (pair("A", lasts=None, refresh=False), app.SESSION_SECONDS),          # a token that does not lapse: twelve hours
                              (pair("A", lasts=3600, refresh=False), 3600),                         # a token that lapses and cannot be renewed: its own hour
                              ({**pair("A"), "refresh_token_expires_in": 86400}, 86400)):           # a refresh token GitHub gives a day: a day
            sid, parts = self.by_one_click(answer)
            self.assertEqual(parts, ["Path=/", "HttpOnly", "SameSite=Strict", "Secure", f"Max-Age={lasts}"])      # every other part as it was
            self.assertEqual(self.floor.signins.signed[sid]["until"] - self.floor.now[0], lasts)   # never longer than the server will honour

    def test_a_sign_in_by_code_is_given_its_lifetime_when_the_person_has_approved_and_only_the_time_left_after(self):
        floor = self.floor = Floor(one_click=False)
        self.serve()
        code, _, headers = self.ask("POST", "/api/v1/sign-in")
        sid, parts = self.session_cookie(headers)
        self.assertEqual(parts, ["Path=/", "HttpOnly", "SameSite=Strict", "Secure"])      # only an attempt so far: nothing to last
        floor.now[0] += 6
        floor.gh.answers = [{"error": "authorization_pending"}]
        code, raw, headers = self.ask("POST", "/api/v1/sign-in/check", sid)                # not approved yet: no cookie is given
        self.assertEqual((json.loads(raw), headers.get_all("Set-Cookie")), ({"state": "waiting"}, None))
        floor.now[0] += 6
        floor.gh.answers = [pair("A")]
        code, raw, headers = self.ask("POST", "/api/v1/sign-in/check", sid)
        self.assertEqual(json.loads(raw), {"state": "signed_in"})
        self.assertEqual(self.session_cookie(headers), (sid, ["Path=/", "HttpOnly", "SameSite=Strict", "Secure", f"Max-Age={WEEK}"]))      # the same session, now with its week
        floor.now[0] += 2 * 86400 + 0.5
        code, raw, headers = self.ask("POST", "/api/v1/sign-in/check", sid)                # asked again two days on: the time left, rounded down, not a week from now
        self.assertEqual(self.session_cookie(headers), (sid, ["Path=/", "HttpOnly", "SameSite=Strict", "Secure", f"Max-Age={WEEK - 2 * 86400 - 1}"]))

    def test_nothing_gives_the_cookie_again_not_a_renewal_and_not_a_restart(self):
        floor = self.floor
        sid, parts = self.by_one_click(pair("A"))
        self.assertIn(f"Max-Age={WEEK}", parts)
        floor.now[0] += HOURS                                                   # the token is renewed on this request
        floor.gh.answers = [pair("B")]
        for path in ("/api/v1/me", "/api/v1/projects"):
            code, _, headers = self.ask("GET", path, sid)
            self.assertEqual((code, headers.get_all("Set-Cookie")), (200, None))
        self.assertEqual(len(floor.gh.renewals()), 1)
        floor.now[0] += 3 * 86400
        floor.restart()                                                         # and three days on it is restarted
        self.serve()
        floor.gh.answers = [pair("C")]
        for path in ("/api/v1/me", "/api/v1/projects", "/"):                    # brought back by the cookie the browser already holds: it is not set again,
            code, raw, headers = self.ask("GET", path, sid)                     # so the browser's own count of the week goes on from where it was
            self.assertEqual((code, headers.get_all("Set-Cookie")), (200, None))
        self.assertEqual((len(floor.gh.renewals()), floor.signins.left(sid)), (2, WEEK - HOURS - 3 * 86400))
        self.assertEqual(floor.signins.signed[sid]["until"], int(T0) + WEEK)

    def test_signing_out_and_a_sign_in_that_was_ended_still_take_the_cookie_away(self):
        floor = self.floor
        sid, _ = self.by_one_click(pair("A"))
        code, _, headers = self.ask("POST", "/api/v1/sign-out", sid)
        self.assertEqual(self.session_cookie(headers), ("", ["Path=/", "HttpOnly", "SameSite=Strict", "Secure", "Max-Age=0"]))
        sid, _ = self.by_one_click(pair("B"))
        code, _, headers = self.ask("GET", "/signin/start", sid)                # beginning again from a signed-in browser
        self.assertEqual(self.session_cookie(headers), ("", ["Path=/", "HttpOnly", "SameSite=Strict", "Secure", "Max-Age=0"]))
        self.assertIsNone(floor.signins.left(sid))
        for nobody in (None, "", "x" * 43, 7):
            self.assertIsNone(floor.signins.left(nobody))

    def test_on_your_own_machine_the_cookie_is_as_it_was(self):
        floor = Floor(one_click=False)
        local = app.SignIns("Iv1.client", "example/shop", opener=floor.gh, clock=lambda: floor.now[0], make=Person)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.handler(None, b"<p>the page</p>", local))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        host = f"127.0.0.1:{server.server_address[1]}"

        def post(path, cookie=None):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
            conn.request("POST", path, body="{}", headers={"Host": host, "Origin": "http://" + host, "Content-Type": "application/json", "X-Factory": "decide", **({"Cookie": cookie} if cookie else {})})
            resp = conn.getresponse()
            raw = resp.read().decode()
            conn.close()
            return json.loads(raw), resp.msg.get_all("Set-Cookie")
        _, given = post("/api/v1/sign-in")
        self.assertEqual(given[0].split("; ")[1:], ["Path=/", "HttpOnly", "SameSite=Strict"])
        floor.now[0] += 6
        floor.gh.answers = [pair("A")]
        self.assertEqual(post("/api/v1/sign-in/check", given[0].split(";")[0]), ({"state": "signed_in"}, None))      # no lifetime, and nothing given again

    def me(self, sid=None):
        found = json.loads(self.ask("GET", "/api/v1/me", sid)[1])
        return found["sign_in_lasts"], found["sign_in_survives_restart"]

    def test_the_page_is_told_how_long_a_sign_in_lasts_and_whether_an_update_ends_it_as_the_server_knows_them(self):
        floor = self.floor
        self.assertEqual(self.me(), (WEEK, True))                               # nobody has signed in yet: a renewable sign-in's week, on a server that keeps them
        week, _ = self.by_one_click(pair("A"))
        self.assertEqual(self.me(week), (WEEK, True))
        floor.now[0] += 3 * 86400                                               # it is how long the sign-in lasts, not how long is left: the page says "up to"
        floor.gh.answers = [pair("B")]
        self.assertEqual(self.me(week), (WEEK, True))
        short, _ = self.by_one_click(pair("C", lasts=None, refresh=False))      # this app's tokens are not renewed: twelve hours,
        self.assertEqual(self.me(short), (app.SESSION_SECONDS, False))          # and nothing of it is kept, so an update ends it, whatever the server keeps
        self.assertEqual(self.me(), (app.SESSION_SECONDS, False))               # and that is what a newcomer is now told to expect
        self.assertEqual(self.me(week), (WEEK, True))                           # each person is told of their own
        floor.restart()
        self.serve()
        floor.gh.answers = [pair("D")]
        self.assertEqual(self.me(week), (WEEK, True))                           # brought back after a restart: still the week it was
        floor.start(keeps=False)                                                # a server that keeps none
        self.serve()
        self.assertEqual(self.me(), (WEEK, False))
        sid, _ = self.by_one_click(pair("E"))
        self.assertEqual(self.me(sid), (WEEK, False))
        for answer in self.seen:
            for mark in (TOKEN_MARK, REFRESH_MARK, SECRET_MARK):
                self.assertNotIn(mark, answer)

    def test_on_your_own_machine_the_page_is_told_neither(self):
        floor = Floor(one_click=False)
        local = app.SignIns("Iv1.client", "example/shop", opener=floor.gh, clock=lambda: floor.now[0], make=Person)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.handler(None, b"<p>the page</p>", local))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        conn.request("GET", "/api/v1/me")
        me = json.loads(conn.getresponse().read())
        conn.close()
        self.assertEqual((me["sign_in"], "sign_in_lasts" in me, "sign_in_survives_restart" in me), (True, False, False))      # there the cookie goes when the browser closes

    def test_the_page_is_told_whether_sign_ins_are_kept_and_nothing_more(self):
        me = json.loads(self.ask("GET", "/api/v1/me")[1])
        self.assertEqual((me["sign_ins_kept"], me["signed_in"]), (True, False))
        self.assertEqual(sorted(me), ["factory_version", "let_in", "login", "may", "one_click", "read_only", "sign_in", "sign_in_lasts", "sign_in_survives_restart", "sign_ins_kept", "signed_in", "where"])
        sid = self.floor.sign_in("A")
        me = json.loads(self.ask("GET", "/api/v1/me", sid)[1])
        self.assertEqual((me["sign_ins_kept"], me["signed_in"]), (True, True))
        self.floor.start(keeps=False)
        self.serve()
        self.assertIs(json.loads(self.ask("GET", "/api/v1/me")[1])["sign_ins_kept"], False)

    def test_the_same_cookie_is_signed_in_after_a_restart_and_signing_out_ends_it_for_good(self):
        floor = self.floor
        sid = floor.sign_in("A")
        self.assertEqual(self.ask("GET", "/api/v1/projects", sid)[0], 200)
        floor.restart()
        self.serve()
        floor.kms.how = "down"                                                  # KMS cannot be asked: the page is told nobody is signed in, and the cookie is left alone
        code, raw, headers = self.ask("GET", "/api/v1/projects", sid)
        self.assertEqual((code, json.loads(raw), headers.get_all("Set-Cookie")), (401, {"error": "Sign in with GitHub to see this.", "sign_in": True}, None))
        self.assertIs(json.loads(self.ask("GET", "/api/v1/me", sid)[1])["signed_in"], False)
        floor.kms.how = None
        floor.now[0] += app.RENEW_AGAIN + 1
        floor.gh.answers = [pair("B")]
        code, raw, _ = self.ask("GET", "/api/v1/me", sid)                       # the same cookie, a little later
        self.assertEqual((code, json.loads(raw)["signed_in"]), (200, True))
        self.assertEqual(self.ask("GET", "/api/v1/projects", sid)[0], 200)
        code, _, headers = self.ask("POST", "/api/v1/sign-out", sid)
        self.assertEqual((code, floor.text()), (200, stay.NOTHING))
        floor.restart()
        self.serve()
        self.assertEqual(self.ask("GET", "/api/v1/projects", sid)[0], 401)
        for answer in self.seen:                                                # and in every answer of all that, nothing secret
            for mark in (TOKEN_MARK, REFRESH_MARK, SECRET_MARK, ACCESS["secret"], ACCESS["token"], ACCESS["id"], KMS_WORDS, KEY, hash_of(sid), *floor.kms.held):
                self.assertNotIn(mark, answer)
        for mark in (TOKEN_MARK, REFRESH_MARK, SECRET_MARK, ACCESS["secret"], KMS_WORDS, sid, *floor.kms.held):
            self.assertNotIn(mark, "\n".join(floor.said))


class ThePagesWords(unittest.TestCase):
    """What the page tells people about staying signed in: the sentence, from the server's figures."""

    def setUp(self):
        self.page = (pathlib.Path(app.__file__).with_name("app_page.html")).read_text(encoding="utf-8")

    def words(self, cases):
        import shutil
        import subprocess
        if not shutil.which("node"):
            self.skipTest("node is not installed")
        script = self.page[self.page.index("function stayWords(me) {"):self.page.index("async function signOut() {")]
        done = subprocess.run(["node", "-e", script + "\nconsole.log(JSON.stringify(" + json.dumps(cases) + ".map(stayWords)))"], capture_output=True, text=True, timeout=30)
        return json.loads(done.stdout or "null")

    def test_the_sentence_is_true_to_the_server_in_each_case(self):
        shared = "On a shared computer, sign out when you leave."
        self.assertEqual(self.words([{"sign_in_lasts": WEEK, "sign_in_survives_restart": True}, {"sign_in_lasts": WEEK, "sign_in_survives_restart": False},
                                     {"sign_in_lasts": app.SESSION_SECONDS, "sign_in_survives_restart": False}, {"sign_in_lasts": 3600, "sign_in_survives_restart": False},
                                     {"sign_in_lasts": 86400, "sign_in_survives_restart": True}, {"sign_in": True}, {"sign_in_lasts": 0}, {"sign_in_lasts": "<b>7</b>"}, None]),
                         ["You stay signed in on this browser for up to 7 days, also after closing it. An update of this floor no longer signs you out. " + shared,
                          "You stay signed in on this browser for up to 7 days, also after closing it. An update of this floor still signs everybody out. " + shared,
                          "You stay signed in on this browser for up to 12 hours, also after closing it. An update of this floor still signs everybody out. " + shared,
                          "You stay signed in on this browser for up to 1 hour, also after closing it. An update of this floor still signs everybody out. " + shared,
                          "You stay signed in on this browser for up to 1 day, also after closing it. An update of this floor no longer signs you out. " + shared,
                          "", "", "", ""])                                        # a server that does not say (your own machine, an older one) is told nothing of

    def test_it_is_on_the_sign_in_card_and_on_both_sign_out_buttons_as_plain_text(self):
        page = self.page
        self.assertIn('<p id="signin-kept" hidden></p>', page)                  # one paragraph of the card, before the button, for both ways of signing in
        self.assertLess(page.index('id="signin-kept"'), page.index('id="signin-go"'))
        self.assertLess(page.index('id="signin-go"'), page.index('id="signin-code"'))
        self.assertIn('kept.textContent = stayWords(me); kept.hidden = !kept.textContent;', page)      # as text, never as markup
        self.assertIn('out.title = words; document.getElementById("nofloor-out").title = words;', page)
        self.assertNotIn("innerHTML", page[page.index("function stayWords(me) {"):page.index("async function signOut() {")])


class SeveralProjects(unittest.TestCase):
    """With the real floors behind the door: each person is asked about afresh, project by project."""

    def setUp(self):
        import test_several_projects as several
        self.several, self.world, self.kms, self.place = several, several.World(self), Kms(), Place()
        self.world.github.lasts = HOURS                                         # tokens that lapse, and so come with a refresh token
        self.start()

    def start(self):
        world = self.world
        staying = stay.Stay(self.place, kms.Key(KEY, "eu-west-2", access=lambda: ACCESS, opener=self.kms), SERVER, WEEK, clock=lambda: world.wall[0], start=lambda work: work())
        world.signins = app.SignIns("Iv1.client", list(world.signins.projects), opener=world.github, clock=lambda: world.wall[0], make=world.signins.make, let_in="write", staying=staying)

    def test_after_a_restart_each_person_sees_their_own_floors_and_one_persons_no_is_nobody_elses(self):
        world, several = self.world, self.several
        world.rights.update({("A", several.SHOP): several.WRITE, ("B", several.SITE): several.WRITE, ("C", several.SHOP): several.WRITE, ("C", several.TILL): several.WRITE})
        sids = {who: world.sign_in(who)[1] for who in "ABC"}
        self.assertEqual(sorted(r["login"] for r in json.loads(self.place.held[stay.NAME])["sessions"]), ["person-a", "person-b", "person-c"])
        self.start()                                                            # restarted
        world.asked.clear()
        world.rights[("A", several.SHOP)] = "gone"                              # meanwhile GitHub stopped letting A in to the one project that was theirs
        world.github.renewed = "A"
        self.assertIsNone(world.signins.projects_for(sids["A"]))                # A is not brought back, and nothing of A's stays kept
        self.assertEqual(sorted(set(world.asked)), [("A", several.SHOP), ("A", several.SITE), ("A", several.TILL)])      # having been asked about on each project, as at sign-in
        world.github.renewed = "B"
        mine = world.signins.projects_for(sids["B"])
        self.assertEqual(several.ids(mine.listing()), [several.SITE])           # B is, and sees B's own floor
        with self.assertRaises(app.NotFound):
            mine.floor(several.SHOP)                                            # and no other, as before the restart
        world.github.renewed = "C"
        self.assertEqual(several.ids(world.signins.projects_for(sids["C"]).listing()), [several.SHOP, several.TILL])
        kept = json.loads(self.place.held[stay.NAME])["sessions"]
        self.assertEqual(sorted(r["login"] for r in kept), ["person-b", "person-c"])
        self.assertEqual(sorted(world.signins.signed), sorted([sids["B"], sids["C"]]))

    def test_when_github_cannot_say_about_any_project_nobody_is_brought_back_on_a_guess(self):
        world, several = self.world, self.several
        world.rights[("A", several.SHOP)] = several.WRITE
        sid = world.sign_in("A")[1]
        self.start()
        world.rights.update({("A", name): "down" for name in (several.SHOP, several.SITE, several.TILL)})
        world.github.renewed = "A"
        self.assertIsNone(world.signins.projects_for(sid))
        self.assertEqual((world.signins.signed, len(json.loads(self.place.held[stay.NAME])["sessions"])), ({}, 1))      # not let in, and not forgotten either
        world.rights[("A", several.SHOP)] = several.WRITE
        world.later(app.REFUSED_SECONDS + app.RENEW_AGAIN + 1)
        self.assertEqual(several.ids(world.signins.projects_for(sid).listing()), [several.SHOP])


class Starting(unittest.TestCase):
    """How the server is started with the setting, and every start it is refused at, in words."""

    HOSTED = ("--repo", "example/shop", "--sign-in", "Iv1.abcdef0123456789", "--hosted", SERVER, "--no-open")
    AWS = {"AWS_REGION": "eu-west-2", "AWS_ACCESS_KEY_ID": ACCESS["id"], "AWS_SECRET_ACCESS_KEY": ACCESS["secret"]}

    def run_main(self, *argv, env=None):
        out, err, made = io.StringIO(), io.StringIO(), []

        def signins(*a, **how):
            made.append(how)
            raise OSError("stop here: nothing is listened on in a test")
        with mock.patch.dict(os.environ, env or {}, clear=True), contextlib.redirect_stderr(err), contextlib.redirect_stdout(out), mock.patch.object(app, "SignIns", signins):
            try:
                code = app.main(list(argv))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue() + err.getvalue(), made

    def test_it_is_off_unless_a_key_is_named_and_then_the_sign_ins_are_given_somewhere_to_stay(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, said, made = self.run_main(*self.HOSTED, "--keep", tmp, env=self.AWS)
            self.assertIsNone(made[0]["staying"])
            self.assertNotIn("Sign-ins are kept", said)
            for how in ({"argv": ("--keep-sign-ins", KEY), "env": self.AWS}, {"argv": (), "env": {**self.AWS, "FACTORY_SESSIONS_KEY": "alias/factory-floor-shop-sign-ins"}}):
                code, said, made = self.run_main(*self.HOSTED, "--keep", tmp, *how["argv"], env=how["env"])
                staying = made[0]["staying"]
                self.assertIsInstance(staying, stay.Stay)
                self.assertEqual((staying.server, staying.longest, staying.key.region, staying.keeper.directory), (SERVER, WEEK, "eu-west-2", pathlib.Path(tmp)))
                self.assertIn("Sign-ins are kept in the directory", said)
                self.assertIn("no access token", said)
                self.assertNotIn(ACCESS["secret"], said)

    def test_every_start_that_cannot_keep_them_safely_is_refused_in_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            for argv, env, words in ((("--keep-sign-ins", KEY), self.AWS, "goes with --hosted and --keep"),                       # nowhere to keep them
                                     (("--keep", tmp, "--keep-sign-ins", "a key with spaces"), self.AWS, "takes an AWS KMS key"),
                                     (("--keep", tmp, "--keep-sign-ins", "alias/shop"), {k: v for k, v in self.AWS.items() if k != "AWS_REGION"}, "needs AWS_REGION"),
                                     (("--keep", tmp, "--keep-sign-ins", KEY), {"AWS_REGION": "eu-west-2"}, "was given no AWS access")):      # a plain directory, and no KMS to be had
                code, said, made = self.run_main(*self.HOSTED, *argv, env=env)
                self.assertEqual((code, made), (2, []), argv)
                self.assertIn(words, said)
                self.assertIn("Nothing was started.", said)
                self.assertEqual(os.listdir(tmp), [])                           # and nothing was kept any other way
            code, said, made = self.run_main("--repo", "example/shop", "--sign-in", "Iv1.abcdef0123456789", "--no-open", "--keep-sign-ins", KEY, env=self.AWS)
            self.assertEqual((code, made), (2, []))                             # on your own machine there is nothing to keep them beside
            self.assertIn("goes with --hosted and --keep", said)
        self.assertIn("home-made", self.run_main(*self.HOSTED, "--keep", "/nowhere", "--keep-sign-ins", KEY, env={"AWS_REGION": "eu-west-2"})[1])

    def test_started_without_the_setting_it_deletes_what_was_kept_and_leaves_the_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            keep.Files(pathlib.Path(tmp)).save(stay.NAME, json.dumps({"format": 1, "server": SERVER, "sessions": [{"refresh": "bG9ja2VkLWJ5LWttcw=="}]}))
            keep.Files(pathlib.Path(tmp)).save("example__shop.history.json", "{}")
            code, said, made = self.run_main(*self.HOSTED, "--keep", tmp)
            self.assertIsNone(made[0]["staying"])
            self.assertEqual(os.listdir(tmp), ["example__shop.history.json"])
            self.assertIn("what an earlier run kept of them has been removed", said)
            self.assertNotIn("bG9ja2VkLWJ5LWttcw", said)
            code, said, made = self.run_main(*self.HOSTED, "--keep", tmp)       # and the start after that has nothing to say about it
            self.assertNotIn("removed", said)

    def test_what_was_kept_is_read_back_at_the_start_without_asking_kms_for_anything(self):
        floor = Floor()
        floor.now[0] = time.time()                                              # (the server started here goes by the real clock)
        floor.sign_in("A")
        with tempfile.TemporaryDirectory() as tmp:
            keep.Files(pathlib.Path(tmp)).save(stay.NAME, floor.text())
            with mock.patch.object(kms.signin, "straight", lambda *a, **k: self.fail("KMS was asked at the start")):
                code, said, made = self.run_main(*self.HOSTED, "--keep", tmp, "--keep-sign-ins", KEY, env=self.AWS)
            self.assertEqual(made[0]["staying"].read_back, 1)
            self.assertIn("1 kept from before", said)
            for mark in (REFRESH_MARK, floor.kept()[0]["refresh"], floor.kept()[0]["session"], "octocat"):
                self.assertNotIn(mark, said)


if __name__ == "__main__":
    unittest.main()
