"""Sign-ins kept, so that restarting a hosted server does not sign everybody out. Off unless the server is given
a key to lock them with (`--keep-sign-ins KEY`, docs/HOSTING.md).

A session lives in the server's memory: the person's GitHub token, the refresh token that buys the next one, and
when it must end (app.SignIns). A restart loses all of it. With this on, ONE of those things is kept beyond the
run, locked, and the rest is asked of GitHub again.

WHAT IS KEPT, in one object of its own beside the history (`sign-ins.json` in the kept place, keep.py), never
inside the history, which is shown to people. For each signed-in session:

    session   a SHA-256 of the session's id. The id itself (the cookie's value) is never kept, so what is kept
              cannot be used as a cookie
    login     the person's GitHub name, when GitHub said it
    how       "code" or "click": which way they signed in
    began     when the session began, and
    until     when it must end, both in whole seconds. A restart never moves either
    refresh   the session's REFRESH token, locked by AWS KMS (kms.py). Not the access token: that is never kept

WHAT THE LOCK IS TIED TO. KMS locks each refresh token for a handful of words (`words`): this server's address,
the session's hash, how, began and until. It unlocks only for the very same words. So a locked token copied onto
another record, onto another server, or under a later `until` does not open. The login is not among the words (AWS
writes them in its own record of each request, and that record should not name people): it is checked another way,
against what GitHub says of the renewed token (app.SignIns).

A RECORD IS TRUSTED FOR NOTHING. Reading it back proves nothing about anybody. It is of use only when a browser
brings the cookie whose hash it carries, KMS unlocks its token for its own words, GitHub renews that token, and
the door lets the person in afresh. Nothing is unlocked at the start: a record is opened when its cookie first
arrives (`open`), and a cookie that matches no record costs nothing.

ONE OBJECT, WRITTEN WHOLE, BY ONE WRITER. Every change (a sign-in, a renewal, an ending) rewrites the whole
object, behind the scenes, one write at a time and only the newest: nobody waits for it, and two changes cannot
cross. One object and not one for each session, because the kept place can only be read from and written to by
name: it cannot be listed, and nothing can be deleted from it. One object can be read at the start without
listing, emptied by writing it empty, and a write that failed is mended by the next one, which carries
everything. It stays small: at most `most` records of a few hundred bytes.

A KEY THAT WILL NOT BE USED IS NOT A REASON TO FORGET ANYBODY. When KMS says the key is switched off, or that this
server may not use it, or anything this code does not know, the record stays and is asked about again later: a key
switched off for a few minutes costs nobody their sign-in. Only when KMS says the locked token itself will not do
(not this key's, or not for these words) is the record dropped. A no about the key is a no for every record, so
KMS is then not asked to unlock anything at all for `AGAIN_SECONDS`: however many records somebody put in the kept
place, and however many cookies they send, a key that says no is asked once in that time. But one record's no is
not taken for the key's: the server first locks and unlocks a test value of its own, and when that opens, only the
record that was refused waits (kms.Refusals, and kms.py says why).

WHAT GOES WRONG NEVER STOPS ANYBODY. A token that could not be locked or an object that could not be written is
said once in the log, without anything of the token in it, and tried again later (`nudge`). Until it is kept, a
restart signs that person out, as it always did. What is ill made, out of date, another server's, or will not
unlock is dropped.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time

from . import kms

NAME = "sign-ins.json"
FORMAT = 1
NOTHING = json.dumps({"format": FORMAT, "sessions": []})      # the object when nothing is kept
SESSION = re.compile(r"[0-9a-f]{64}")
LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}")
TOKEN = re.compile(r"[!-~]{1,1024}")                      # the shape of a refresh token: one unbroken run of plain characters
HOWS = ("code", "click")
LARGEST = 8 * 1024 * 1024                                # more text than this is not something this app kept
MOST = 400                                               # records at most: everybody who can be signed in at once, and as many left from the run before
AGAIN_SECONDS = kms.AGAIN_SECONDS                        # what could not be kept is not tried again sooner than this
AHEAD = 300                                              # a record that says it began later than this from now was not written by this app


class Gone(Exception):
    """The record cannot be opened and never will be. It has been dropped."""


class NotNow(Exception):
    """The record could not be opened just now. It is still there."""


def name_of(sid: str) -> str:
    """What a session is kept under: a SHA-256 of its id. The id cannot be had back from it."""
    return hashlib.sha256(str(sid).encode("utf-8", "replace")).hexdigest()


def words(server: str, record: dict) -> dict:
    """The words a record's refresh token is locked for (KMS's "encryption context"). None of them is secret."""
    return {"factory": "sign-in", "server": server, "session": record["session"], "how": record["how"], "began": str(record["began"]), "until": str(record["until"])}


def well_made(one, now: float, longest: float) -> dict | None:
    """One kept record as this app writes them, or None: every part of the kind it is used as, not ended, and
    never longer than a sign-in may last."""
    whole = lambda v: type(v) is int      # noqa: E731  (not True or False, which Python counts as numbers)
    if not isinstance(one, dict) or not (isinstance(one.get("session"), str) and SESSION.fullmatch(one["session"])) or one.get("how") not in HOWS:
        return None
    if not (whole(one.get("began")) and whole(one.get("until")) and 0 < one["until"] - one["began"] <= longest and one["began"] <= now + AHEAD and one["until"] > now):
        return None
    if not (isinstance(one.get("refresh"), str) and kms.LOCKED.fullmatch(one["refresh"])):
        return None
    login = one.get("login")
    return {"session": one["session"], "login": login if isinstance(login, str) and LOGIN.fullmatch(login) else None, "how": one["how"],
            "began": one["began"], "until": one["until"], "refresh": one["refresh"], "live": False}


def read(text, server: str, now: float, longest: float, most: int = MOST) -> dict:
    """What was kept, as {session's hash: record}, with whatever this app could not have written for THIS server
    left out. Whatever is wrong with it, the answer is fewer records, never a failure."""
    try:
        if not isinstance(text, str) or len(text) > LARGEST:
            return {}
        found = json.loads(text)
        if not isinstance(found, dict) or found.get("format") != FORMAT or found.get("server") != server or not isinstance(found.get("sessions"), list):
            return {}
        out = {}
        for one in found["sessions"]:
            record = well_made(one, now, longest)
            if record is not None and record["session"] not in out:
                out[record["session"]] = record
        if len(out) > most:                              # more than this app ever keeps: the ones that end last are the newest
            out = {record["session"]: record for record in sorted(out.values(), key=lambda r: (-r["until"], r["session"]))[:most]}
        return out
    except Exception:  # noqa: BLE001  (RecursionError from text nested too deep is one of them)
        return {}


class Stay:
    """The kept sign-ins of one server. In memory: each record with its token still locked. In the kept place: the
    same, as one object. `put`, `drop` and `sweep` change the memory at once and the object soon after."""

    def __init__(self, keeper, key, server: str, longest: float, clock=time.time, say=None, start=None, most: int = MOST):
        self.keeper, self.key, self.server, self.longest, self.clock, self.most = keeper, key, server, longest, clock, most
        self.say = say or (lambda text: None)
        self.start = start or (lambda work: threading.Thread(target=work, daemon=True).start())
        self.lock, self.records, self.todo, self.count = threading.Lock(), {}, {}, 0      # todo: {hash: (a refresh token waiting to be locked, its turn)}
        self.working, self.again, self.failed, self.told = False, False, None, set()
        self.refusals = kms.Refusals(key, server, clock, AGAIN_SECONDS)      # what KMS refused a moment ago: the key for everybody, or one record alone
        text = None
        try:
            text = keeper.load(NAME)
        except Exception as e:  # noqa: BLE001  begun with nothing: everybody signs in again, as before this was kept
            self._tell("load", str(e) if type(e).__name__ == "KeepError" else f"What was kept could not be read back ({type(e).__name__}).")
        self.records = read(text, server, clock(), longest, most)
        self.read_back = len(self.records)
        # What is in the kept place now, as far as is known. When reading it back left something out, it is
        # written again without.
        self.last = text if text is not None else NOTHING
        if self._written() != self.last:
            self.kick()

    def _tell(self, which: str, text: str) -> None:
        if which not in self.told:
            self.told.add(which)
            self.say(text)

    def _written(self) -> str:
        """The object as it should be now: every record whose token is locked and whose time has not run out."""
        with self.lock:
            now = self.clock()
            for name in [name for name, record in self.records.items() if record["until"] <= now]:
                del self.records[name]
                self.todo.pop(name, None)
            kept = [{k: record[k] for k in ("session", "login", "how", "began", "until", "refresh")} for _, record in sorted(self.records.items()) if record["refresh"]]
        return json.dumps({"format": FORMAT, "server": self.server, "sessions": kept}) if kept else NOTHING

    def find(self, name: str) -> dict | None:
        """What is kept under this hash, without its token: {"login", "how", "began", "until"}. None when nothing
        is, or its time has run out."""
        with self.lock:
            record = self.records.get(name)
            if record is None or record["until"] <= self.clock():
                return None
            return {k: record[k] for k in ("login", "how", "began", "until")}

    def put(self, name: str, login, how: str, began: float, until: float, refresh: str, new: bool) -> bool:
        """Keep this session's refresh token in place of whatever was kept for it. `new`: a session just made.
        Otherwise it takes the place of a record that is there, and only then: a session that was dropped
        meanwhile (signed out, ended) is not brought back by a renewal that was under way. The old locked token is
        let go at once (it is spent), and the new one is locked and written behind the scenes."""
        began, until = int(began), int(until)            # whole seconds, rounded down: never later than the session's own end
        fair = how in HOWS and isinstance(refresh, str) and bool(TOKEN.fullmatch(refresh)) and bool(SESSION.fullmatch(name)) and 0 < until - began <= self.longest
        with self.lock:
            record = self.records.get(name)
            if not fair or (record is None and not new):
                if record is not None:
                    del self.records[name]
                    self.todo.pop(name, None)
                kept = False
            else:
                if record is None:
                    # Full (it never is, unless the kept place was filled by hand): one left from the run before,
                    # that nobody has come back for, makes way, the soonest to end first.
                    left = sorted((r["until"], n) for n, r in self.records.items() if not r["live"])
                    while len(self.records) >= self.most and left:
                        del self.records[left.pop(0)[1]]
                    if len(self.records) >= self.most:
                        return False
                    record = self.records[name] = {"session": name, "login": login if isinstance(login, str) and LOGIN.fullmatch(login) else None, "how": how, "began": began, "until": until}
                record["refresh"], record["live"] = None, True
                self.count += 1
                self.todo[name] = (refresh, self.count)
                kept = True
        self.kick()
        return kept

    def drop(self, name: str) -> bool:
        """Forget what is kept under this hash, here at once and in the kept place soon after."""
        with self.lock:
            had = self.records.pop(name, None)
            self.todo.pop(name, None)
        if had is not None:
            self.kick()
        return had is not None

    def sweep(self) -> None:
        """Records whose time has run out are dropped, and the object written without them."""
        with self.lock:
            now = self.clock()
            over = any(record["until"] <= now for record in self.records.values())
        if over:
            self.kick()

    def open(self, name: str) -> str:
        """The refresh token kept under this hash, unlocked by KMS for the record's own words. Gone: there is
        none, or it will never open (and it has been dropped). NotNow: KMS could not be asked, or the token is
        still waiting to be locked; the record stays."""
        with self.lock:
            record = self.records.get(name)
            if record is None or record["until"] <= self.clock():
                raise Gone
            if name in self.todo or not record["refresh"]:
                raise NotNow
            if self.refusals.waiting(name):
                raise NotNow                             # the key said no a moment ago: of everything, or of this record
            locked, said = record["refresh"], words(self.server, record)
        try:
            token = self.key.unlock(locked, said).decode("ascii")
            self.refusals.opened()
        except kms.Refused:                              # the locked token itself will not do
            token = None
        except Exception as e:  # noqa: BLE001  KMS could not be asked, or the key cannot be used just now: that says nothing about the record
            # "The key may not be used" is everybody's wait only when the server's own test value is refused too.
            if getattr(e, "about_the_key", False) and self.refusals.refused(name):
                self._tell("key", f"Kept sign-ins cannot be opened just now: {e} Nobody's is dropped for it; people see the sign-in card until the key can be used again.")
            raise NotNow from None
        self.told.discard("key")
        if token is None or not TOKEN.fullmatch(token):
            with self.lock:
                if (self.records.get(name) or {}).get("refresh") == locked:
                    del self.records[name]
            self.kick()
            raise Gone
        return token

    def nudge(self) -> None:
        """Something could not be kept a while ago: try again. Cheap enough to ask on every request."""
        if self.failed is not None and not self.working and not 0 <= self.clock() - self.failed < AGAIN_SECONDS:
            self.kick()

    def kick(self) -> None:
        with self.lock:
            if self.working:
                self.again = True
                return
            self.working = True
        try:
            self.start(self._work)
        except Exception:  # noqa: BLE001  no thread could be started: tried again at the next change
            with self.lock:
                self.working, self.failed = False, self.clock()

    def _work(self) -> None:
        """The one writer: lock what is waiting to be locked, then write the object if it has changed. Round again
        for as long as something changed meanwhile."""
        while True:
            failed = False
            try:
                with self.lock:
                    self.again = False
                    self.todo = {name: one for name, one in self.todo.items() if name in self.records}
                    waiting = [(name, one, words(self.server, self.records[name])) for name, one in self.todo.items()]
                for name, one, said in waiting:
                    try:
                        locked = self.key.lock(one[0].encode("ascii"), said)
                    except kms.Refused as e:             # not something that can be locked at all: not kept
                        with self.lock:
                            if self.todo.get(name) is one:
                                del self.todo[name]
                                self.records.pop(name, None)
                        self._tell("lock", f"A sign-in could not be kept: {e} That person signs in again after a restart.")
                        continue
                    except Exception as e:  # noqa: BLE001
                        failed = True
                        self._tell("lock", "A sign-in could not be kept yet: " + (str(e) if isinstance(e, kms.Unreachable) else f"({type(e).__name__}).") + " It will be tried again.")
                        if getattr(e, "about_the_key", False) and self.refusals.refused(name):
                            break                        # the key cannot be used (its own test value is refused too): the rest would be told the same. All are tried again later
                        continue
                    with self.lock:
                        if self.todo.get(name) is one and name in self.records:      # not replaced, and not dropped, while KMS was asked
                            self.records[name]["refresh"] = locked
                            del self.todo[name]
                    self.told.discard("lock")
                text = self._written()
                if text != self.last:
                    try:
                        self.keeper.save(NAME, text)
                        self.last = text
                        self.told.discard("save")
                    except Exception as e:  # noqa: BLE001  a failure to keep it is not a failure of anybody's request
                        failed = True
                        self._tell("save", str(e) if type(e).__name__ == "KeepError" else f"The sign-ins could not be kept ({type(e).__name__}).")
            except Exception as e:  # noqa: BLE001  whatever went wrong, the writer does not die holding its turn
                failed = True
                self._tell("work", f"The sign-ins could not be kept ({type(e).__name__}).")
            with self.lock:
                self.failed = self.clock() if failed else None
                if not self.again:
                    self.working = False
                    return


def forget(keeper, say=None) -> None:
    """The server runs WITHOUT keeping sign-ins: whatever an earlier run kept is removed, so that turning the
    setting off leaves no locked token behind. A kept place that can delete does (a directory); one that cannot
    (S3, with the leave this app is given) has the object written empty. When it cannot be told whether anything
    is there (S3 answers "refused" for "not there" to a container that may not list), it is written empty anyway."""
    say = say or (lambda text: None)
    try:
        text = keeper.load(NAME)
    except Exception:  # noqa: BLE001
        text = False                                     # could not be looked for
    if text is None or text == NOTHING:
        return
    try:
        if hasattr(keeper, "remove"):
            keeper.remove(NAME)
        else:
            keeper.save(NAME, NOTHING)
        if text is not False:
            say("Sign-ins are not kept by this server, so what an earlier run kept of them has been removed.")
    except Exception as e:  # noqa: BLE001
        say("Sign-ins are not kept by this server, but what an earlier run kept of them could not be removed: "
            + (str(e) if type(e).__name__ == "KeepError" else type(e).__name__) + " Remove sign-ins.json from the kept place by hand.")
