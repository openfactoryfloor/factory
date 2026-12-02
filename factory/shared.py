"""A hosted server whose copies share one store, so that any number of them behave as one (docs/SERVERLESS.md).
Only on a server given a table (`--store`); without one nothing here is loaded, and app.py is as it always was.

app.py keeps what it must remember in its own memory: who is signed in, sign-ins part-way through, how often a
caller has begun one, what was asked of GitHub already and whose turn it is to decide, the newest reading, the
cost report. Here each of those is kept in the store (store.py) instead, and the classes below take the place of
app.py's: `SignIns`, `Callers`, and (further down) what the people let in to a project share.

THE RULE: two copies sharing one store cannot be told from one. A person signs in through one copy and is signed
in on every copy; signs out on one and is refused by the next request to any; a sign-in begun on one is finished
on another, once; a refresh token is spent by one copy and never by two.

WHAT IS IN THE STORE FOR A SIGN-IN, and in what form:

    house               who has a place: for each sign-in part-way through and each session, a hash and a few times.
                        One small thing, changed by compare-and-set, so the 200 places are counted once for all copies
    attempt/HASH        a sign-in part-way through, under a SHA-256 of what the browser holds. A one-click attempt
                        keeps a SHA-256 of its `state` (to compare with what comes back) and its PKCE verifier LOCKED
                        by AWS KMS; a code sign-in keeps GitHub's device code LOCKED by KMS
    wrong/HASH          how many times a browser came back with the wrong state: a counter
    session/HASH        a session, under a SHA-256 of its id (the cookie's value, which is never kept): the person's
                        GitHub name, how they signed in, when it began and must end, when the token lapses, and the
                        access token and refresh token together, LOCKED by AWS KMS
    caller/HASH         when a caller last began sign-ins, under a SHA-256 of their address
    asking/HASH, renewing/HASH     leases: one copy at a time asks GitHub about a code, or renews a session's token

NOTHING THAT IS OR COULD BECOME ACCESS IS IN THE STORE IN THE CLEAR. Every token, the device code and the PKCE
verifier are locked by KMS (kms.py) before they are written, for words that tie them to this server, this session
or attempt, and when it began and must end, exactly as stay.py does: locked bytes moved to another record, another
server or a later ending do not open. A server with a store therefore needs a KMS key, and has no weaker way.

EVERY REQUEST ASKS THE STORE whether its session is there (one read). A copy remembers the unlocked token of a
session it has seen, so that KMS is not asked on every request; but it uses what it remembers only after the
store has said, for this request, that the session is still there and still the same version. So a sign-out, an
ending or a renewal made by another copy is honoured by the very next request here.

A COPY THAT HAS NOT SEEN A SESSION asks the door afresh, with the person's own access, before it shows them
anything, as a server does after a restart (app.SignIns._wake). What one copy learned of a person's standing is
not handed to another: each asks GitHub itself.

RENEWAL. GitHub's refresh token works once. The copy that renews holds a lease on the session (`renewing/HASH`);
any other copy waits a little and reads what the first one saved. A copy that dies while renewing leaves a lease
that lapses in RENEW_LEASE seconds. If it died after GitHub answered and before the new pair was saved, the
refresh token kept is spent: the next renewal is refused and the person signs in again, and nothing worse.

WHEN THE STORE CANNOT BE ASKED, nobody is taken to be signed in, no sign-in is begun or finished, and nothing is
decided: the answer is the sign-in card, or a refusal in words. Nothing is ever done on a guess.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import random
import secrets
import threading
import time

from . import app, kms, signin, stay
from . import store as stores

RENEW_LEASE = 45                 # how long one copy has to renew a token: longer than GitHub (30), KMS (5) and the store are waited for together
RENEW_WAIT = 4                   # how long another copy waits for that renewal before it carries on with the token it holds
ASK_LEASE = 45                   # how long one copy has to ask GitHub whether a code was approved
TRIES = 12                       # how many times a change that lost to another copy's is made again
REMEMBERED = 400                 # sessions a copy remembers the unlocked token of, at most


def name_of(text: str) -> str:
    """What something is kept under: a SHA-256 of it. It cannot be had back from that."""
    return hashlib.sha256(str(text).encode("utf-8", "replace")).hexdigest()


def change(store, key: str, how, until=None, tries: int = TRIES):
    """Read what is under `key`, change it, and write it back only if nobody else wrote meanwhile; again if somebody
    did. `how(value or None)` gives the new value, or None to leave things as they are. -> what is there after."""
    for attempt in range(tries):
        item = store.get(key)
        new = how(json.loads(json.dumps(item.value)) if item is not None else None)
        if new is None:
            return item.value if item is not None else None
        if (store.put_new(key, new, until) if item is None else store.put_if(key, new, item.version, until)):
            return new
        time.sleep(random.uniform(0, 0.01 * (attempt + 1)))      # two copies that clashed do not clash again in step
    raise stores.Unreachable("The store was too busy to take a change. Try again in a moment.")


def quietly(work) -> None:
    """Something that tidies up, and may fail without anybody being told: what it leaves lapses by itself."""
    try:
        work()
    except Exception:  # noqa: BLE001
        pass


class Callers:
    """How often each caller may begin something: `most` times in `seconds`, counted once for all copies. What
    app.Callers keeps in memory, kept in the store under a hash of the caller's address."""

    def __init__(self, store, most: int = 5, seconds: float = 600, clock=time.time):
        self.store, self.most, self.seconds, self.clock = store, most, seconds, clock

    def allow(self, caller: str) -> bool:
        now, allowed = self.clock(), [False]

        def one_more(held):
            times = [t for t in (held or {}).get("times", []) if isinstance(t, (int, float)) and 0 <= now - t < self.seconds]
            allowed[0] = len(times) < self.most
            return {"times": times + [now]} if allowed[0] else None
        change(self.store, "caller/" + name_of(caller), one_more, until=now + self.seconds)
        return allowed[0]


class _Spoiled(Exception):
    """What was locked will never open: it is not this key's, or not for this record's words."""


class _Mine:
    """What one copy remembers of a session it has seen. The store's record is the truth; this saves asking KMS."""

    def __init__(self, **held):
        self.lock, self.tried, self.over, self.unsaved, self.projects, self.used = threading.Lock(), None, False, False, None, 0.0
        self.__dict__.update(held)


class SignIns(app.SignIns):
    """app.SignIns, with everything it kept in memory kept in the store. The same two ways in, the same door, the
    same places and limits; the handler asks it the same things."""

    shared = True                    # said in /me: a restart leaves people signed in

    def __init__(self, client_id: str, project, store, key, address: str, deciding: bool = False, opener=signin.straight, clock=time.time, make=None, let_in: str = "",
                 standing=None, secret: str = "", say=None):
        super().__init__(client_id, project, deciding, opener, clock, make, let_in, standing, secret=secret, address=address)
        self.store, self.key, self.server, self.say = store, key, address, say or (lambda text: None)
        self.local, self.marks = {}, {}          # {a session's hash: what this copy remembers of it}; {hash: whose turn it is to bring it here}
        self.shut, self.told = None, set()       # when KMS last said the key itself cannot be used; what has been said in the log already
        self.usual_at = None

    # The words everything locked is locked for (KMS's "encryption context"). None of them is secret.
    def _words(self, kind: str, name: str, began, until, how: str = "") -> dict:
        return {"factory": kind, "server": self.server, "session": name, "began": str(int(began)), "until": str(int(until)), **({"how": how} if how else {})}

    def _lock(self, what: dict, words: dict) -> str:
        return self.key.lock(json.dumps(what).encode("utf-8"), words)

    def _unlock(self, locked, words: dict) -> dict:
        """What was locked. _Spoiled when it will never open; anything else that goes wrong says nothing about it."""
        now = self.clock()
        if self.shut is not None and 0 <= now - self.shut < stay.AGAIN_SECONDS:
            raise kms.Unreachable("The key said no a moment ago.")      # and that was not about any one record: it is not asked again at once
        try:
            found = json.loads(self.key.unlock(locked, words))
        except kms.Refused:
            raise _Spoiled from None
        except Exception as e:  # noqa: BLE001
            if getattr(e, "about_the_key", False):
                self.shut = self.clock()
                if "key" not in self.told:
                    self.told.add("key")
                    self.say(f"Sign-ins cannot be opened just now: {e} Nobody's is dropped for it; people see the sign-in card until the key can be used again.")
            raise
        self.shut = None
        self.told.discard("key")
        if not isinstance(found, dict):
            raise _Spoiled
        return found

    @staticmethod
    def _fair(sid) -> bool:
        return isinstance(sid, str) and 16 <= len(sid) <= 256

    # THE PLACES. `house` says who has one: {"p": {hash: [began, until]}, "s": {hash: [when its token lapses, until]}}
    # for sign-ins part-way through and for sessions. It is the count, for all copies; a session's own record
    # (`session/HASH`) is what says whether somebody is signed in.

    @staticmethod
    def _swept(house, now: float) -> dict:
        house = house if isinstance(house, dict) else {}
        return {part: {name: one for name, one in (house.get(part) or {}).items() if isinstance(one, list) and len(one) == 2 and one[1] > now} for part in ("p", "s")}

    def _sweep(self) -> None:        # (nothing is swept here: what has lapsed is not in the store)
        pass

    def _room_for_one(self) -> None:
        """Is there a place, or one that may be taken? Looked at before GitHub is asked for anything."""
        now, found = self.clock(), self.store.get("house")
        house = self._swept(found.value if found is not None else None, now)
        stale = any(now - began >= app.SAFE_SECONDS for began, _ in house["p"].values())
        lapsed = any(lapses is not None and now >= lapses for lapses, _ in house["s"].values())
        if len(house["s"]) >= app.MAX_SESSIONS and not lapsed:
            raise signin.SignInError("Too many people are signed in to this server at once. Try again later.")
        if len(house["p"]) + len(house["s"]) >= app.MAX_SESSIONS and not stale and not lapsed:
            raise signin.SignInError("Too many people are signing in to this server at once. Try again in a couple of minutes.")

    def _take(self, name: str, began: float, until: float) -> None:
        """Take a place for a sign-in that has begun, or raise: the house is full. As app.SignIns._take and
        _make_room: the oldest stale sign-in gives up its place first, then a session nobody has used since its
        token lapsed; nobody signed in with a good token is ever put out, and nobody in their first two minutes."""
        now, gone = self.clock(), []

        def take(house):
            house = self._swept(house, now)
            part, signed = house["p"], house["s"]
            del gone[:]
            while len(part) + len(signed) >= app.MAX_SESSIONS and (old := [k for k, one in part.items() if now - one[0] >= app.SAFE_SECONDS]):
                gone.append(("attempt/", min(old, key=lambda k: part[k][0])))
                del part[gone[-1][1]]
            while len(part) + len(signed) >= app.MAX_SESSIONS and (old := [k for k, one in signed.items() if one[0] is not None and now >= one[0]]):
                oldest = min(old, key=lambda k: signed[k][0])
                # The house only hears of a renewal when it can be told. The session's own record is the truth:
                # one whose token is good after all keeps its place, and one that is no longer there held none.
                truth = self.store.get("session/" + oldest)
                lapses = truth.value.get("token_until") if truth is not None else 0
                if truth is not None and (lapses is None or lapses > now):
                    signed[oldest][0] = lapses
                    continue
                gone.append(("session/", oldest))
                del signed[oldest]
            if len(signed) >= app.MAX_SESSIONS:
                raise signin.SignInError("Too many people are signed in to this server at once. Try again later.")
            if len(part) + len(signed) >= app.MAX_SESSIONS:
                raise signin.SignInError("Too many people are signing in to this server at once. Try again in a couple of minutes.")
            part[name] = [began, until]
            return house
        change(self.store, "house", take)
        for kind, old in gone:                           # whoever was part-way through it is told it has lapsed, and begins again
            quietly(lambda: self.store.delete(kind + old))

    def _finish(self, attempt: str, name: str, lapses, until: float) -> bool:
        """A sign-in part-way through becomes a session, in its place: only if it still has one."""
        now, had = self.clock(), [False]

        def finish(house):
            house = self._swept(house, now)
            had[0] = attempt in house["p"]
            if not had[0]:
                return None
            del house["p"][attempt]
            house["s"][name] = [lapses, until]
            return house
        change(self.store, "house", finish)
        return had[0]

    def _leave(self, *names) -> None:
        """Give up whatever places these have."""
        def leave(house):
            if not isinstance(house, dict) or not any(name in (house.get(part) or {}) for part in ("p", "s") for name in names):
                return None
            house = self._swept(house, self.clock())
            for part in ("p", "s"):
                for name in names:
                    house[part].pop(name, None)
            return house
        change(self.store, "house", leave)

    def _told(self, name: str, lapses) -> None:
        """Tell the house when a session's token now lapses. If it cannot be told, nothing is lost (`_take`)."""
        def tell(house):
            if not isinstance(house, dict) or name not in (house.get("s") or {}) or house["s"][name][0] == lapses:
                return None
            house["s"][name][0] = lapses
            return house
        quietly(lambda: change(self.store, "house", tell, tries=3))

    # THE TWO WAYS IN.

    def begin(self) -> tuple[str, dict]:
        """With a code: as app.SignIns.begin. GitHub's device code is kept locked."""
        if self.one_click:
            raise signin.SignInError(app.NO_CODE)
        self._room_for_one()
        found = signin.begin(self.client_id, self.opener)
        sid, now = secrets.token_urlsafe(32), self.clock()
        name, began, until = name_of(sid), int(now), int(now + found["expires_in"])
        locked = self._lock({"device_code": found["device_code"]}, self._words("sign-in", name, began, until))
        self._take(name, began, until)
        try:
            self.store.put("attempt/" + name, {"web": False, "locked": locked, "interval": found["interval"], "asked": now, "began": began, "until": until}, until=until)
        except Exception:
            quietly(lambda: self._leave(name))
            raise
        return sid, {k: found[k] for k in ("user_code", "verification_uri", "interval", "expires_in")}

    def start(self) -> tuple[str, str]:
        """With one click: as app.SignIns.start. A hash of the `state` is kept, and the PKCE verifier locked."""
        if not self.one_click:
            raise signin.SignInError("This server signs people in with a code.")
        self._room_for_one()
        state, (verifier, puzzle), held, now = secrets.token_urlsafe(32), signin.challenge(), secrets.token_urlsafe(32), self.clock()
        name, began, until = name_of(held), int(now), int(now + app.ATTEMPT_SECONDS)
        locked = self._lock({"verifier": verifier}, self._words("sign-in", name, began, until))
        self._take(name, began, until)
        try:
            self.store.put("attempt/" + name, {"web": True, "state": name_of(state), "locked": locked, "began": began, "until": until, "used": False}, until=until)
        except Exception:
            quietly(lambda: self._leave(name))
            raise
        return held, signin.authorize_url(self.client_id, self.redirect, state, puzzle)

    def _end_attempt(self, name: str) -> None:
        quietly(lambda: self.store.delete("attempt/" + name))
        quietly(lambda: self.store.delete("wrong/" + name))
        quietly(lambda: self._leave(name))

    def check(self, sid: str | None) -> str:
        """Has this session's person approved yet? As app.SignIns.check, on whichever copy is asked. One copy at a
        time asks GitHub about a code (a lease), and no more often than GitHub said (`asked`, in the store)."""
        if not self._fair(sid):
            return "expired"
        name, now = name_of(sid), self.clock()
        if self.store.get("session/" + name) is not None:
            return "signed_in"
        found = self.store.get("attempt/" + name)
        if found is None or found.value.get("web"):      # (a one-click sign-in is not finished from here)
            return "expired"
        wait = found.value
        if now - wait["asked"] < wait["interval"]:
            return "waiting"
        owner = secrets.token_hex(8)
        if not self.store.lease("asking/" + name, owner, ASK_LEASE):
            return "waiting"
        try:
            version = self.store.put_if("attempt/" + name, {**wait, "asked": now}, found.version, until=wait["until"])
            if not version:                              # another copy asked a moment ago, or the sign-in is gone
                return "waiting"
            code = self._unlock(wait["locked"], self._words("sign-in", name, wait["began"], wait["until"]))["device_code"]
            how, token, _, pair = signin.finish(self.client_id, code, self.opener)
            if how == signin.OK:
                mine, verdict = self._door(token) if self.let_in else (None, "")
                if verdict:                              # the token goes with `mine`: nothing of theirs is kept
                    self._end_attempt(name)
                    return verdict
                return "signed_in" if self._begin_session(sid, name, mine if mine is not None else self.make(token), pair, web=False) else "expired"
            if how == signin.SLOW:
                quietly(lambda: self.store.put_if("attempt/" + name, {**wait, "asked": now, "interval": min(60, wait["interval"] + 5)}, version, until=wait["until"]))
            elif how in (signin.EXPIRED, signin.REFUSED):
                self._end_attempt(name)
                return how
            return "waiting"
        finally:
            quietly(lambda: self.store.release("asking/" + name, owner))

    def came_back(self, held: str | None, state, code, refused: bool = False) -> tuple[str, str | None, str | None]:
        """The browser has come back from GitHub, to whichever copy. As app.SignIns.came_back: an attempt is good
        once, on all copies together (it is marked used by compare-and-set: of two copies that try, one does)."""
        if not self._fair(held):
            return "expired", None, None
        name = name_of(held)
        found = self.store.get("attempt/" + name)
        if found is None or not found.value.get("web") or found.value.get("used"):
            return "expired", None, None
        wait = found.value
        if not isinstance(state, str) or not hmac.compare_digest(name_of(state), str(wait.get("state"))):
            # Counted once for all copies, in one step: five wrong ones spend the attempt wherever they arrive.
            if self.store.count("wrong/" + name, 1, until=wait["until"]) >= app.WRONG_STATES:
                self._end_attempt(name)
            return "mismatch", None, None
        # The other half of the puzzle is unlocked before the attempt is spent: a KMS that cannot be asked costs
        # nobody their sign-in.
        verifier = self._unlock(wait["locked"], self._words("sign-in", name, wait["began"], wait["until"]))["verifier"]
        if not self.store.put_if("attempt/" + name, {**wait, "used": True}, found.version, until=wait["until"]):
            return "expired", None, None                 # once only, whatever comes of it: another copy has it, or it is gone
        how, mine, pair, who = "refused", None, None, None
        try:
            if refused:
                how = "refused_there"
            elif isinstance(code, str) and signin.CODE.fullmatch(code):
                pair = signin.exchange(self.client_id, self._secret(), code, self.redirect, verifier, self.opener)
                if pair is not None:
                    mine, how = self._door(pair["token"])
                    if how == "not_allowed" and hasattr(mine, "login"):
                        who = (mine.login() or {}).get("login")
        except Exception:  # noqa: BLE001  whatever went wrong, nobody is signed in, and nothing of it is repeated
            how, mine = "unreachable", None
        if how:
            self._end_attempt(name)
            return how, None, who
        sid = secrets.token_urlsafe(32)                  # a new name for the session: never the one the attempt went by
        if not self._begin_session(sid, name, mine, pair, web=True):
            return "expired", None, None                 # it lost its place while GitHub was being asked
        return "", sid, None

    def _begin_session(self, sid: str, attempt: str, mine, pair: dict, web: bool) -> bool:
        """Somebody is signed in: their session is kept in the store, its tokens locked, in the place their
        sign-in held. False when that place was lost meanwhile (signed out, or put out for a newcomer)."""
        now, lasts = self.clock(), pair.get("lasts")
        refresh = pair.get("refresh") if lasts else None     # a token that does not lapse needs none
        name, began = name_of(sid), int(now)
        until = int(now + (min(app.RENEWED_SECONDS, pair.get("refresh_lasts") or app.RENEWED_SECONDS) if refresh else min(app.SESSION_SECONDS, lasts or app.SESSION_SECONDS)))
        held = _Mine(token=pair["token"], refresh=refresh, token_until=now + lasts if lasts else None, early=min(app.RENEW_BEFORE, lasts / 2) if lasts else 0,
                     began=began, until=until, web=web, login=None, version=None)
        try:
            who = (mine.login() or {}).get("login") if hasattr(mine, "login") else None
            held.login = who if isinstance(who, str) and stay.LOGIN.fullmatch(who) else None
        except Exception:  # noqa: BLE001  not knowing their name stops nothing
            pass
        locked = self._lock({"token": held.token, "refresh": held.refresh}, self._session_words(name, held))
        if not self._finish(attempt, name, held.token_until, until):
            quietly(lambda: self.store.delete("attempt/" + attempt))
            return False
        try:
            held.version = self.store.put("session/" + name, self._record(held, locked), until=until)
        except Exception:
            quietly(lambda: self._leave(name))
            raise
        if attempt != name:
            quietly(lambda: self.store.delete("attempt/" + attempt))
            quietly(lambda: self.store.delete("wrong/" + attempt))
        else:
            quietly(lambda: self.store.delete("attempt/" + attempt))
        self._attach(name, held, mine)
        self._remember(name, held)
        self.usual = (until - began, bool(refresh))
        quietly(lambda: self.store.put("usual", {"seconds": until - began, "renewed": bool(refresh)}))
        return True

    def _session_words(self, name: str, held) -> dict:
        return self._words("session", name, held.began, held.until, "click" if held.web else "code")

    @staticmethod
    def _record(held, locked: str) -> dict:
        return {"login": held.login, "how": "click" if held.web else "code", "began": held.began, "until": held.until, "token_until": held.token_until,
                "early": held.early, "renewable": bool(held.refresh), "locked": locked}

    def _attach(self, name: str, held, mine) -> None:
        """The person's floors are told how to reach a renewed token, and how to end the session (as app.SignIns._session)."""
        held.projects = mine
        if hasattr(mine, "renewer"):
            mine.renewer = lambda sent: self._renew(name, held, sent)
        if hasattr(mine, "unrenewed"):
            mine.unrenewed = lambda: held.tried is not None and not held.over
        if hasattr(mine, "closer"):
            mine.closer = lambda: self._close(name, held)
        for floor in (getattr(mine, "floors", None) or {}).values():
            try:
                floor.session = name                     # who asks, when something is left to be done later (jobs)
            except Exception:  # noqa: BLE001
                pass

    def _remember(self, name: str, held) -> None:
        with self.lock:
            now = self.clock()
            held.used = now
            self.local[name] = held
            if len(self.local) > REMEMBERED:             # the ones that have ended go, then the least lately used
                for old in [k for k, one in self.local.items() if one.until <= now or one.over]:
                    del self.local[old]
                for old in sorted(self.local, key=lambda k: self.local[k].used)[:max(0, len(self.local) - REMEMBERED)]:
                    del self.local[old]
            self.marks = {k: v for k, v in self.marks.items() if k in self.local or v["lock"].locked()} if len(self.marks) > 4 * REMEMBERED else self.marks

    def _forget(self, name: str) -> None:
        with self.lock:
            held = self.local.pop(name, None)
            self.marks.pop(name, None)
        if held is not None:
            held.over = True

    def _over(self, name: str, held, gone: bool = False) -> None:
        """The session is over. `gone`: and this copy is the one that ends it, for every copy."""
        held.over = True
        self._forget(name)
        if gone:
            quietly(lambda: self.store.delete("session/" + name))
            quietly(lambda: self._leave(name))

    def _close(self, name: str, held) -> None:
        """End a session from the inside: GitHub says no to this person on every project (app.Floors). The session
        and both tokens are let go, here and for every copy."""
        self._over(name, held, gone=True)
        held.token = held.refresh = held.token_until = None
        if hasattr(held.projects, "renew"):
            held.projects.renew("")

    # A SESSION, ON WHICHEVER COPY IS ASKED.

    def projects_for(self, sid: str | None):
        """Whose floors this cookie opens, or None. The store is asked on every request: a session that is not
        there (signed out, ended, never was) opens nothing, whatever this copy remembers."""
        if not self._fair(sid):
            return None
        name = name_of(sid)
        try:
            found = self.store.get("session/" + name)
        except stores.StoreError:
            return None                                  # it cannot be known that they are signed in: they are not taken to be
        if found is None:
            self._forget(name)
            return None
        held = self._here(name, found)
        if held is None:
            return None
        if held.token_until is not None and self._renew(name, held) is None:
            return None                                  # the token lapsed and could not be renewed: signed out
        return held.projects

    def _here(self, name: str, found):
        """What this copy remembers of the session the store has just handed it, brought up to date. A copy that
        has not seen the session unlocks its tokens and asks the door afresh. One at a time for a session."""
        with self.lock:
            held = self.local.get(name)
            mark = self.marks.setdefault(name, {"lock": threading.Lock(), "tried": None})
        if held is not None and held.version == found.version and not held.over:
            held.used = self.clock()
            return held
        with mark["lock"]:
            with self.lock:
                held = self.local.get(name)
            if held is not None and held.version == found.version and not held.over:
                return held
            if mark["tried"] is not None and 0 <= self.clock() - mark["tried"] < app.RENEW_AGAIN:
                return None                              # KMS or GitHub could not be asked a moment ago: not asked again at once
            try:
                if held is not None and not held.over:
                    return held if self._adopt(name, held, found) else None      # renewed by another copy: its tokens are taken up
                return self._arrive(name, found, mark)
            except _Spoiled:                             # what is kept will never open, and may be a forgery: it goes
                quietly(lambda: self.store.delete("session/" + name, found.version))
                quietly(lambda: self._leave(name))
                self._forget(name)
                return None
            except Exception:  # noqa: BLE001  whatever went wrong, nobody comes in by it
                mark["tried"] = self.clock()
                return None

    def _adopt(self, name: str, held, found) -> bool:
        """Another copy renewed this session: what it saved is unlocked and used from now on."""
        said = found.value
        opened = self._unlock(said["locked"], self._words("session", name, said["began"], said["until"], said["how"]))
        if not isinstance(opened.get("token"), str) or not opened["token"]:
            raise _Spoiled
        held.token, held.refresh = opened["token"], opened.get("refresh") if isinstance(opened.get("refresh"), str) else None
        held.token_until, held.early, held.version, held.tried, held.unsaved = said.get("token_until"), said.get("early") or 0, found.version, None, False
        if hasattr(held.projects, "renew"):
            held.projects.renew(held.token)
        return True

    def _arrive(self, name: str, found, mark: dict):
        """A session this copy has not seen. Nothing is shown on the strength of what the store holds: the door is
        asked afresh, exactly as at sign-in, with the person's own access."""
        said = found.value
        web = said.get("how") == "click"
        if web != self.one_click:                        # this server signs people in the other way now: they sign in again, that way
            quietly(lambda: self.store.delete("session/" + name))
            quietly(lambda: self._leave(name))
            return None
        opened = self._unlock(said["locked"], self._words("session", name, said["began"], said["until"], said["how"]))
        if not isinstance(opened.get("token"), str) or not opened["token"]:
            raise _Spoiled
        held = _Mine(token=opened["token"], refresh=opened.get("refresh") if isinstance(opened.get("refresh"), str) else None, token_until=said.get("token_until"),
                     early=said.get("early") or 0, began=said["began"], until=said["until"], web=web, login=said.get("login"), version=found.version)
        mine = self.make(held.token)
        self._attach(name, held, mine)
        if held.token_until is not None and self._renew(name, held) is None:
            if not held.over:
                mark["tried"] = self.clock()
            return None
        verdict = ""
        if self.let_in:
            try:
                verdict = mine.door() if self.own_door and hasattr(mine, "door") else "" if self.standing(mine) in app.LET_IN[self.let_in] else "not_allowed"
            except Exception:  # noqa: BLE001  GitHub would not say: nobody comes in on a guess
                verdict = "unchecked"
        who = (mine.login() or {}).get("login") if not verdict and held.login and hasattr(mine, "login") else None
        if verdict == "not_allowed" or (isinstance(who, str) and who.lower() != held.login.lower()):
            self._over(name, held, gone=True)            # GitHub's no on every project, or a token that is somebody else's: the session ends
            return None
        if verdict or held.over:                         # GitHub would not say. Tried again shortly
            mark["tried"] = self.clock()
            return None
        self._remember(name, held)
        return held

    def _renew(self, name: str, held, sent: str | None = None) -> str | None:
        """The session's token, renewed first when it is time: as app.SignIns._renew, with the one renewal at a
        time held across every copy by a lease. `sent` is a token GitHub has just refused."""
        with held.lock:
            if held.over:
                return None
            if held.unsaved and not self._save(name, held):
                return None
            now = self.clock()
            if sent is not None:
                if held.token != sent:
                    return held.token                    # renewed while this one waited
            elif held.token_until is None or now < held.token_until - held.early:
                return held.token
            fall_back = held.token if sent is None and held.token_until is not None and now < held.token_until else None
            if not held.refresh:                         # nothing to renew it with: it lasts as long as it lasts
                return fall_back
            if held.tried is not None and 0 <= now - held.tried < app.RENEW_AGAIN:
                return held.token if sent is None else None
            owner = secrets.token_hex(8)
            try:
                if not self.store.lease("renewing/" + name, owner, RENEW_LEASE):
                    # Another copy is renewing it. Wait a little for what it saves; failing that, the token held
                    # goes on being used for as long as it is good.
                    return self._wait_for(name, held, sent, fall_back)
            except stores.StoreError:
                held.tried = self.clock()
                return held.token if sent is None else None
            try:
                found = self.store.get("session/" + name)      # looked at once the turn is ours: whoever had it before may have renewed
                if found is None:
                    self._over(name, held)
                    return None
                if found.version != held.version:
                    self._adopt(name, held, found)
                    return held.token
                try:
                    pair = signin.renew(self.client_id, held.refresh, self._secret() if held.web else None, self.opener)
                except Exception:  # noqa: BLE001  GitHub could not be asked, which says nothing either way: the token held may still be good
                    held.tried = self.clock()
                    return None if held.over else held.token if sent is None else None
                if held.over:                            # signed out while GitHub was being asked: nothing is kept
                    return None
                if pair is None:                         # GitHub says no: the sign-in is over, for every copy
                    self._over(name, held, gone=True)
                    return None
                lasts = pair.get("lasts")
                held.token, held.refresh, held.tried = pair["token"], pair.get("refresh") if lasts else None, None
                held.token_until, held.early = (now + lasts if lasts else None), (min(app.RENEW_BEFORE, lasts / 2) if lasts else 0)
                held.unsaved = True                      # GitHub has spent the old refresh token: the new pair must reach the store
                if hasattr(held.projects, "renew"):
                    held.projects.renew(pair["token"])
                return held.token if self._save(name, held) else None
            except (stores.StoreError, _Spoiled, kms.Unreachable, kms.Refused):
                held.tried = self.clock()
                return held.token if sent is None and not held.over else None
            finally:
                if not held.unsaved:                     # (a pair not yet saved keeps its lease until it lapses: nobody else spends the old token meanwhile)
                    quietly(lambda: self.store.release("renewing/" + name, owner))

    def _wait_for(self, name: str, held, sent, fall_back):
        ends = time.monotonic() + RENEW_WAIT
        while time.monotonic() < ends:
            time.sleep(0.05)
            try:
                found = self.store.get("session/" + name)
                if found is None:
                    self._over(name, held)
                    return None
                if found.version != held.version:
                    self._adopt(name, held, found)
                    return held.token
            except Exception:  # noqa: BLE001
                break
        return fall_back

    def _save(self, name: str, held) -> bool:
        """The renewed pair, locked and put in the old one's place, only if the session is still the one this copy
        read. False when it is not (signed out meanwhile: a renewal brings nothing back). When the store or KMS
        cannot be asked the pair is held here and tried again at this person's next request; if this copy dies
        first, what is kept is the spent token, and they sign in again."""
        for pause in (0, 0.1, 0.3):
            time.sleep(pause)
            try:
                locked = self._lock({"token": held.token, "refresh": held.refresh}, self._session_words(name, held))
                version = self.store.put_if("session/" + name, self._record(held, locked), held.version, until=held.until)
            except Exception:  # noqa: BLE001
                continue
            if not version:
                self._over(name, held)
                return False
            held.version, held.unsaved = version, False
            self._told(name, held.token_until)
            return True
        return True

    def lasting(self, sid: str | None = None) -> tuple[int, bool]:
        """As app.SignIns.lasting. With a store a restart never signs anybody out: (seconds, True)."""
        with self.lock:
            held = self.local.get(name_of(sid)) if self._fair(sid) else None
        if held is not None and not held.over:
            return max(1, int(held.until - held.began)), True
        now = time.monotonic()
        if self.usual_at is None or now - self.usual_at >= 60:      # what the last session made on any copy was to last: asked for once a minute at most
            self.usual_at = now
            try:
                said = self.store.get("usual")
                if said is not None and type(said.value.get("seconds")) is int:
                    self.usual = (said.value["seconds"], bool(said.value.get("renewed")))
            except stores.StoreError:
                pass
        return max(1, int((self.usual or (app.RENEWED_SECONDS, True))[0])), True

    def left(self, sid: str | None) -> int | None:
        """As app.SignIns.left: the whole seconds this session has before it must end, by the store's record."""
        if not self._fair(sid):
            return None
        try:
            found = self.store.get("session/" + name_of(sid))
        except stores.StoreError:
            return None
        left = int(found.value["until"] - self.clock()) if found is not None else 0
        return left if left > 0 else None

    def out(self, sid: str | None) -> None:
        """Signed out, on every copy at once: the session's record is removed, and every copy asks for it on every
        request. If the store cannot be asked this raises, and the person is told the sign-out could not be done."""
        if not self._fair(sid):
            return
        name = name_of(sid)
        self._forget(name)
        self.store.delete("session/" + name)
        quietly(lambda: self.store.delete("attempt/" + name))
        self._leave(name)

    def drop(self, held: str | None) -> None:
        """Let go of a one-click sign-in that was begun and not finished. It never signs anybody out."""
        if not self._fair(held):
            return
        name = name_of(held)
        found = self.store.get("attempt/" + name)
        if found is not None and found.value.get("web"):
            self._end_attempt(name)
