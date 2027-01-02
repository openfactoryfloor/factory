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
    auto-caller/HASH    the same, for the sign-ins the floor began by itself (only on a floor told to: app.AUTO_MOST)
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
refresh token kept is spent: the next renewal is refused and the person signs in again, and nothing worse. The
lease only saves asking twice. What keeps a renewal that worked from being thrown away is that the new pair is
saved over the very version that was read, and that a copy GitHub refuses reads the record again before it ends
anything (`_said_no`): it never removes a record another copy has renewed.

A SESSION ENDS WHEN ITS TOKENS WERE LOCKED TO END. `began` and `until` are among the words KMS unlocks for, every
renewal locks for the same two, and each request compares that `until` with the clock (`_floors_of`). What the
record says beside the lock (its own time-to-live, `token_until`, `login`) can be changed by anybody who can
write the table, and nothing rests on it that would give anybody anything (docs/SERVERLESS.md says which).

WHEN THE STORE CANNOT BE ASKED, nobody is taken to be signed in, no sign-in is begun or finished, and nothing is
decided: the answer is the sign-in card, or a refusal in words. Nothing is ever done on a guess.
"""
from __future__ import annotations

import calendar
import contextlib
import hashlib
import hmac
import json
import os
import random
import secrets
import threading
import time
import traceback
import urllib.error

from . import app, config, decide, keep, kept, kms, signin, stay
from . import history as kept_history
from . import store as stores

RENEW_LEASE = 45                 # how long one copy has to renew a token: longer than GitHub (30), KMS (5) and the store are waited for together
RENEW_WAIT = 4                   # how long another copy waits for that renewal before it carries on with the token it holds
ASK_LEASE = 45                   # how long one copy has to ask GitHub whether a code was approved
TRIES = 12                       # how many times a change that lost to another copy's is made again
RENEW_GRACE = 90                 # how long a refresh token GitHub refused is not taken as the session's end, while the kept record has not changed:
                                 # another copy may hold the new pair and be about to save it
SAVE_PAUSES = (0, 0.1, 0.3, 0.6, 1.0, 1.0)      # a renewed pair is the only good one there is: how its save is tried again within the request (seconds between tries)
GHOST_SECONDS = 120              # a place taken for a session counts as nobody's after this long, until the session's own record says otherwise
REMEMBERED = 400                 # sessions a copy remembers the unlocked token of, at most
LEASE = 60                       # how long a piece of work's lease lasts without being taken again: a copy that dies or is frozen holds things up no longer
BEAT = 15                        # how often a copy that is still working takes its lease again
ACT_WAIT = 30                    # how long a decision waits for somebody else's turn to end before it is refused, with nothing sent
JOB_GRACE = 10                   # a reading left to be done and not begun by anybody after this long is done by the next request that wants it
WATCH_GAPS = (60, 120, 240)      # on a copy that leaves its readings for later (`Room.later`), where every reading is a run that is paid for: after a
                                 # decision the first watch reads at once, the next no sooner than a minute after it, then two minutes, then four
JOB_START = 15                   # on a copy that leaves its work for later: a job still waiting this long after it was left, with no copy at work on
                                 # it, is asked for again (the run that was to do it never began). Sooner, or while a copy is at it, nobody is asked
JOB_TRIES = 3                    # how many times one piece of work left to be done is begun. One that was begun this often and never ended (each
                                 # copy that took it died, or was cut off for taking too long) is not begun again: it is said to have failed
FIRST = "This project is being read from GitHub for the first time here. It takes up to a minute: ask again shortly."
PROGRESS_EVERY = 5               # how far a reading has got is written to the store no more often than this, while one stage of it goes on
PROGRESS_BEAT = 15               # and no less often than this while the reading goes on, though nothing has changed: that the copy making it is alive
PROGRESS_STALE = 40              # progress written longer ago than this is said to nobody: the copy that was writing it has died, or been cut off
PROGRESS_MOST = 30               # writes of it at most, for one reading
MARKED_SECONDS = 15              # a reading that a delivery has come since is still handed out this long after it was made: a burst of deliveries is one reading, not one each
SECOND_LOOK = 21                 # a delivery a reading has been made since is asked about once more this long after it came, where the page is drawn from deliveries (feed.SECOND_LOOK, and a little)
READER_QUIET, READER_WAIT = 900, 60      # the reader is started when nothing was checked for this long; and has this long to make a newer reading before the person's own is made
COPIED_SECONDS = 5               # the same, on a floor that keeps the stored copy (copied.py), where a reading asks only what moved
PAID_AHEAD = 1800                # seconds of the readings' share of the allowance that may be used ahead of time through the stored copy (`Projects._kept_for`): a tenth of an hour's allowance
OFTEN_EVERY, OFTEN_READING = 0.9, 0.3      # app.VERSION_EVERY where a page may ask often (--check-often): just under the page's own second (AUTO_AT_IT) and its soonest ask again (AUTO_SOON)
SETTLE = 2                       # a reading, or GitHub's yes, from less than this after a delivery's mark counts as from before it: GitHub's answers can run
                                 # a moment behind its deliveries, and two machines' clocks differ a little
WORK = {"reading": "reading", "cost": "cost report", "agents": "reading for an agent"}      # what each job is called in the log
STAGES = ("changes", "lines", "hoppers")      # the stages of a reading that are said (status.gather)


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


def kind_of(e: BaseException) -> str:
    """What went wrong, for the server's log: one of these few, or the name of the exception's class. NEVER ITS WORDS:
    they can be a repository's (a factory file's own names and keys, a branch's), and whoever writes those would be
    writing in the log. The words go to whoever asked, and to nobody else (`Room.finish`, `failed`)."""
    e = e.__cause__ if isinstance(e, app.CannotAnswer) and e.__cause__ is not None else e
    if isinstance(e, kept.LowAllowance):
        return "too little is left of the hourly allowance"
    if isinstance(e, urllib.error.HTTPError):
        return f"GitHub answered {e.code if type(e.code) is int else 'something else'}"
    if isinstance(e, config.ConfigError):
        return "the factory file cannot be used"
    if isinstance(e, keep.KeepError):
        return "it could not be kept"
    return type(e).__name__


def placed(e: BaseException) -> str:
    """`kind_of`, and for a failure known only by its class, where in the factory's own code it came from: "TypeError,
    at status.py:LINE", the last of this package's files it passed through. Those are this repository's names and
    numbers, never a project's; the exception's words are still never given, for the reason `kind_of` gives."""
    sort, e = kind_of(e), e.__cause__ if isinstance(e, app.CannotAnswer) and e.__cause__ is not None else e
    if sort != type(e).__name__:
        return sort
    here, at = os.path.dirname(os.path.abspath(__file__)), ""
    for frame, line in traceback.walk_tb(e.__traceback__):
        folder, name = os.path.split(os.path.abspath(frame.f_code.co_filename))
        at = f", at {name}:{line}" if folder == here else at
    return sort + at


def later_of(one, other):
    """Of two readings, the one made later; `one` when it cannot be told. Each reading is numbered as it is begun
    (`serial`: a counter in the store, the same for every copy, so no copy's clock comes into it). A reading
    without a number (the store would not count just then, or it was kept before readings were numbered) is
    ordered by the time written in it."""
    if not isinstance(other, dict) or "as_of" not in other:
        return one
    if not isinstance(one, dict) or "as_of" not in one:
        return other
    a, b = one.get("serial"), other.get("serial")
    if type(a) is int and type(b) is int and a != b:
        return other if b > a else one
    return other if str(other.get("as_of") or "") > str(one.get("as_of") or "") else one


def quietly(work) -> None:
    """Something that tidies up, and may fail without anybody being told: what it leaves lapses by itself."""
    try:
        work()
    except Exception:  # noqa: BLE001
        pass


class Callers:
    """How often each caller may begin something: `most` times in `seconds`, counted once for all copies. What
    app.Callers keeps in memory, kept in the store under a hash of the caller's address."""

    def __init__(self, store, most: int = 5, seconds: float = 600, clock=time.time, kind: str = "caller/"):
        # `kind`: what the count is kept under. "caller/" is the one for every sign-in begun; the sign-ins a floor
        # begins by itself are counted apart as well, under "auto-caller/" (app.AUTO_MOST), never in its place.
        self.store, self.most, self.seconds, self.clock, self.kind = store, most, seconds, clock, kind

    def allow(self, caller: str) -> bool:
        """May this caller begin one more? The list in the store is only ever added to, or has left out what is
        older than `seconds` by the clock of the copy that writes: never an entry for being newer than that
        clock (another copy's clock may be ahead, and a request that began later may have written first). It
        is written back only over the very version that was read. So whatever the order things happen in, and
        whatever the copies' clocks say, what is counted is every beginning still young: the limit cannot leak.
        A copy that keeps losing to others writing at the same moment gives up and allows nothing."""
        key = self.kind + name_of(caller)
        for attempt in range(TRIES):
            now, found = self.clock(), self.store.get(key)      # the clock is read afresh at every try, never once before
            times = [t for t in (found.value.get("times") or [] if found is not None else []) if isinstance(t, (int, float)) and now - t < self.seconds]
            if len(times) >= self.most:
                return False
            until = max([now, *times]) + self.seconds      # kept for as long as its newest entry counts, by anybody's clock
            if (self.store.put_new(key, {"times": [*times, now]}, until) if found is None else self.store.put_if(key, {"times": [*times, now]}, found.version, until)):
                return True
            time.sleep(random.uniform(0, 0.01 * (attempt + 1)))
        return False


class _Spoiled(Exception):
    """What was locked will never open: it is not this key's, or not for this record's words."""


class _Unsure(Exception):
    """(A listed floor, a job's person.) Whether they may still see the project cannot be told just now: the job is
    left where it is for a later run, never dropped as if they could not."""


class _Mine:
    """What one copy remembers of a session it has seen. The store's record is the truth; this saves asking KMS."""

    def __init__(self, **held):
        self.lock, self.tried, self.over, self.unsaved, self.projects, self.used = threading.Lock(), None, False, False, None, 0.0
        self.__dict__.update(held)


class SignIns(app.SignIns):
    """app.SignIns, with everything it kept in memory kept in the store. The same two ways in, the same door, the
    same places and limits; the handler asks it the same things."""

    shared = True                    # said in /me: a restart leaves people signed in
    LONGEST = app.RENEWED_SECONDS    # the longest a kept record may say it lasts (a pass's is longer: agents.Passes)
    agents = None                    # agents.Agents, on a floor where a person's own agents may look; None on every other

    def __init__(self, client_id: str, project, store, key, address: str, deciding: bool = False, opener=signin.straight, clock=time.time, make=None, let_in: str = "",
                 standing=None, secret: str = "", say=None, places=None, start=None, own_clock=None, later: bool = False, serving=None, listed: bool = False, reaching=None, listing=None, news=None, copies=None):
        super().__init__(client_id, project, deciding, opener, clock, make, let_in, standing, secret=secret, address=address, serving=serving, listed=listed, reaching=reaching,
                         listing=listing)
        self.store, self.key, self.server, self.say = store, key, address, say or (lambda text: None)
        # `own_clock`: the clock for what a copy only remembers for itself (how old a reading is, when the door last
        # said yes), where the usual one cannot be relied on. `later`: this copy never reads GitHub inside a
        # request; every reading and cost report is left as a job (`Room.later`). Both are for AWS Lambda (on_lambda.py).
        self.own_clock, self.later = own_clock, bool(later)
        # What the people let in to a project share is in the store too (`Room`, below). `places`: for each
        # project, (where its large things are kept, what its history is called there, what its cost report is):
        # a dict, or build's app.OnDemand.
        if places is not None and let_in:
            # What is left to be done later is done by whichever copy next has the chance (`run_jobs`). Here that is
            # a thread of this copy's; a later stage puts its own way of running `run_jobs` in its place (`start`).
            start = start or (lambda work: threading.Thread(target=work, daemon=True).start())

            def room_for(name):
                """THE MAKER of a project's Room on this copy, made the first time it is wanted (a person's floor
                for it, or a job left for it), and wired to have what is left for it done later. (On a listed floor
                it is handed the record's entry: the Room is for that one repository, kept under app.kept_name, and
                so are its kept places; and a kept place that cannot be had for it is "cannot answer just now" for
                that project: nothing was walked at start to find that out sooner.)"""
                entry, kept_as = (name, app.kept_name(name)) if self.listed else (None, None)
                name = entry.id if self.listed else name
                try:
                    where = (places.for_entry(entry) if isinstance(places, app.OnDemand) else places[name]) if self.listed else places[name]
                except keep.KeepError as e:
                    if not self.listed:
                        raise
                    raise app.CannotAnswer(f"This project's history cannot be kept here: {e}") from e
                room = Room(name, app.LET_IN[let_in], store, *where, clock=clock, say=self.say, lazy=self.later, **({"own_clock": own_clock} if own_clock else {}),
                            **({"kept_as": kept_as} if kept_as else {}))
                room.kick, room.later = (lambda: start(Kick(self, room.project))), self.later      # (the name the Room has now: app.OnDemand)
                room.copies = copies                     # the stored copy its readings go through (copied.py), on a floor that keeps one
                room.news = news                         # what GitHub's deliveries have marked (news.py), on a floor that is told
                return room
            # (A listed floor keeps ROOMS_KEPT Rooms at most on a copy, the least recently used let go first:
            # a shared Room may be, app.OnDemand says why.)
            self.rooms = app.OnDemand(room_for, self.serving, most=app.ROOMS_KEPT if self.listed else None, kept=self.listed)
            self.make = make or self._person
            self.up_front()                              # (app.SignIns.up_front: A WALK, each Room made as the copy starts)
        self.local, self.marks = {}, {}          # {a session's hash: what this copy remembers of it}; {hash: whose turn it is to bring it here}
        self.refusals, self.told = kms.Refusals(key, address, clock, stay.AGAIN_SECONDS), set()      # what KMS refused a moment ago (the key for everybody, or one record alone); what has been said in the log already
        self.usual_at = None

    # The words everything locked is locked for (KMS's "encryption context"). None of them is secret.
    def _words(self, kind: str, name: str, began, until, how: str = "") -> dict:
        return {"factory": kind, "server": self.server, "session": name, "began": str(int(began)), "until": str(int(until)), **({"how": how} if how else {})}

    def _lock(self, what: dict, words: dict) -> str:
        return self.key.lock(json.dumps(what).encode("utf-8"), words)

    def _unlock(self, locked, words: dict) -> dict:
        """What was locked. _Spoiled when it will never open; anything else that goes wrong says nothing about it."""
        name = str(words.get("session"))
        if self.refusals.waiting(name):
            raise kms.Unreachable("The key said no a moment ago.")      # of everything, or of this one record: it is not asked again at once
        try:
            found = json.loads(self.key.unlock(locked, words))
        except kms.Refused:
            raise _Spoiled from None
        except Exception as e:  # noqa: BLE001
            # "The key may not be used" makes everybody wait only when this copy's own test value, locked and
            # unlocked for its own address, is refused too. One record that draws that answer from a key in good
            # order (kms.py says how that could be) waits alone, and holds nobody else out.
            if getattr(e, "about_the_key", False):
                if not self.refusals.refused(name):
                    raise kms.Unreachable("KMS would not open this one just now.") from None
                if "key" not in self.told:
                    self.told.add("key")
                    self.say(f"Sign-ins cannot be opened just now: {e} Nobody's is dropped for it; people see the sign-in card until the key can be used again.")
            raise
        self.refusals.opened()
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

    def _room_for_one(self, again: bool = False, auto: bool = False) -> None:
        """Is there a place, or one that may be taken? Looked at before GitHub is asked for anything. `auto`: as
        app.SignIns, a sign-in begun by itself takes a place only below app.AUTO_HOUSE, and none from anybody."""
        now, found = self.clock(), self.store.get("house")
        house = self._swept(found.value if found is not None else None, now)
        if auto and len(house["p"]) + len(house["s"]) >= app.AUTO_HOUSE:
            raise signin.SignInError(app.AUTO_BUSY)
        stale = any(now - began >= app.SAFE_SECONDS for began, _ in house["p"].values())
        lapsed = any(lapses is not None and now >= lapses for lapses, _ in house["s"].values())
        if len(house["p"]) + len(house["s"]) >= app.MAX_SESSIONS and not stale and not lapsed and not again and self._ghosts(house, now):
            return self._room_for_one(again=True)        # places were held by nobody: looked at once more without them
        if len(house["s"]) >= app.MAX_SESSIONS and not lapsed:
            raise signin.SignInError("Too many people are signed in to this server at once. Try again later.")
        if len(house["p"]) + len(house["s"]) >= app.MAX_SESSIONS and not stale and not lapsed:
            raise signin.SignInError("Too many people are signing in to this server at once. Try again in a couple of minutes.")

    def _ghosts(self, house: dict, now: float) -> bool:
        """The house is full and nobody in it may be put out. Before a newcomer is turned away, a few of the
        places are looked at (ten, picked at random): one whose session has no record is held by nobody (its
        copy died, or it was signed out while the house could not be told), and is given up. Were any?"""
        settled = [name for name, (lapses, _) in house["s"].items() if lapses is None or not now < lapses <= now + GHOST_SECONDS]      # (not one being made this moment)
        nobodys = [name for name in random.sample(settled, min(10, len(settled))) if self.store.get("session/" + name) is None]
        if nobodys:
            self._leave(*nobodys)
        return bool(nobodys)

    def _take(self, name: str, began: float, until: float, auto: bool = False) -> None:
        """Take a place for a sign-in that has begun, or raise: the house is full. As app.SignIns._take and
        _make_room: the oldest stale sign-in gives up its place first, then a session nobody has used since its
        token lapsed; nobody signed in with a good token is ever put out, and nobody in their first two minutes.
        `auto`: a sign-in begun by itself puts nobody out at all, and takes a place only below app.AUTO_HOUSE."""
        now, gone = self.clock(), []

        def take(house):
            house = self._swept(house, now)
            part, signed = house["p"], house["s"]
            del gone[:]
            if auto:
                if len(part) + len(signed) >= app.AUTO_HOUSE:
                    raise signin.SignInError(app.AUTO_BUSY)
                part[name] = [began, until]
                return house
            while len(part) + len(signed) >= app.MAX_SESSIONS and (old := [k for k, one in part.items() if now - one[0] >= app.SAFE_SECONDS]):
                gone.append(("attempt/", min(old, key=lambda k: part[k][0]), None))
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
                gone.append(("session/", oldest, truth.version if truth is not None else None))
                del signed[oldest]
            if len(signed) >= app.MAX_SESSIONS:
                raise signin.SignInError("Too many people are signed in to this server at once. Try again later.")
            if len(part) + len(signed) >= app.MAX_SESSIONS:
                raise signin.SignInError("Too many people are signing in to this server at once. Try again in a couple of minutes.")
            part[name] = [began, until]
            return house
        change(self.store, "house", take)
        for kind, old, version in gone:                  # whoever was part-way through it is told it has lapsed, and begins again.
            if kind == "attempt/" or version is not None:      # (A session's record goes only as the version that was looked at: one renewed since stays.)
                quietly(lambda: self.store.delete(kind + old, version))

    def _finish(self, attempt: str, name: str, lapses, until: float) -> bool:
        """A sign-in part-way through becomes a session, in its place: only if it still has one."""
        now, had = self.clock(), [False]

        def finish(house):
            house = self._swept(house, now)
            had[0] = attempt in house["p"]
            if not had[0]:
                return None
            del house["p"][attempt]
            # Until the session's own record is written the place is taken as one whose token lapses in two
            # minutes: if the copy dies before it writes the record, the place is nobody's in minutes, not hours.
            house["s"][name] = [now + GHOST_SECONDS, until]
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

    def start(self, auto: bool = False) -> tuple[str, str]:
        """With one click: as app.SignIns.start. A hash of the `state` is kept, and the PKCE verifier locked."""
        if not self.one_click:
            raise signin.SignInError("This server signs people in with a code.")
        self._room_for_one(auto=auto)
        state, (verifier, puzzle), held, now = secrets.token_urlsafe(32), signin.challenge(), secrets.token_urlsafe(32), self.clock()
        name, began, until = name_of(held), int(now), int(now + app.ATTEMPT_SECONDS)
        locked = self._lock({"verifier": verifier}, self._words("sign-in", name, began, until))
        self._take(name, began, until, auto=auto)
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
                try:
                    return "signed_in" if self._begin_session(sid, name, mine if mine is not None else self.make(token), pair, web=False) else "expired"
                except Exception:  # noqa: BLE001  GitHub has taken the code, and the sign-in could not be kept: the page is not left waiting on a spent code
                    self._end_attempt(name)
                    raise signin.SignInError("You approved on GitHub, but the sign-in could not be kept here just now, so nobody was signed in. Begin again.") from None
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
        locked = self._lock(self._inside(held), self._session_words(name, held))
        if not self._finish(attempt, name, held.token_until, until):
            quietly(lambda: self.store.delete("attempt/" + attempt))
            return False
        try:
            held.version = self.store.put("session/" + name, self._record(held, locked), until=until)
        except Exception:
            quietly(lambda: self.store.delete("session/" + name))      # (it may have been written and only the answer lost: nobody has its cookie)
            quietly(lambda: self._leave(name))
            raise
        self._told(name, held.token_until)
        if attempt != name:
            quietly(lambda: self.store.delete("attempt/" + attempt))
            quietly(lambda: self.store.delete("wrong/" + attempt))
        else:
            quietly(lambda: self.store.delete("attempt/" + attempt))
        self._attach(name, held, mine)
        self._remember(name, held)
        self.usual = (until - began, bool(refresh))
        self._made(name, held)
        quietly(lambda: self.store.put("usual", {"seconds": until - began, "renewed": bool(refresh)}))
        return True

    def _made(self, name: str, held) -> None:
        """GitHub has just made a token for this person. Counted where agents may connect (agents.Trips), so that connecting
        one never uses up the few GitHub makes in an hour. Nothing on any other floor."""
        if self.agents is not None:
            quietly(lambda: self.agents.trips.made((held.projects.whoami() or {}).get("id")))

    def _session_words(self, name: str, held) -> dict:
        return self._words("session", name, held.began, held.until, "click" if held.web else "code")

    @staticmethod
    def _inside(held) -> dict:
        """What is locked: the two tokens, and when the token lapses. Nothing a copy acts on is taken from outside it."""
        return {"token": held.token, "refresh": held.refresh, "token_until": held.token_until, "early": held.early}

    def _opened(self, name: str, said: dict) -> dict:
        """A session's record, unlocked: {"token", "refresh", "token_until", "early"}. KMS opens it only for the
        record's own beginning, ending and way of signing in, so those are as they were when it was locked.
        _Spoiled when it will never open, or holds what this app never locked."""
        began, until = said.get("began"), said.get("until")
        if type(began) is not int or type(until) is not int or not 0 < until - began <= self.LONGEST or said.get("how") not in stay.HOWS:
            raise _Spoiled
        opened = self._unlock(said.get("locked"), self._words("session", name, began, until, said["how"]))
        number = lambda v: v if isinstance(v, (int, float)) and not isinstance(v, bool) else None      # noqa: E731
        if not isinstance(opened.get("token"), str) or not opened["token"] or (opened.get("refresh") is not None and not isinstance(opened["refresh"], str)):
            raise _Spoiled
        return {"token": opened["token"], "refresh": opened.get("refresh") or None, "token_until": number(opened.get("token_until")), "early": number(opened.get("early")) or 0}

    @staticmethod
    def _record(held, locked: str) -> dict:
        # Outside the lock: the name (checked against GitHub's own before it is believed), and what the lock is
        # tied to. `token_until` out here is for the house's count alone (`_take`); the one acted on is inside.
        return {"login": held.login, "how": "click" if held.web else "code", "began": held.began, "until": held.until, "token_until": held.token_until,
                "renewable": bool(held.refresh), "locked": locked}

    def _attach(self, name: str, held, mine) -> None:
        """The person's floors are told how to reach a renewed token, and how to end the session (as app.SignIns._session)."""
        held.projects = mine
        if hasattr(mine, "renewer"):
            mine.renewer = lambda sent: self._renew(name, held, sent)
        if hasattr(mine, "unrenewed"):
            mine.unrenewed = lambda: held.tried is not None and not held.over
        if hasattr(mine, "closer"):
            mine.closer = lambda: self._close(name, held)
        if self.listed:
            mine.session = name                          # (whose a floor made after this is: `_person`)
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

    def _over(self, name: str, held, gone: bool = False, version: str | None = None) -> None:
        """The session is over. `gone`: and this copy is the one that ends it, for every copy. `version`: only
        if the record is still that one: when the ending rests on what this copy read (a token GitHub refused, a
        name that did not match), a record another copy has renewed since is not this copy's to remove."""
        held.over = True
        self._forget(name)
        if gone:
            quietly(lambda: self._leave(name) if self.store.delete("session/" + name, version) else None)

    def _close(self, name: str, held) -> None:
        """End a session from the inside: GitHub says no to this person on every project (app.Floors). The session
        and both tokens are let go, here and for every copy."""
        self._over(name, held, gone=True)
        held.token = held.refresh = held.token_until = None
        if hasattr(held.projects, "renew"):
            held.projects.renew("")

    # A SESSION, ON WHICHEVER COPY IS ASKED.

    def gone(self, sid) -> bool:
        """As app.SignIns.gone: is there certainly no session by this name in the store? A name that could never be
        one is none; a store that cannot be asked says nothing (False)."""
        if not isinstance(sid, str):
            return False
        if not self._fair(sid):
            return True
        try:
            return self.store.get("session/" + name_of(sid)) is None and self.store.get("attempt/" + name_of(sid)) is None
        except Exception:  # noqa: BLE001
            return False

    def projects_for(self, sid: str | None):
        """Whose floors this cookie opens, or None. The store is asked on every request: a session that is not
        there (signed out, ended, never was) opens nothing, whatever this copy remembers."""
        return self._floors_of(name_of(sid)) if self._fair(sid) else None

    def _floors_of(self, name: str, only: str | None = None):
        """`only`: (a listed floor, for a job left for that one project) a copy that has not seen the session asks
        the door about that project alone (`_arrive`), and whatever cannot be told is _Unsure, not None."""
        only = only if self.listed else None
        if self.agents is not None and name.startswith("agent-"):      # (a job an agent's question left: a session's name is a hash, and never begins so)
            return self.agents.floors_for_job(name, only)
        try:
            found = self.store.get("session/" + name)
        except stores.StoreError:
            if only is not None:
                raise _Unsure from None
            return None                                  # it cannot be known that they are signed in: they are not taken to be
        if found is None:
            self._forget(name)
            return None
        held = self._here(name, found, only)
        if held is None:
            return None
        # THE ENDING IS THE ONE THE TOKENS WERE LOCKED FOR. `held.until` was among the words KMS unlocked them
        # for; the store's own ending for the record is only tidying, and anybody who can write the table can
        # move it. Past the locked ending the session is refused and removed, whatever the record says.
        if self.clock() >= held.until:
            self._over(name, held, gone=True)
            return None
        if held.token_until is not None and self._renew(name, held) is None:
            return None                                  # the token lapsed and could not be renewed: signed out
        return held.projects

    def _here(self, name: str, found, only: str | None = None):
        """What this copy remembers of the session the store has just handed it, brought up to date. A copy that
        has not seen the session unlocks its tokens and asks the door afresh. One at a time for a session.
        `only`: as `_floors_of`."""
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
                if only is not None:
                    raise _Unsure
                return None                              # KMS or GitHub could not be asked a moment ago: not asked again at once
            try:
                if held is not None and not held.over:
                    return held if self._adopt(name, held, found) else None      # renewed by another copy: its tokens are taken up
                return self._arrive(name, found, mark, only)
            except _Unsure:
                raise
            except _Spoiled:                             # what is kept will never open, and may be a forgery: it goes
                quietly(lambda: self.store.delete("session/" + name, found.version))
                quietly(lambda: self._leave(name))
                self._forget(name)
                return None
            except Exception:  # noqa: BLE001  whatever went wrong, nobody comes in by it
                mark["tried"] = self.clock()
                if only is not None:
                    raise _Unsure from None
                return None

    def _adopt(self, name: str, held, found) -> bool:
        """Another copy renewed this session: what it saved is unlocked and used from now on."""
        said = found.value
        opened = self._opened(name, said)
        if (said["began"], said["until"], said["how"] == "click") != (held.began, held.until, held.web):
            raise _Spoiled                               # a session begins and ends when it did: a record that says otherwise is not this session's
        held.token, held.refresh, held.token_until, held.early = opened["token"], opened["refresh"], opened["token_until"], opened["early"]
        held.version, held.tried, held.unsaved = found.version, None, False
        if hasattr(held.projects, "renew"):
            held.projects.renew(held.token)
        return True

    def _arrive(self, name: str, found, mark: dict, only: str | None = None):
        """A session this copy has not seen. Nothing is shown on the strength of what the store holds: the door is
        asked afresh, exactly as at sign-in, with the person's own access.

        `only` (a listed floor, for a job left for that one project): the door is asked about THAT project alone
        (app.Floors.door_one): GitHub is not asked which repositories the person can reach, and nothing else is
        asked about. A no to that one project says nothing of their others, so it ends nothing; whatever cannot be
        told is _Unsure. Such a session is not remembered on this copy: the next request it brings here, for
        anything, asks the whole door afresh."""
        said = found.value
        web = said.get("how") == "click"
        if web != self.one_click:                        # this server signs people in the other way now: they sign in again, that way
            quietly(lambda: self.store.delete("session/" + name))
            quietly(lambda: self._leave(name))
            return None
        opened = self._opened(name, said)
        held = _Mine(token=opened["token"], refresh=opened["refresh"], token_until=opened["token_until"], early=opened["early"], began=said["began"], until=said["until"],
                     web=web, login=said.get("login") if isinstance(said.get("login"), str) else None, version=found.version)
        if self.clock() >= held.until:                   # past the ending it was locked for (`_floors_of`)
            self._over(name, held, gone=True)
            return None
        mine = self.make(held.token)
        self._attach(name, held, mine)
        if held.token_until is not None and self._renew(name, held) is None:
            if not held.over:
                mark["tried"] = self.clock()
                if only is not None:
                    raise _Unsure                        # (the token could not be renewed just now: that says nothing of the job)
            return None
        verdict = ""
        if self.let_in:
            try:
                verdict = mine.door_one(only) if only is not None else mine.door() if self.own_door and hasattr(mine, "door") \
                    else "" if self.standing(mine) in app.LET_IN[self.let_in] else "not_allowed"
            except Exception:  # noqa: BLE001  GitHub would not say: nobody comes in on a guess
                verdict = "unchecked"
        who = (mine.login() or {}).get("login") if not verdict and held.login and hasattr(mine, "login") else None
        if verdict == "not_allowed" and only is not None:
            return None                                  # not let in to that one project: the job is not theirs to have done, and nothing else is ended
        if verdict == "not_allowed":
            self._over(name, held, gone=True)            # GitHub's no on every project is about the person: the session ends, whatever its record is now
            return None
        if isinstance(who, str) and who.lower() != held.login.lower():
            self._over(name, held, gone=True, version=held.version)      # a token that is somebody else's: that record goes
            return None
        if verdict and only is not None and not held.over:
            raise _Unsure                                # cannot be told just now: the job stays
        if verdict or held.over:                         # GitHub would not say. Tried again shortly
            mark["tried"] = self.clock()
            return None
        if only is None:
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
            if self._refused_at(held) is not None:       # GitHub has refused this very pair, and the record has not moved on since (`_here` has just looked)
                return self._still_refused(name, held)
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
                # GitHub is not offered a refresh token it has already refused: another copy's refusal of this very
                # pair is written in the store, and is taken as this copy's own.
                noted = self.store.get("refused/" + name)
                if noted is not None and noted.value.get("version") == held.version and isinstance(noted.value.get("at"), (int, float)):
                    held.refused = (held.version, min(now, noted.value["at"]))
                    return self._still_refused(name, held)
                try:
                    pair = signin.renew(self.client_id, held.refresh, self._secret() if held.web else None, self.opener)
                except Exception:  # noqa: BLE001  GitHub could not be asked, which says nothing either way: the token held may still be good
                    held.tried = self.clock()
                    return None if held.over else held.token if sent is None else None
                if held.over:                            # signed out while GitHub was being asked: nothing is kept
                    return None
                if pair is None:
                    return self._said_no(name, held)
                lasts = pair.get("lasts")
                held.token, held.refresh, held.tried = pair["token"], pair.get("refresh") if lasts else None, None
                held.token_until, held.early = (now + lasts if lasts else None), (min(app.RENEW_BEFORE, lasts / 2) if lasts else 0)
                held.unsaved, held.owner = True, owner   # GitHub has spent the old refresh token: the new pair must reach the store
                self._made(name, held)
                if hasattr(held.projects, "renew"):
                    held.projects.renew(pair["token"])
                return held.token if self._save(name, held) else None
            except (stores.StoreError, _Spoiled, kms.Unreachable, kms.Refused):
                held.tried = self.clock()
                return held.token if sent is None and not held.over else None
            finally:
                if not held.unsaved:                     # (a pair not yet saved keeps its lease until it lapses: nobody else spends the old token meanwhile)
                    quietly(lambda: self.store.release("renewing/" + name, owner))

    def _said_no(self, name: str, held):
        """GitHub would not renew with the refresh token this copy holds. That ends the session only if that
        token is still the one kept. A lease is told by clocks, and a copy can stall: another copy may have
        renewed meanwhile, and then the token refused here was simply spent, by a renewal that worked.

        So the record is read again, for a little while. If it has moved on, the other copy's pair is taken up
        and nothing is removed. If it has not, the other copy may hold the new pair and not have saved it yet
        (it stalled, or the store would not take it): the record is left alone for RENEW_GRACE seconds from the
        first such no (`_still_refused`). Only after that is the session ended, and then only the version this
        copy read is removed: never a record somebody has renewed since.

        WHILE IT WAITS, NOTHING IS SHOWN. GitHub has refused this pair, and whether that is a renewal that
        worked elsewhere or the person's leave taken away cannot be told yet. So until the record moves on the
        session opens nothing on this copy: not a reading it holds, not what the door said a minute ago. The
        person sees the sign-in card, and is back where they were, without signing in, as soon as the other
        copy's pair is kept.

        WHEN THE WAIT BEGAN is held in two places: this copy's own memory, and a note in the store (so that
        other copies wait from the same moment, and do not offer GitHub the refused token again). Whichever is
        earlier counts. Somebody who can write the table and removes the note therefore restarts nothing here;
        on a copy that had not yet met the refusal it buys one more ask of GitHub and one more wait, in which
        that copy shows nothing either."""
        ends = time.monotonic() + RENEW_WAIT
        while True:
            found = self.store.get("session/" + name)
            if found is None:
                self._over(name, held)
                return None
            if found.version != held.version:
                self._adopt(name, held, found)
                return held.token
            if time.monotonic() >= ends:
                break
            time.sleep(0.05)
        now = self.clock()
        self.store.put_new("refused/" + name, {"at": now, "version": held.version}, until=now + 10 * RENEW_GRACE)
        first = self.store.get("refused/" + name)
        if first is not None and (first.value.get("version") != held.version or not isinstance(first.value.get("at"), (int, float))):      # (a note left about an earlier pair says nothing of this one)
            self.store.put("refused/" + name, {"at": now, "version": held.version}, until=now + 10 * RENEW_GRACE)
            first = None
        held.refused = (held.version, min(now, first.value["at"]) if first is not None else now)
        return self._still_refused(name, held)

    @staticmethod
    def _refused_at(held):
        """When GitHub first refused the pair this copy holds, as far as this copy knows; None when it has not."""
        refused = getattr(held, "refused", None)
        return refused[1] if refused is not None and refused[0] == held.version else None

    def _still_refused(self, name: str, held) -> None:
        """GitHub has refused the pair held, and the kept record is still that pair's. Nothing is opened by it
        (None), and nobody is asked anything: not GitHub, which has answered, and not the store, which the
        caller has just read. When RENEW_GRACE seconds have gone by since the first refusal the session is
        ended, for every copy: only the version this copy read."""
        if self.clock() - self._refused_at(held) >= RENEW_GRACE:
            self._over(name, held, gone=True, version=held.version)
            quietly(lambda: self.store.delete("refused/" + name))
        return None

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
        """The renewed pair, locked for the session's own beginning and ending (which never change: a renewal
        cannot make the week longer) and put in the old one's place, only if the record is still the one this
        copy read. False when it is not: signed out meanwhile, and a renewal brings nothing back.

        The new pair is the only good one there is, so the save is tried again within the request (SAVE_PAUSES),
        with the renewal's lease taken again each time so that no other copy offers GitHub the spent token
        meanwhile. If the store or KMS still will not, the pair is held here and saved at this person's next
        request to this copy. Another copy asked first finds the old record, is refused by GitHub, and leaves
        the record alone for RENEW_GRACE seconds (`_said_no`), which is this copy's time to save. If that runs
        out, or this copy dies first, the session ends for every copy alike and the person signs in again."""
        for pause in SAVE_PAUSES:
            time.sleep(pause)
            if getattr(held, "owner", None):
                quietly(lambda: self.store.lease("renewing/" + name, held.owner, RENEW_LEASE))
            try:
                locked = self._lock(self._inside(held), self._session_words(name, held))
                version = self.store.put_if("session/" + name, self._record(held, locked), held.version, until=held.until)
                if not version:
                    # Not over the version this copy read. Either the session is gone, or this very write was
                    # done a moment ago and only its answer was lost: then what is kept opens to this pair.
                    found = self.store.get("session/" + name)
                    if found is None or self._opened(name, found.value)["token"] != held.token:
                        self._over(name, held)
                        return False
                    version = found.version
            except Exception:  # noqa: BLE001
                continue
            held.version, held.unsaved = version, False
            self._told(name, held.token_until)
            return True
        return True

    # WHAT IS LEFT TO BE DONE (the Room's jobs, below).

    def _person(self, token: str, whoami=None, hub=None, of=None, **more):
        """A signed-in person's floors: as app.SignIns makes them, each project's behind its shared Room. (The rest is
        for one of their agents alone, agents.py: how GitHub is asked who they are and about a project, and what each
        project's floor is, so that an agent's floors are made here as the person's own are.)"""
        own = {"clock": self.own_clock} if self.own_clock else {}
        mine = self.floors_for(token, door=bool(self.let_in), deciding=self.deciding, **own, **({"whoami": whoami} if whoami else {}))
        hub = hub or (lambda name, tok: kept.KeptHub(name, tok, kept.Store(), opener=app.Renewing(kept.Keepalive(), mine)))
        # Each project's floor made when first wanted (app.Floors.maker), with the token the person holds then.
        def make(name):
            floor = (of or Projects)({name: mine.token}, deciding=self.deciding, whoami=mine.whoami, hub=hub, histories=lambda name: kept_history.History(),
                                     room=self.rooms.get(name), **own, **more, **self.entry_for(name))
            floor.talk_store = self.store                # the conversations (intake.Talks) in the table every copy shares
            floor.ai_keys = self.ai_keys                 # people's own AI keys (ai_keys.py), or None
            floor.talk_later = self._leave_reply
            if self.listed:                              # (a listed floor makes each floor when it is first wanted, often after the session was
                floor.session = getattr(mine, "session", None)      # attached to the floors: each is told whose it is as it is made, `_attach`)
            return floor
        mine.maker = make
        return self.up_front(mine)                       # (app.SignIns.up_front: A WALK, each floor made as their floors are)

    def _leave_reply(self, project: str, number: int, turn: int, owners: list, *work) -> None:
        """A reply of a conversation (intake.Talks) left to be written by a run of its own, as the jobs are: which reply, and whose AI keys may
        be used, by number. Never a key, nor any words. `work`: it is an answer about work under way (intake.Answers)."""
        def leave(waiting):
            return {"replies": [*((waiting or {}).get("replies") or [])[-49:], [number, turn, owners, *work]]}
        try:
            change(self.store, f"replies/{project.lower()}", leave, until=self.clock() + 600)
        except stores.StoreError:
            return                                       # the reply is closed as cut short when nothing has come (intake.TALK_STALE)
        room = self.rooms.get(project)
        if isinstance(room, Room):
            room.kick()

    def _write_replies(self, project: str) -> int:
        """Write what replies were left, one after another. Each is taken before it is written, so no reply is written twice, and one whose copy
        dies is closed as cut short."""
        from . import intake, talker
        done = 0
        while True:
            taken = []

            def take(waiting, taken=taken):
                taken.clear()
                if not (waiting or {}).get("replies"):
                    return None
                taken.append(waiting["replies"].pop(0))
                return waiting
            change(self.store, f"replies/{project.lower()}", take, until=self.clock() + 600)
            if not taken:
                return done
            number, turn, owners, *work = taken[0]
            talks = (intake.Answers if work else intake.Talks)(self.store, project)
            value = talks.read(number)
            if value is None or not turn < len(value["turns"]) or value["turns"][turn]["sealed"]:
                continue
            talker.write(talks.reply_to(number, turn, value), self.ai_keys, owners)
            done += 1

    def run_jobs(self, only: str | None = None) -> int:
        """Do whatever was left to be done (a reading, a cost report) that no copy is doing now. -> how many
        this copy did. Each is done as the person who asked, with their own access, if they are still signed in
        and still let in; if they are not it is dropped, and the next person to ask leaves it again as
        themselves. Safe to call at any time, from any copy, as often as wanted: a lease lets one copy do each."""
        done = 0
        # With `only` (a Room's own kick, and on Lambda the jobs event that names its project): that project alone,
        # and nothing is walked. Its Room is made on demand only if the server serves it (app.OnDemand asks
        # `serving.has`), so a name it does not serve makes nothing and asks nothing; on a listed floor it is the
        # record's own name whatever capitals it was given in, so one project has one Room and one set of jobs.
        # Without `only` (a jobs event that names no project, as copies before 0.97.0 sent): A WALK over every
        # project served, making each one's Room on demand, so that a copy that has made none yet still finds every
        # job waiting; a list that cannot be walked (a listed floor's) refuses it out loud (app.every_one), and on
        # Lambda it is refused before it gets here (on_lambda.py). Whether the person who left a job may still see
        # the project is asked as for any question (`_run_job`: Floors.floor; on a listed floor, of that project alone).
        for project in ((only,) if only is not None else app.every_one(self.serving)):
            room = self.rooms.get(project)
            if not isinstance(room, Room):
                continue
            if self.ai_keys is not None:                 # first: somebody is watching for it
                try:
                    done += self._write_replies(room.project)
                except Exception as e:  # noqa: BLE001
                    room.tell(f"A reply of {room.project} could not be written ({type(e).__name__}).")
            for kind in ("reading", "cost", *(("agents",) if self.agents is not None else ())):
                try:
                    if kind in (room.look().get("jobs") or {}):
                        done += self._run_job(room, kind)
                except Exception as e:  # noqa: BLE001  one job that cannot be done does not stop the others
                    room.tell(f"The {WORK[kind]} of {room.project} could not be begun ({type(e).__name__}).")
        return done

    def _run_job(self, room, kind: str) -> int:
        held = Held(self.store, f"job/{kind}/{room.kept_as}")
        if not held.take():
            return 0                                     # another copy is doing it
        try:
            job = (room.look().get("jobs") or {}).get(kind)      # looked at again, now that it is ours: it may have been done meanwhile
            if job is None:
                return 0
            try:
                # (A listed floor: for this project alone, as its record names it. Not let in, not served or signed
                # out is a drop, as on the fixed list; what cannot be told just now leaves the job for a later run.)
                mine = self._floors_of(job.get("by"), only=room.project) if isinstance(job.get("by"), str) else None
                floor = mine.floor(room.project) if mine is not None else None
            except (_Unsure, app.CannotAnswer) if self.listed else ():
                room.tell(f"The {WORK[kind]} of {room.project} waits: whether whoever asked for it may still see it cannot be told just now.")
                return 0
            except Exception:  # noqa: BLE001  not let in any more, or it cannot be known
                floor = None
            if getattr(getattr(floor, "room", None), "kept_as", room.kept_as) != room.kept_as:
                # (listed) The record is for another repository now: this job was left for the one before, and is never
                # done for this one. One just left stays, as the record may be read afresh in a moment; one still
                # passed over after JOB_START is dropped, or the page would say "being read" for ever (0.157.1).
                if room.clock() - job["asked"] >= JOB_START:
                    room.tell(f"The {WORK[kind]} of {room.project} was dropped: it was left for another repository than the project's record now names.")
                    room.drop(kind)
                return 0
            if floor is None or not hasattr(floor, "run"):
                room.tell(f"The {WORK[kind]} of {room.project} was dropped: whoever asked for it is signed out, or is not let in.")
                room.drop(kind)
                return 0
            # Begun, and counted before it is: work that was begun JOB_TRIES times and never ended is not begun again.
            # (A copy cut off part-way leaves its lease to lapse and the job where it was; without this count a job
            # that can never end in the time a copy has would be begun for ever, each time as the person who asked.)
            begun = self.store.count(f"begun/{kind}/{room.kept_as}/{name_of(json.dumps(job, sort_keys=True))}", 1, until=self.clock() + 3600)
            if begun > 1:
                room.tell(f"The {WORK[kind]} of {room.project} was begun before and did not end: " + (f"begun again (time {begun} of {JOB_TRIES})." if begun <= JOB_TRIES else "given up."))
            if begun > JOB_TRIES:
                room.finish(kind, "This was begun several times and could not be finished in the time this server may work for. Try again later.", by=job.get("by"), sort="begun too often")
                return 0
            floor.run(kind, job) if room.later else floor.run(kind)      # (told which job it is, where how far it has got is said to those waiting)
            return 1
        finally:
            held.give_back()
            measure, room.measure = room.measure, None
            if measure is not None:                      # (after the lease: a reading asked for meanwhile is not held up by it)
                quietly(measure)
            compare, room.compare = room.compare, None
            if compare is not None:
                quietly(compare)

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
        with self.lock:
            held = self.local.get(name_of(sid))
        until = held.until if held is not None and not held.over else found.value.get("until") if found is not None else None      # (the ending it was locked for, where this copy has unlocked it)
        left = int(until - self.clock()) if found is not None and type(until) is int else 0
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
        quietly(lambda: self._leave(name))               # signed out is signed out; a place the house could not be told of is found to be nobody's (`_ghosts`)

    def drop(self, held: str | None) -> None:
        """Let go of a one-click sign-in that was begun and not finished. It never signs anybody out."""
        if not self._fair(held):
            return
        name = name_of(held)
        found = self.store.get("attempt/" + name)
        if found is not None and found.value.get("web"):
            self._end_attempt(name)


# WHAT THE PEOPLE LET IN TO ONE PROJECT SHARE, when the copies of the server share a store.
#
# app.Room keeps these in one process's memory: the newest reading anybody made, when somebody last decided
# something, what was already asked of GitHub, whose turn it is to decide, the cost report and whether one is
# being worked out. Here they are in the store, so that they are the same on every copy:
#
#     room/PROJECT            one small thing for the project, changed by compare-and-set:
#                               newest    which reading is everybody's newest: when it began and ended, and which
#                                         version of the kept history holds it
#                               decided   when somebody last decided something (a reading begun before is not the newest)
#                               history   which version of the kept history is the current one
#                               jobs      what is left to be done (below)
#                               failed    why the last try at a cost report failed, and when; and for each person whose
#                                         reading failed (a hash of their session), why and when. One person's failed
#                                         reading is theirs alone: it may speak of their own hourly allowance
#                               cost      which cost report is the current one, when it was made, what it cost to ask
#                               prompt    who has just decided something, and is owed a reading at once
#     asked/PROJECT/HASH      one for each thing asked of GitHub from here, for a quarter of an hour
#     turns/PROJECT           how many decisions have had their turn: a counter
#     acting/PROJECT          a lease: one decision at a time, across every copy
#     job/KIND/PROJECT        a lease: one copy at a time works on what was left to be done
#
# and the two things too large for the store are in the kept place (S3), written on a condition so that no copy
# can undo another's work without knowing (keep.Bucket.store): the history (with the last reading whole), and the
# cost report.
#
# NOTHING HAPPENS BEHIND THE SCENES THAT IS NOT WRITTEN DOWN. app.Projects reads GitHub behind an older reading it
# has handed out, and works the cost out behind an answer that says "working", each in a thread of its own. A copy
# that is frozen between requests has no such thread to count on. So here what would be done behind the scenes is
# written in the store as a JOB (what, for which project, a hash of whose session asked, when), the answer says
# honestly that it is being done (`reading`, `working`), and the job is done by whichever copy next has the
# chance: `SignIns.run_jobs()`. A copy that dies part-way through leaves a lease that lapses, and the job is still
# there for the next.

class Kick:
    """What a Room's kick hands to whatever runs the jobs (SignIns' `start`): the work of running ONE project's
    jobs, which says which project that is. A long-lived copy runs it in a thread; on Lambda it is not run here
    at all, and the function is run once more with a jobs event that names `project` (on_lambda.py)."""

    def __init__(self, signins, project: str):
        self.signins, self.project = signins, project

    def __call__(self) -> int:
        return self.signins.run_jobs(self.project)


class Held:
    """A lease held for as long as a piece of work takes. It is taken for LEASE seconds and taken again every
    BEAT while the work goes on. A copy that dies, or is frozen, stops taking it again: it lapses, and another
    copy may have it."""

    def __init__(self, store, key: str):
        self.store, self.key, self.owner, self.over = store, key, secrets.token_hex(8), threading.Event()

    def take(self) -> bool:
        if not self.store.lease(self.key, self.owner, LEASE):
            return False
        threading.Thread(target=self._beat, daemon=True).start()
        return True

    def _beat(self) -> None:
        while not self.over.wait(BEAT):
            try:
                if not self.store.lease(self.key, self.owner, LEASE):
                    return                               # it lapsed, and is somebody else's now
            except Exception:  # noqa: BLE001  not taken again this time: tried again at the next beat
                pass

    def give_back(self) -> None:
        self.over.set()
        for _ in range(2):                               # tried twice: a lease that is not given back holds things up until it lapses
            try:
                self.store.release(self.key, self.owner)
                return
            except Exception:  # noqa: BLE001
                pass


class Asked:
    """What has been asked of GitHub from here, for everybody let in and on every copy. It stands where
    app.Room.asked (a dict in memory) stands, and is used the same way by app.Projects._decide.

    `get` does two things in one step: it asks whether this was asked for already, and if it was not it writes
    down that it is being asked for now. One step, because two copies may be asked the same thing at the same
    moment: of two that write at once, the store lets one (put_new), and the other is told it was already asked.
    What is written stays for a quarter of an hour whether or not GitHub's answer comes back, and whether or not
    the copy lives to see it: a lost answer holds everybody back, on every copy. Only a decision that was refused
    before anything was sent takes its mark back (`withdraw`).

    A mark says one of three things: written down and sending not begun; sending begun (`sending`, written by
    `Sending` just before the request goes); sent (`sent`). The first, found by somebody in their own turn, is
    taken over: nothing was sent. The second is all that is known when a copy died in the middle, and the
    words then say so (`Projects.act`)."""

    def __init__(self, room):
        self.room, self.mine = room, threading.local()

    def _key(self, mark) -> str:
        return f"asked/{self.room.kept_as}/{name_of(json.dumps(mark))}"

    def get(self, mark, default=None):
        room, key = self.room, self._key(mark)
        self.mine.unsure = False
        for _ in range(3):
            now = room.clock()
            mine = {"at": now, "sending": False, "sent": False}
            if room.store.put_new(key, mine, until=now + app.ASKED_SECONDS):
                self.mine.claimed = [*getattr(self.mine, "claimed", []), key]
                return default
            found = room.store.get(key)
            if found is None:
                continue
            if not found.value.get("sending") and not found.value.get("sent"):
                # Written down, and its sending never begun (`sending` is written before anything is sent). Whoever
                # wrote it is not in their turn now, for this request is in its own; if they are only frozen they
                # are refused when they wake (`Turn.confirm`). So nothing was sent, and the mark is taken over.
                if room.store.put_if(key, mine, found.version, until=now + app.ASKED_SECONDS):
                    self.mine.claimed = [*getattr(self.mine, "claimed", []), key]
                    return default
                continue
            self.mine.unsure = not found.value.get("sent")      # sending had begun, and nothing says it ended: it may or may not have been asked
            return room.own_clock() - (now - found.value["at"])      # as a time by this copy's own clock, which is what the asker compares it with
        raise stores.Unreachable("The store could not say whether this was asked for already.")

    def sending(self) -> None:
        """Said in the store just before anything is sent: from here on it is not known that nothing was sent.
        Raises when it cannot be said, or the mark is no longer this request's: then nothing is sent."""
        for key in getattr(self.mine, "claimed", []):
            found = self.room.store.get(key)
            if found is None or found.value.get("sending") or not self.room.store.put_if(key, {**found.value, "sending": True}, found.version, until=found.until):
                raise stores.Unreachable("The mark that this is being asked for is no longer this request's.")

    def __setitem__(self, mark, when) -> None:           # it was sent: the mark stays, come what may
        now = self.room.clock()
        quietly(lambda: self.room.store.put(self._key(mark), {"at": now, "sending": True, "sent": True}, until=now + app.ASKED_SECONDS))

    def pop(self, mark, default=None):
        quietly(lambda: self.room.store.delete(self._key(mark)))
        return default

    def withdraw(self) -> None:
        """Nothing was sent: the marks this request wrote are taken back, so that it may be asked again at once."""
        for key in getattr(self.mine, "claimed", []):
            def back(key=key):
                found = self.room.store.get(key)
                if found is not None and not found.value.get("sent") and not found.value.get("sending"):
                    self.room.store.delete(key, found.version)
            quietly(back)
        self.mine.claimed = []

    def settle(self) -> None:
        self.mine.claimed = []


class Turn:
    """One decision at a time, across every copy: a lease. It stands where app.Room.acting (a lock) stands. A
    decision that cannot have its turn in ACT_WAIT seconds is refused, and nothing is sent."""

    def __init__(self, room):
        self.room, self.mine = room, threading.local()

    def __enter__(self):
        held, ends = Held(self.room.store, "acting/" + self.room.kept_as), time.monotonic() + ACT_WAIT
        while True:
            try:
                if held.take():
                    break
            except stores.StoreError:
                raise decide.Refused("Whose turn it is to decide could not be asked, so nothing was sent. Try again in a moment.") from None
            if time.monotonic() >= ends:
                raise decide.Refused("Somebody else's decision on this project is still being taken, so nothing was sent. Try again in a moment.")
            time.sleep(0.05)
        self.mine.held, self.mine.entered = held, self.room.turns[0]      # (how many turns had been taken when this one began)
        return self

    def confirm(self) -> None:
        """Immediately before anything is sent: is this still this request's turn, and has nobody's come between?
        A copy can be frozen for longer than a lease lasts, holding the turn; when it wakes, another decision
        may have been taken and the reading it checked against be out of date. The lease must still be had
        (taken again now), and the count of turns must be what it was when this turn began. Otherwise
        decide.Refused: nothing is sent, and the person presses again."""
        held = getattr(self.mine, "held", None)
        try:
            still = held is not None and held.store.lease(held.key, held.owner, LEASE) and self.room.store.count("turns/" + self.room.kept_as, 0) == self.mine.entered
        except stores.StoreError:
            still = False
        if not still:
            raise decide.Refused("This server stopped for a while in the middle of this, and it is no longer its turn to decide, so nothing was sent. "
                                 "Read the project again, look once more, and press again.")

    def __exit__(self, *exc):
        self.mine.held.give_back()
        return False


class Turns:
    """How many decisions have had their turn, for every copy: a counter. It stands where app.Room.turns stands
    (`turns[0]`, `turns[0] += 1`). When the store cannot say, the answer is one that equals nothing, so a reading
    taken before the turn is always taken again inside it."""

    def __init__(self, room):
        self.room = room

    def __getitem__(self, n):
        try:
            return self.room.store.count("turns/" + self.room.kept_as, 0)
        except stores.StoreError:
            return float("nan")

    def __setitem__(self, n, value) -> None:
        quietly(lambda: self.room.store.count("turns/" + self.room.kept_as, 1))


class _Text:
    def __init__(self, text):
        self.text = text

    def load(self, name):
        return self.text


class History(kept_history.History):
    """One project's kept history, the same for every copy: one object in the kept place, as it always was, but
    read and written on a condition.

    Each copy holds the history in memory, as history.History does, and knows which version of the object that
    is (S3's tag). Before it is used the copy asks whether the object has changed (`catch_up`: only when the
    store's pointer says so). When a copy adds to it (a reading's steps, a note of a decision, a cost summary)
    it writes the whole object back ON THE CONDITION that it is still the version it read. If another copy wrote
    meanwhile, S3 refuses; this copy reads the other's version, adds its own steps to that, and writes again.
    So two copies adding steps at the same moment both end up in it. Adding is safe to do twice: a step is kept
    once however often it is added.

    Read, change and write on a condition, and not a log to append to, because what the app is allowed to do in
    the kept place is read and write an object by name: it cannot list, and a log would need listing, and tidying
    as well. The object is written in the request that changed it, never behind the scenes. A failure to keep it
    is said once and stops nothing: it is a cache of GitHub's account."""

    def __init__(self, place, name: str, say=None, lazy: bool = False, project: str = ""):
        super().__init__()
        self.project = project                           # (only for what is said of it)
        self.unsure = False                              # was the first look's 403 said as "none yet, or refused"? Then a refusal after one is kept is said as well
        self.place, self.thing, self.tag, self.undone, self.busy, self.say, self.on_saved = place, name, None, [], threading.RLock(), say or (lambda text: None), None
        self.afresh = self.merged = None                 # which writing-afresh the kept history last went through, and whether this copy has added what it held to it
        self.looked = False                              # has this copy looked for what is kept yet?
        if lazy:                                         # not as the copy starts: when the project is first asked about (`catch_up`, which everything that uses it calls first)
            return
        try:
            self.looked = True
            self._load()
        except Exception as e:  # noqa: BLE001  begun empty: it is a cache
            self._tell("load", str(e) if isinstance(e, keep.KeepError) else f"What was kept could not be read back ({type(e).__name__}).")

    def _load(self, known: bool = True) -> None:
        try:
            text, tag = self.place.fetch(self.thing, self.tag if known else None)
        except keep.Unseen:
            # Refused, or not there: S3 says the same for both to a role that may not list the bucket. When this
            # copy has had the object before, what it holds is offered on the condition that NOTHING is there. If
            # the object was deleted, that writes it afresh, and every copy takes this one up as the history (the
            # store is told which version it is). If it is there after all, S3 refuses the write, nothing is
            # changed, and the read is tried once more: another copy may have written it afresh this moment; if
            # it still cannot be read, that is a real refusal, and is said. Nothing kept can be lost by it.
            if self.tag is None:
                if known:
                    # This copy's first look, with nothing kept that it knows of: on a new floor, or a project's
                    # first, there is simply no history yet, and S3 says 403 for that too. Said as what it is:
                    # either. (A save writes it on the condition that nothing is there, which settles which; once
                    # one is kept, a refusal after that is said in its own words, `_known`.)
                    self.unsure = True
                    raise keep.Unseen(f"No history is kept for {self.project or 'this project'} yet, or S3 refused to give it back (HTTP 403): "
                                      "it is read again as soon as one is kept.") from None
                raise
            was, self.afresh = self.afresh, secrets.token_hex(8)
            try:
                self.tag = self.place.store(self.thing, self._text(), None)
            except keep.Clash:
                self.afresh = was
                text, tag = self.place.fetch(self.thing, None)
            except Exception:
                self.afresh = was
                raise
            else:
                self.merged, self.undone = self.afresh, []
                if self.on_saved is not None:
                    quietly(lambda: self.on_saved(self.tag))
                self.say("The kept history was gone from the bucket, and was written afresh from what this copy holds.")
                return
        if text is keep.SAME:
            return
        if text is None and self.tag is not None:
            # It was there and is gone (somebody deleted it from the bucket). What this copy holds is all there
            # is: it is kept, and written afresh by the next save, not thrown away for an empty one.
            self.tag, self.undone = None, self.undone or [lambda: None]
            return
        fresh = kept_history.History(keeper=_Text(text), name=self.thing)      # read as history.History reads what was kept: nothing ill made comes through
        try:
            mark = json.loads(text).get("afresh")
            mark = mark if isinstance(mark, str) and 0 < len(mark) <= 64 else None
        except (ValueError, AttributeError, TypeError):  # (nothing kept yet, or not what this app kept)
            mark = None
        with self.lock:
            if mark is not None and mark != self.merged:
                # What is kept was written afresh by one copy, from what it held, after the object was deleted.
                # Another copy may have kept things the writer had not yet caught up with: they were in the
                # object that is gone, and are now only in that copy's memory. So each copy, the first time it
                # meets a writing-afresh, adds what it held and the new object lacks, and keeps the result.
                for mine, theirs in ((self.steps, fresh.steps), (self.changes, fresh.changes), (self.requests, fresh.requests)):
                    for name, one in mine.items():
                        theirs.setdefault(name, one)
                self.undone = self.undone or [lambda: None]
            self.steps, self.changes, self.requests, self.waiting, self.reading, self.since, self.costs = \
                fresh.steps, fresh.changes, fresh.requests, fresh.waiting, fresh.reading, fresh.since, fresh.costs
            self.afresh = self.merged = mark if mark is not None else self.afresh
        self.tag = tag
        self._known()
        for again in self.undone:                        # what this copy added and has not yet kept is added to the other's version
            again()

    def _known(self) -> None:
        """A history is kept, and this copy has it: if the first look said "none yet, or refused", a refusal from
        now on is a real one, and is said (once, as every failure to read it is)."""
        if self.unsure:
            self.unsure = False
            self.told.discard("load")

    def catch_up(self, tag=None) -> None:
        """Bring this copy's history up to what is kept, if that is another version than it has."""
        with self.busy:
            if tag is not None and tag == self.tag:
                return
            was, self.looked = self.merged, True
            try:
                self._load()
            except Exception as e:  # noqa: BLE001
                self._tell("load", str(e) if isinstance(e, keep.KeepError) else f"What was kept could not be read back ({type(e).__name__}).")
                return
            if self.merged != was and self.undone:       # this copy has just added what it held to a history written afresh: kept now, for every copy
                self.save()

    def _do(self, work) -> None:
        with self.busy:
            self.undone = [*self.undone[-50:], work]
            work()

    def add(self, report: dict, steps: list, changes: dict, shown: bool = True) -> None:
        def work():
            was = self.reading
            kept_history.History.add(self, report, steps, changes, shown)
            # The newest reading stands: one another copy kept since is not put back by an older one.
            if shown and later_of(report, was) is not report:
                with self.lock:
                    self.reading = was
        self._do(work)

    def show(self, report: dict) -> None:
        """A reading to be shown and no more: nothing of it is added to what happened. A later one stands."""
        def work():
            with self.lock:
                if later_of(report, self.reading) is report:
                    self.reading = report
        self._do(work)

    def note(self, step: dict) -> None:
        self._do(lambda: kept_history.History.note(self, step))

    def add_cost(self, report: dict) -> None:
        self._do(lambda: kept_history.History.add_cost(self, report))

    def answer(self, report: dict) -> dict:
        return {**super().answer(report), "kept": True}

    def _text(self) -> str:
        with self.lock:
            return json.dumps({"format": kept_history.FORMAT, "since": self.since, "steps": self.steps, "changes": self.changes, "requests": self.requests,
                               "waiting": self.waiting, "reading": self.reading, "costs": self.costs, **({"afresh": self.afresh} if self.afresh else {})})

    def save(self) -> str | None:
        """Keep what this copy added. -> the version now kept, or None when it could not be kept."""
        with self.busy:
            if not self.undone:
                return self.tag
            looked = False
            for _ in range(6):
                text = self._text()
                try:
                    self.tag = self.place.store(self.thing, text, self.tag)
                    self.undone = []
                    self.told.discard("save")
                    self._known()
                    if self.on_saved is not None:
                        quietly(lambda: self.on_saved(self.tag))
                    return self.tag
                except keep.Clash:                       # another copy wrote first: its version is read, and this copy's steps added to it
                    try:
                        self._load(known=False)
                    except Exception as e:  # noqa: BLE001
                        self._tell("save", str(e) if isinstance(e, keep.KeepError) else f"It could not be kept ({type(e).__name__}).")
                        return None
                except Exception as e:  # noqa: BLE001  a failure to keep it is not a failure of the reading
                    # S3 may refuse a write over an object that is no longer there in the same words as any other
                    # refusal. So what is there is looked at once (`_load` writes a vanished object afresh), and
                    # the write tried again; a refusal that is still one is said.
                    if isinstance(e, keep.KeepError) and self.tag is not None and not looked:
                        looked = True
                        try:
                            self._load(known=False)
                            continue
                        except Exception as again:  # noqa: BLE001
                            e = again
                    self._tell("save", str(e) if isinstance(e, keep.KeepError) else f"It could not be kept ({type(e).__name__}).")
                    return None
            self._tell("save", "The history could not be kept: other copies kept writing it first. It will be tried again.")
            return None


class Room(app.Room):
    """What the people let in to one project share, kept in the store and the kept place (above)."""

    def __init__(self, project: str, allowed: tuple, store, place, history_name: str, cost_name: str, clock=time.time, own_clock=time.monotonic, say=None, lazy: bool = False,
                 kept_as: str | None = None):
        super().__init__(allowed, History(place, history_name, say, lazy=lazy, project=project))
        self.project, self.store, self.place, self.cost_name, self.clock, self.own_clock = project, store, place, cost_name, clock, own_clock
        # What everything the Room keeps in the store is kept under (`PROJECT` in the names above): the project's
        # name on the fixed list; on a listed floor its name and its repository's number (app.kept_name).
        self.kept_as = kept_as or project
        self.key, self.kick, self.woke = "room/" + self.kept_as, (lambda: None), threading.Event()
        self.say, self.told = say or (lambda text: None), None      # the server's log, and what was last said there (`tell`)
        self.measure = None          # what to say of the reading that has just ended, once its lease is given back; only where readings are measured (measure.py)
        self.compare = None          # what is left to do of the reading that has just ended, after its lease too: hold the feed against it (feed.py)
        self.left_out = 0            # how many answers the stored copy had no room for, as last said in the log
        self.unwritten = False       # the last try at writing the stored copy failed (said in the log once)
        self.owed = 0.0              # seconds of the readings' share that readings here used and the store would not write down (`Projects._charge`)
        self.copies = None           # copied.Copies, on a floor that keeps the stored copy (0.155.0)
        self.news = None             # news.News, on a floor that GitHub's deliveries are marked for (0.146.0)
        self.started = (None, 0.0, None)     # the reader, as this copy started it: (when the reading it is to better was made, when first, when last) (Projects._behind)
        self.begun = False           # this copy has looked whether the reader is to be started for it (Projects.begin)
        self.later = False           # True: nothing is read from GitHub inside a request. Every reading, the first and "Read again" too, is left as a job
        self.asked, self.acting, self.turns = Asked(self), Turn(self), Turns(self)
        self.cost_kept, self.cost_lock = (None, None), threading.Lock()      # (which version, the report): this copy's own copy of the cost report
        self.history.on_saved = lambda tag: self.alter(lambda said: {**said, "history": tag} if said.get("history") != tag else None)

    def tell(self, text: str | None) -> None:
        """Say in the server's log what went wrong with this project's readings (0.157.1: until then only whoever
        asked was told, on the page). The same words are not said twice running; None: it goes well again."""
        if text is not None and text != self.told:
            self.say(text)
        self.told = text

    def look(self) -> dict:
        found = self.store.get(self.key)
        return found.value if found is not None else {}

    def glance(self) -> dict:
        """`look`, for what is only a saving: when the store cannot be asked, as if nothing were shared."""
        try:
            return self.look()
        except stores.StoreError:
            return {}

    def alter(self, how) -> dict:
        return change(self.store, self.key, lambda said: how(said or {}))

    def ask(self, kind: str, by) -> bool:
        """Write down that this is left to be done. False when the store would not take it."""
        now = self.clock()
        try:
            self.alter(lambda said: None if kind in (said.get("jobs") or {}) else {**said, "jobs": {**(said.get("jobs") or {}), kind: {"by": by, "asked": now}}})
            return True
        except stores.StoreError:
            return False

    def finish(self, kind: str, why: str | None = None, by=None, sort: str = "why is said to whoever asked", **more) -> None:
        """The job is done, or could not be: it is no longer left to be done, and why it failed is kept a while.
        A reading's failure is kept for the person whose reading it was (`by`), and said to nobody else. `sort`: what
        sort of failure, for the server's log (`placed`, `kind_of`, or fixed words): the log is never given `why`."""
        now = self.clock()

        def done(said):
            said["jobs"] = {k: v for k, v in (said.get("jobs") or {}).items() if k != kind}
            failed = said["failed"] = dict(said.get("failed") or {})
            if kind == "reading":
                theirs = {k: v for k, v in (failed.get("reading") or {}).items() if k != str(by) and now - v["at"] < app.KEPT_SECONDS}
                failed["reading"] = {**theirs, **({str(by): {"why": str(why)[:500], "at": now}} if why is not None else {})}
            else:
                failed.pop(kind, None)
                if why is not None:
                    failed[kind] = {"why": str(why)[:500], "at": now}
            said.update(more)
            return said
        try:
            self.alter(done)
        except Exception as e:  # noqa: BLE001  (it will be begun again, as nothing says it ended)
            self.tell(f"That the {WORK[kind]} of {self.project} ended could not be written in the store ({type(e).__name__}).")
        else:
            self.tell(f"The {WORK[kind]} of {self.project} failed: {sort}." if why is not None else None)
        woke, self.woke = self.woke, threading.Event()
        woke.set()

    def drop(self, kind: str) -> None:
        """Whoever asked is no longer here to do it as: the next to ask leaves it to be done as themselves."""
        quietly(lambda: self.alter(lambda said: {**said, "jobs": {k: v for k, v in (said.get("jobs") or {}).items() if k != kind}} if kind in (said.get("jobs") or {}) else None))

    def wait_for(self, kind: str, seconds: float) -> None:
        """Wait until this is no longer left to be done, on any copy, or the time is up."""
        ends = time.monotonic() + seconds
        while time.monotonic() < ends:
            try:
                if kind not in (self.look().get("jobs") or {}):
                    return
            except stores.StoreError:
                return
            self.woke.wait(max(0.0, min(1.0, ends - time.monotonic())))

    def keep_cost(self, report: dict) -> str:
        """The cost report, kept for every copy. -> its version."""
        text = json.dumps({"format": 1, "report": report})
        try:
            _, tag = self.place.fetch(self.cost_name, self.cost_kept[0])
        except keep.KeepError:
            tag = self.cost_kept[0]                      # (S3 says "refused" for "not there" to a role that may not list)
        try:
            tag = self.place.store(self.cost_name, text, tag)
        except keep.Clash:                               # another copy kept one this moment: this one takes its place, on the same condition
            tag = self.place.store(self.cost_name, text, self.place.fetch(self.cost_name)[1])
        with self.cost_lock:
            self.cost_kept = (tag, report)
        return tag

    def cost_report(self, tag) -> dict | None:
        """The cost report that is kept, read from the kept place when this copy does not have that version."""
        with self.cost_lock:
            if self.cost_kept[0] == tag and self.cost_kept[1] is not None:
                return self.cost_kept[1]
            try:
                text, found = self.place.fetch(self.cost_name, self.cost_kept[0] if self.cost_kept[1] is not None else None)
                if text is keep.SAME:
                    return self.cost_kept[1]
                said = json.loads(text) if text is not None else None
                report = said.get("report") if isinstance(said, dict) and said.get("format") == 1 and isinstance(said.get("report"), dict) else None
            except Exception:  # noqa: BLE001  it is a cache: what cannot be read back is worked out again
                return None
            if report is not None:
                self.cost_kept = (found, report)
            return report


class Progress:
    """How far a reading that is being made has got, for the people waiting on it: "read 12 of 31 changes". Only
    on a copy that leaves its readings for later (`Room.later`), where the first reading of a project is some
    tens of seconds during which the person would otherwise be shown one unchanging line.

    It is what status.gather is given to tell (`progress`), and it keeps ONE small thing in the store,
    `progress/PROJECT`: the stage, how many of how many, when that was written, and whose reading it is. Each
    write is a write that is paid for, and nothing rests on any of them, so they are few: one as each stage
    begins, then one every PROGRESS_EVERY seconds while a stage goes on (never one for each change read, and
    never one for each request to GitHub), and one every PROGRESS_BEAT seconds when nothing has changed, so
    that those waiting can tell a reading that is slow from one whose copy has died. Some six to eight writes
    for a reading of half a minute, PROGRESS_MOST at the very most, each a few hundred bytes.

    A write that fails is nothing: the reading goes on, and the page says less. Nothing is removed at the end:
    progress is said only beside the very job it was written for, while that job is still left to be done, and
    only if it was written in the last PROGRESS_STALE seconds; DynamoDB tidies the thing away by itself."""

    def __init__(self, room, by, everybodys: bool, job):
        self.room, self.by, self.everybodys, self.job = room, by, bool(everybodys), (job or {}).get("asked")
        self.lock, self.over = threading.Lock(), threading.Event()
        self.stage, self.done, self.total, self.wrote, self.writes = None, None, None, None, 0
        threading.Thread(target=self._beat, daemon=True).start()

    def __call__(self, stage, done=None, total=None) -> None:
        if stage not in STAGES or self.over.is_set():
            return
        whole = lambda n: n if type(n) is int and n >= 0 else None      # noqa: E731
        with self.lock:
            new = stage != self.stage
            if not new and (whole(done) or 0) <= (self.done or 0):      # (changes are read side by side, and may be counted out of order: the count never goes back)
                return
            self.stage, self.done, self.total = stage, whole(done), whole(total)
            due = new or self.wrote is None or time.monotonic() - self.wrote >= PROGRESS_EVERY
        if due:
            self._write()

    def _write(self) -> None:
        with self.lock:
            if self.stage is None or self.writes >= PROGRESS_MOST:
                return
            self.writes, self.wrote = self.writes + 1, time.monotonic()
            now = self.room.clock()
            said = {"by": self.by, "shared": self.everybodys, "job": self.job, "stage": self.stage, "done": self.done, "total": self.total, "at": now}
        quietly(lambda: self.room.store.put("progress/" + self.room.kept_as, said, until=now + 600))

    def _beat(self) -> None:
        while not self.over.wait(PROGRESS_BEAT):
            if self.wrote is not None and time.monotonic() - self.wrote >= PROGRESS_BEAT:
                self._write()

    def close(self) -> None:
        self.over.set()


NOT_MINE = object()


class Sending:
    """How a decision reaches GitHub on a server whose copies share a store: through the person's own opener, but
    not before the turn is confirmed to be this request's still (`Turn.confirm`) and the store has been told that
    sending is beginning (`Asked.sending`). If either cannot be done, nothing is sent (decide.Refused). A
    decision that is more than one request to GitHub is confirmed before each; when a later one cannot be, some
    of it was sent, and that is said (decide.NotKnown)."""

    def __init__(self, inner, room):
        self.inner, self.room, self.mine = inner, room, threading.local()

    def begin(self) -> None:
        self.mine.sent = 0

    def __call__(self, req, timeout: float = 60):
        try:
            self.room.acting.confirm()
            if not getattr(self.mine, "sent", 0):
                self.room.asked.sending()
        except (decide.Refused, stores.StoreError) as e:
            if getattr(self.mine, "sent", 0):
                raise decide.NotKnown("Part of this was sent to GitHub and the rest could not be, so it is not known how it stands. Look on GitHub before trying again.") from None
            raise e if isinstance(e, decide.Refused) else decide.Refused("The record of what is being decided here could not be reached, so nothing was sent. Try again in a moment.") from None
        self.mine.sent = getattr(self.mine, "sent", 0) + 1
        return self.inner(req, timeout=timeout)


class Projects(app.Projects):
    """app.Projects for one person on one project, behind a door, on a server whose copies share a store: what
    the people let in share is the Room's (above), and what app.Projects did behind the scenes is left as a job."""

    session = None                   # a hash of the session these floors belong to: who asked, when a job is left (SignIns._attach)
    often = False                    # whether this server lets a page ask often (a setting, noted by `version`)
    reading_hub = None               # what its readings through the stored copy ask GitHub with (`_through_the_copy`)
    numbered, unsaid = None, False   # of the reading being made (`_read`): its number, and whether something on it is only a delivery's word yet
    yes_at = let_in_at = None        # when GitHub last said yes to this person, and when that was last used (app.Projects._still_let_in)

    def renew(self, token: str) -> None:
        super().renew(token)
        if self.reading_hub is not None:
            self.reading_hub.token = token

    def _wall(self, when: float) -> float:
        """A time by this copy's own clock, as the time by everybody's clock."""
        return self.room.clock() - (self.clock() - when)

    def _still_let_in(self, project: str) -> None:
        self._ask_again(project)
        super()._still_let_in(project)
        if (held := self.kept.get((project, "access"))):      # when GitHub itself said so. (`let_in_at` is when its kept answer was last used)
            self.yes_at = held[0]

    def _marks(self) -> tuple:
        """What GitHub's deliveries have marked for this very repository (news.News.of), by the number GitHub gave this
        person for it. (None, None) on a floor that is not told, and before the door has asked."""
        return self.room.news.of(self.repository[0]) if self.room.news is not None and self.repository is not None else (None, None)

    def _ask_again(self, project: str) -> None:
        """A delivery said that who can see this repository may have changed: GitHub's yes to this person from before
        it no longer stands, and neither does the while a yes is good for when GitHub cannot answer. GitHub is asked
        again now, with their own access, and its answer decides. The mark itself never says yes or no. (0.146.1) The
        while ends whether or not the answer itself is still kept: "Read again" lets go of it."""
        moved, held = self._marks()[1], self.kept.get((project, "access"))
        last = held[0] if held else self.yes_at if self.yes_at is not None else self.let_in_at
        if moved is not None and last is not None and self._wall(last) < moved + SETTLE:
            self.kept.pop((project, "access"), None)
            self.let_in_at = None

    def _kept_for(self, project: str, report) -> float:
        """How long a reading is handed out again. On a floor GitHub's deliveries are marked for (news.py): when
        nothing has come since the reading was begun, there is nothing newer to read, so it is kept KEPT_SECONDS or
        longer, and then read again all the same, in case a delivery was lost; when something has, MARKED_SECONDS.
        Either way no more often than the allowance allows (app.afforded). Not told: as it always was."""
        usual, came = super()._kept_for(project, report), self._marks()[0]
        if came is None or not isinstance(report, dict):
            return usual
        try:
            begun = calendar.timegm(time.strptime(str(report.get("as_of")), "%Y-%m-%dT%H:%M:%SZ"))      # (when its reading of GitHub began: status.gather)
        except ValueError:
            return usual
        looked = begun >= came + SETTLE
        partial = report.get("partial") is True          # there was more to ask than a minute's share: the rest is asked soon, and again until there is none
        if looked and not partial and not (report.get("again") is True and begun < came + SECOND_LOOK):
            return max(app.KEPT_SECONDS, usual)
        # What the last reading cost: this person's own, or else what everybody's newest cost whoever made it (a copy that
        # has just started holds none of GitHub's earlier answers, and pays for a whole reading). Never slower than untold.
        said = self.room.glance()
        newest, until = said.get("newest") or {}, said.get("paid_until")
        wait = app.afforded(self._last_cost(project, report) or newest.get("cost"))
        if self.room.copies is None:
            return min(usual, max(MARKED_SECONDS, wait))
        # Through the stored copy most readings cost next to nothing and one in a while is dear, so it is what they have all
        # cost that counts, and not the last alone: `paid_until` is when the share will have made up for every one of them,
        # and a delivery is held back only while that is more than PAID_AHEAD away. So an hour's readings use the share, and
        # at most a tenth of the allowance and one reading more. (Counted from when the reading in hand was begun, which is
        # never later than when it was made.) What could not be written there is known to this copy alone: until it is,
        # what the last one cost counts as well, as it does without the stored copy.
        if self.standing in ("admin", "write") and type(until) in (int, float):
            wait = max(until - PAID_AHEAD - begun, wait if self.room.owed else 0.0)
        return min(usual, max(SECOND_LOOK if looked and partial else came + SECOND_LOOK - begun if looked else COPIED_SECONDS, wait))

    def version(self, project: str) -> dict:
        said = super().version(project)
        self.often = self.room.news is not None and self.room.news.often
        return {**said, "often": True} if self.often else said

    def _version_every(self, last: dict) -> float:
        """Where a page may ask often: sooner than it asks, and sooner still while a newer reading is being made."""
        if not self.often:
            return super()._version_every(last)
        return OFTEN_READING if last.get("reading") else OFTEN_EVERY

    def _do(self, kind: str, work):
        """Do a piece of work only one copy should do at a time. NOT_MINE when another has it."""
        held = Held(self.room.store, f"job/{kind}/{self.room.kept_as}")
        try:
            if not held.take():
                return NOT_MINE
        except stores.StoreError:
            return NOT_MINE
        try:
            return work()
        finally:
            held.give_back()

    def _number(self, project: str) -> int | None:
        """The number of a reading that is beginning, from the store, for every copy alike (`later_of`): above the kept
        reading's, whatever the store counts from. None when it will not count (it is then ordered by its time)."""
        room = self.room
        try:
            number, last = room.store.count("made/" + room.kept_as, 1), (room.history.reading or {}).get("serial")
            if type(last) is int and number <= last:
                # The store began counting again under a kept reading with a higher number. The floor moved from a list to
                # the records (what is kept for a project then gains its repository's number, app.kept_name) and its
                # history was copied; or to another address (every name in its table is under the address), or was given
                # a new table, and its history, in the bucket, came along. It counts on from there. (0.157.1: until then that one stood as the newest
                # until as many readings had been made again, and nothing said so.)
                number = room.store.count("made/" + room.kept_as, last - number + 1)
                room.tell(f"The numbers of {project}'s readings had begun again below the kept one's ({last}), so this one is number {number}.")
            return number
        except stores.StoreError as e:
            room.tell(f"The store would not number a reading of {project} ({type(e).__name__}): it is ordered by its time.")
            return None

    def _read(self, project: str, progress=None) -> dict:
        """As app.Projects._read: read GitHub now, add what it says happened to the kept history, and when the
        reading is everybody's, say so in the store. `progress`: told how far the reading has got (status.gather)."""
        room = self.room

        def work():
            made.append(True)
            if not room.history.looked:                  # (a copy that has not looked for what is kept yet: what is remembered of ended changes comes from it)
                room.history.catch_up()
            self.numbered, self.unsaid = self._number(project), False
            report = gather(self._config(project), 7, keep_events=True, remembered=self._settled(project),
                            **({"progress": progress} if progress is not None else {}))      # (asked for only where it is said to somebody: otherwise the reading is called exactly as it always was)
            if self.numbered is not None:                # (another than it began with, when a page was shown first: `_show_first`)
                report = {**report, "serial": self.numbered}
            found = app.history(report)
            room.history.catch_up(room.glance().get("history"))
            if self.unsaid:                              # something on it is a delivery's word that GitHub's answer did not have yet: shown, and written down by the reading in which it has
                room.history.show(report)
            else:
                room.history.add(report, found["steps"], found["changes"], shown=everybodys)
            return report
        everybodys = self.standing in ("admin", "write")
        began = room.clock()
        through = room.copies is not None and everybodys
        gather = self._through_the_copy(project) if through else lambda *a, **k: app.status.gather(self._to_draw(project, app.kept.Reading(self.hubs[project]), a, k), *a, **k)
        made, report = [], None
        try:
            report = self._ask(project, "report", work)
        finally:                                         # it was paid for, whatever becomes of it: not read to its end, not kept, or overtaken
            if through and made:
                self._charge(self.cost(project) if report is None else report.get("github"))
        tag = room.history.save()
        held = self.kept.get((project, "report"))
        if tag and everybodys and held and held[1] is report and getattr(self, "shared_one", None) is not report:
            at = self._wall(held[0])

            def share(said):                             # not when somebody decided something after it began: the reading that decision started is coming
                if said.get("decided") is not None and began < said["decided"]:
                    return None
                was = said.get("newest")
                if isinstance(was, dict) and later_of(report, was) is not report:      # a later reading is everybody's already: an earlier one that ended after it does not take its place
                    return {**said, "history": tag} if said.get("history") != tag else None
                return {**said, "history": tag, "newest": {"began": began, "at": at, "as_of": report.get("as_of"), "tag": tag, **({"serial": report["serial"]} if "serial" in report else {}),
                                                           **({"cost": report.get("github")} if room.news is not None else {})}}
            quietly(lambda: room.alter(share))
            self.shared_one = report
        return report

    def _to_draw(self, project: str, reading, a: tuple, k: dict, copy=None):
        """The reading, as it is. Where readings are measured, what it is made with is held until it has been drawn once more
        from its own answers (measure.py), as a copy of the server that had worked out none of the open changes would."""
        if app.kept.measuring():
            self.to_draw = lambda: (reading, a, {n: v for n, v in k.items() if n not in ("progress", "remembered")},
                                    {n: v for n, v in self._settled(project).items() if n != "open"}, copy)
        return reading

    def _charge(self, cost) -> None:
        """Write down what a reading through the stored copy used of the share (`paid_until`, which `_kept_for` reads), with
        whatever could not be written down before it."""
        room = self.room
        owed = room.owed + app.afforded(cost)
        if not owed:
            return

        def charge(said):
            before, now = said.get("paid_until"), room.clock()
            return {**said, "paid_until": max(now, before if type(before) in (int, float) else 0) + owed}
        room.owed = owed
        try:
            room.alter(charge)
            room.owed = 0.0
        except Exception:  # noqa: BLE001                  (the reading stands: `_kept_for` goes by what the last one cost until this is written)
            pass

    def _through_the_copy(self, project: str):
        """status.gather, for a reading made through the stored copy (copied.py): what GitHub's lists show to have moved
        is asked about, and the rest is as GitHub last said it. Everything is asked when there is no copy, when a
        whole reading is due (copied.due), or when somebody pressed "Read again" since. It asks through a hub of
        its own, so that nothing a deciding press reads has ever been near the copy."""
        from . import copied                             # (loaded only by a server given a table for it)

        def page_reading(cfg, *a, **k):
            room, main, now = self.room, self.hubs[project], self.room.clock()
            if not callable(getattr(main, "conditional", None)):
                return app.status.gather(app.kept.Reading(main), cfg, *a, **k)
            hub = self.reading_hub = self.reading_hub or self.costing(project)
            hub.token, hub.allowance = main.token, main.allowance
            hub.start_counting()
            held, whole, at = room.copies.read(self, project)
            seen, trouble = None, None
            try:
                seen = room.copies.fed(self, project)    # (before GitHub is asked anything: what comes after stays for the next)
            except Exception as e:  # noqa: BLE001       (nothing is shown from it: the reading goes on without)
                trouble = type(e).__name__
            reading = copied.Reading(hub, held)
            came = room.news.of(self.repository[0])[0] if room.news is not None else None
            shows = seen is not None and seen.on        # (is the page drawn from what deliveries say, before GitHub is asked?)
            last = max([row["i"] for row in seen.fed.rows], default=0) / 1_000_000 if shows else 0
            if held and last > at:                       # (else what there is was there for the last reading, which was drawn with it)
                try:
                    began, before = time.perf_counter(), room.history.reading
                    first = copied.draw(hub, held, seen.shown(held, at), lambda drawn: app.status.gather(
                        drawn, cfg, *a, **{**{n: v for n, v in k.items() if n != "progress"}, "remembered": {n: v for n, v in (k.get("remembered") or {}).items() if n != "open"}}), before)
                    if first is not None:
                        self._show_first(project, first, before, at, now)
                        room.say(f"Shown first, project {seen.number}: drawn in {time.perf_counter() - began:.2f} s, {room.clock() - last:.1f} s after the last row came.")
                except Exception as e:  # noqa: BLE001  (the reading goes on without)
                    room.say(f"Shown first, project {seen.number}: could not be drawn ({type(e).__name__}).")
            part, late = copied.due(now, whole, at, came is not None and came > at - SETTLE)
            part = bool(held) and part and (room.glance().get("whole_asked") or 0) < at
            try:
                if part:
                    told = [room.news.numbers_since(self.repository[0], at - ago) if room.news is not None and not late else None for ago in (copied.LATE, copied.SETTLING)]
                    if shows and told[0] is not None:
                        room.history.catch_up(room.glance().get("history"))      # (what everybody is shown now, whichever copy made it)
                        told[0] = seen.asks(told[0], room.history.reading)
                        part = told[0] is not None
                if part:
                    reading.look(now, *told, only=shows)
                else:
                    reading.look_whole()
                over = {path: said for path, said in seen.shown({**held, **reading.got}, at).items() if not path.startswith("final ")} if shows else {}
                if over:                                 # GitHub's answers are from before these: they stand, and nothing worked out from them is remembered
                    self.unsaid = True
                    reading.put(over)
                    k = {**k, "remembered": {n: v for n, v in (k.get("remembered") or {}).items() if n != "open"}}
                report = app.status.gather(self._to_draw(project, reading, (cfg, *a), k, lambda: (reading.next_copy(), copied)), cfg, *a, **k)
            finally:                                     # what it cost is this reading's, beside the factory file's own question
                with main.tally:
                    main.counts, main.allowance = {n: main.counts[n] + hub.counts[n] for n in main.counts}, hub.allowance or main.allowance
                    for kind, (paid, free) in (hub.kinds or {}).items():
                        was = (main.kinds if main.kinds is not None else {}).setdefault(kind, [0, 0])
                        was[0], was[1] = was[0] + paid, was[1] + free
                    for kind, more in (hub.spent or {}).items() if main.spent is not None else ():
                        main.spent[kind] = [x + y for x, y in zip(main.spent.get(kind, (0, 0.0, 0)), more)]
            if shows or trouble is not None:             # whether or not anything came, or could be read (`fed`: a merge is judged by none of it, but by GitHub's own account of the change at the press: `_decide`)
                report = {**report, "fed": True}
            if shows and part and seen.dropped:          # not everything there was to ask has been asked: said as it is, with the word for "a newer one is coming", by which nothing is merged
                report = {**report, "partial": True, "reading": True}
            if shows and seen.young():                   # what GitHub said of these may be from before them: asked once more, SECOND_LOOK after they came
                report = {**report, "again": True}
            answers, written = reading.next_copy(), True
            if not part or late or answers != held or shows and (seen.fed.rows or seen.fed.needs):      # (then also to say when: what was there by then has been drawn)
                try:
                    wrote = room.copies.write(self, project, answers, whole if part else now, now)
                    room.unwritten = False
                    if wrote is not None and wrote[1] != room.left_out:      # (said when it changes, and not at every reading)
                        room.left_out = wrote[1]
                        room.say(f"Stored copy of {wrote[0]}: {wrote[1]} answers left out, too large.")
                except Exception as e:  # noqa: BLE001  (this reading stands; the next asks everything again)
                    if not room.unwritten:
                        room.say(f"The stored copy of {project} could not be written ({type(e).__name__}): until it can, a reading asks GitHub more than it need.")
                    room.unwritten, written = True, False
            if seen is not None and written:             # (not written: the next reading begins from the same copy, and needs the same rows)
                asked, against = {name: said for name, said in reading.got.items() if said is not held.get(name)}, room.copies.against

                def compare():
                    try:
                        room.say(against(seen, held, at, asked, not part))
                    except Exception as e:  # noqa: BLE001
                        room.say(f"Feed of {seen.number}: could not be compared ({type(e).__name__}).")
                if room.later:
                    room.compare = compare
                else:
                    compare()
            elif trouble is not None:
                room.say(f"Feed: could not be read ({trouble}).")
            return report
        return page_reading

    def _show_first(self, project: str, report: dict, before, at: float, began: float) -> None:
        """Make a page drawn before GitHub was asked (copied.draw) everybody's, while the reading that asks goes on. It is dated
        when the copy was made (`at`), says that a newer one is being made, and adds nothing to the kept history: what
        happened is written down when GitHub has said it. It has the number the reading began with; the reading takes the next,
        before it asks anything, so that it is the later of the two."""
        room, serial = self.room, self.numbered
        self.numbered = self._number(project)
        report = {**report, "fed": True, "as_of": max(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at)), str((before or {}).get("as_of") or "")), "reading": True}
        numbered = {**report, "serial": serial} if serial is not None else report
        room.history.catch_up(room.glance().get("history"))
        room.history.show(numbered)
        tag = room.history.save()

        def share(said):
            was = said.get("newest")
            if said.get("decided") is not None and began < said["decided"] or isinstance(was, dict) and later_of(numbered, was) is not numbered:
                return None                              # somebody decided something since it was begun (after that only GitHub's word is shown), or a later one is there
            return {**said, "history": tag, "newest": {"began": began, "at": room.clock(), "as_of": report["as_of"], "tag": tag, **({"serial": serial} if serial is not None else {}),
                                                       **({"cost": was["cost"]} if isinstance(was, dict) and "cost" in was else {})}}
        if tag:
            quietly(lambda: room.alter(share))

    def _newest(self, said: dict, held) -> dict | None:
        """Everybody's newest reading, when it is young and newer than this person's own."""
        newest = said.get("newest")
        if not isinstance(newest, dict) or self.room.clock() - newest["at"] >= self._kept_for(next(iter(self.tokens), ""), self.room.history.reading) or (held and later_of(held[1], newest) is held[1]):
            return None                                  # (their own, when it is that very reading or a later one: it says what it cost them)
        reading = self.room.history.reading
        return {k: v for k, v in reading.items() if k != "github"} if isinstance(reading, dict) and "as_of" in reading else None

    def _report(self, project: str) -> dict:
        """As app.Projects._report. Where that reads GitHub behind an older reading, this leaves a job."""
        if project not in self.hubs:
            raise app.NotFound(project)
        room, pressed = self.room, project in self.joining
        if project in self.joining:                      # "Read again" while a reading is under way: that one is the fresh one, wait for it
            self.joining.discard(project)
            if not room.later:                           # (a copy that leaves its readings for later does not wait either: the answer says one is being made)
                room.wait_for("reading", 60)
        self._still_let_in(project)
        said = room.glance()                             # (when the store cannot be asked, this person reads for themselves: sharing is a saving)
        room.history.catch_up(said.get("history"))
        held, afresh = self.kept.get((project, "report")), project in self.afresh
        behind = None if afresh or pressed else self._behind(project, said)
        if behind is not None:
            return behind
        shared = None if afresh else self._newest(said, held)
        if shared is not None:
            return self._honestly(shared, said, said["newest"]["at"])      # somebody else read it since, on whichever copy: GitHub is not asked again
        # (Their own reading is current only if nobody has decided anything since it was made, through any copy.)
        # (...and only if no later reading is everybody's. A copy never hands out a reading made before one it could know of.)
        if held and self.clock() - held[0] < self._kept_for(project, held[1]) and not (said.get("decided") is not None and self._wall(held[0]) < said["decided"]) \
                and later_of(held[1], said.get("newest")) is held[1]:
            return self._honestly(held[1], said, self._wall(held[0]))
        # Nothing young: the latest reading this copy can know of is handed out while a newer one is made. That is
        # the later of this person's own last reading here and the one in the kept history (which another copy
        # may have made since: this copy's own is then from before it, perhaps from before a decision).
        old = held[1] if held else room.history.reading
        if held and later_of(held[1], room.history.reading) is not held[1]:
            old = {k: v for k, v in room.history.reading.items() if k != "github"}      # (what it cost is whoever made it's own)
        if afresh or not isinstance(old, dict) or "as_of" not in old:
            self.afresh.discard(project)
            if room.later:
                return self._later(said, old if isinstance(old, dict) and "as_of" in old else None, afresh)
            return self._read(project)
        wall = room.clock()
        job, failed = (said.get("jobs") or {}).get("reading"), self._failed(said)
        if job is None and failed is None:
            if not room.ask("reading", self.session):
                if room.later:                           # (never within a request there: said, beside the reading there is)
                    return {**old, "reading": False, "reading_failed": "A newer reading could not be asked for just now. Try again in a moment."}
                return self._read(project)               # it cannot be left to be done: it is done now
            room.kick()
            held = self.kept.get((project, "report"))    # a kick that did it there and then has it already
            if held and self.clock() - held[0] < self._kept_for(project, held[1]):
                return held[1]
            said = room.glance()
            room.history.catch_up(said.get("history"))
            shared = self._newest(said, held)
            if shared is not None:
                return shared
            job, failed = (said.get("jobs") or {}).get("reading"), self._failed(said)
        elif job is not None:
            if room.later:                               # (never within a request here: whoever runs the jobs is asked again, if no run has begun)
                self._nudge("reading", job)
            elif wall - job["asked"] >= JOB_GRACE:       # left to be done, and nobody has had the chance: this request does it, if nobody is
                done = self._do("reading", lambda: self.run("reading"))
                if done is not NOT_MINE and done is not None:
                    return done
                if done is None:                         # it was tried, here and now, and failed: said as any failed reading is
                    job, failed = None, self._failed(room.glance())
            else:
                room.kick()
        return {**old, "reading": job is not None, "reading_failed": failed["why"] if failed else None, **self._progress(job)}

    def _known(self, project: str):
        return super()._known(project) or self._behind(project, self.room.glance())

    def last_reading(self, project: str) -> dict | None:
        """(0.160.30) The reading the project's page would open from, whichever copy of the server made it: the reader's, everybody's or this
        person's own, the latest. Until then the list knew only what this copy had in its memory, which begins empty."""
        room = self.room
        try:
            said, found = room.look(), room.copies.behind(self, project) if room.copies is not None else None
        except (app.CannotAnswer, stores.StoreError):
            return None
        report = found[0] if found is not None else None
        if said.get("history") and (report is None or later_of(report, said.get("newest")) is not report):
            room.history.catch_up(said["history"])
        return later_of(later_of(report, room.history.reading), app.kept_reading(self))

    def my_requests(self, project: str) -> dict:
        listed = super().my_requests(project)
        copies, person = self.room.copies if self.room is not None else None, (self.login() or {}).get("id")
        if copies is not None and type(person) is int:
            quietly(lambda: copies.keep_asks(self, project, person, listed))
        return listed

    def last_requests(self, project: str) -> dict | None:
        """(0.160.42) This person's own requests as last listed, to show while GitHub is read (copied.Copies.last_asked)."""
        copies, person = self.room.copies if self.room is not None else None, (self.login() or {}).get("id")
        try:
            return copies.last_asked(self, project, person) if copies is not None and type(person) is int and self._decides() else None
        except (app.CannotAnswer, stores.StoreError):
            return None

    def _behind(self, project: str, said: dict) -> dict | None:
        """The last reading the reader (reader.py) kept, for somebody who may write, where it is switched on. It is for SHOWING, as all that
        is kept is: a press reads GitHub. The reader is started when something came since, or nothing was checked for READER_QUIET, and
        the page is told that a newer reading is being made. None, and the person's own is read as ever: when there is none, when it is from
        before something was decided here or before everybody's newest, and when the reader was started and made no newer one in time."""
        room = self.room
        try:
            found = room.copies.behind(self, project) if room.copies is not None else None
        except stores.StoreError:
            found = None
        if found is None:
            return None
        report, at, start = found
        now, held = room.clock(), self.kept.get((project, "report"))
        usable = report is not None and at >= (said.get("decided") or 0) and all(later_of(report, one) is report for one in (said.get("newest"), held and held[1]))
        good = self._kept_for(project, report)           # (less than it would be for a floor that is not told: something came since it)
        if usable and now - at < (good if good < super()._kept_for(project, report) else READER_QUIET):
            return {**report, "reading": True} if self._for_the_history(said, held) else report
        of, first, last = room.started
        if of != at:
            first, last = now, None
        if last is None or now - last >= READER_WAIT:
            start()
            last = now
        room.started = (at, first, last)
        return {**report, "reading": True} if usable and now - first < READER_WAIT else None

    def begin(self, project: str) -> None:
        """The person's projects are being listed: the reader is started where opening this one would start it (`_behind`), so that it is ready by then."""
        if self.room is not None and not self.room.begun:
            self.room.begun = True
            with contextlib.suppress(app.CannotAnswer, stores.StoreError):
                self._behind(project, self.room.glance())

    def _for_the_history(self, said: dict, held) -> bool:
        """The reader writes nothing in the kept history, which a person's own reading does: one is made behind the page when there has been none
        for a day. -> is somebody's own reading being made?"""
        job, last = (said.get("jobs") or {}).get("reading"), max((said.get("newest") or {"at": 0})["at"], self._wall(held[0]) if held else 0)
        if job is not None:
            self._nudge("reading", job)
        elif self.room.clock() - last >= 86_400 and self._failed(said) is None and self.room.ask("reading", self.session):
            self.room.kick()
        return job is not None

    def _progress(self, job) -> dict:
        """How far the reading that is being made has got, to go in an answer that says one is: {"progress": {…}},
        or {} when there is nothing to say. Only on a copy that leaves its readings for later, where it is
        written (`Progress`); one read of the store.

        It is said only when it is this very job's, written a short while ago, and either everybody's (the
        reading of somebody who may write, which will be everybody's reading) or this person's own: somebody who
        may only look has readings of their own, and how far one has got is theirs alone too. Whoever is asking
        has been let in to this project by the door already (`_report`). What goes out is the stage, as one of
        the words this app uses, and whole numbers: nothing that was merely found in the store is repeated."""
        room = self.room
        if not room.later or not isinstance(job, dict):
            return {}
        try:
            found = room.store.get("progress/" + room.kept_as)
            said = found.value if found is not None else None
            if not isinstance(said, dict) or said.get("job") != job.get("asked") or said.get("by") != job.get("by") or said.get("stage") not in STAGES:
                return {}
            if not (said.get("shared") is True or (self.session is not None and said.get("by") == self.session)):
                return {}
            age = room.clock() - said["at"]
            if not -PROGRESS_EVERY <= age < PROGRESS_STALE:      # written too long ago: whoever was writing it is gone, and a count that no longer moves is said to nobody
                return {}
            whole = lambda n: n if type(n) is int and 0 <= n < 100000 else None      # noqa: E731
            return {"progress": {"stage": said["stage"], "done": whole(said.get("done")), "total": whole(said.get("total")), "age": max(0, int(age)), "stale_after": PROGRESS_STALE}}
        except Exception:  # noqa: BLE001  it is only something to show while waiting
            return {}

    def _later(self, said: dict, old, afresh: bool) -> dict:
        """On a copy that never reads GitHub inside a request (`Room.later`), where app.Projects would read now
        and have the person wait: the first reading of a project, and "Read again". The reading is left as a job,
        and the answer says so: the last reading there is, marked `reading`; or, when there is none at all,
        NotYet, which the page takes as "ask again shortly"."""
        room = self.room
        job, failed = (said.get("jobs") or {}).get("reading"), None if afresh else self._failed(said)
        if job is None and failed is None and not room.ask("reading", self.session):
            raise app.CannotAnswer("The reading could not be asked for just now. Try again in a moment.")
        if failed is None:
            room.kick() if job is None else self._nudge("reading", job)
        if old is None:
            if failed is not None:                       # their first reading failed a moment ago: said as it would have been, and not tried again at once
                raise app.CannotAnswer(failed["why"])
            not_yet = app.NotYet(FIRST)
            not_yet.progress = self._progress(job).get("progress")      # how far it has got, when a copy is at work on it
            raise not_yet
        return {**old, "reading": failed is None, "reading_failed": failed["why"] if failed else None, **(self._progress(job) if failed is None else {})}

    def _honestly(self, report: dict, said: dict, at: float) -> dict:
        """A young reading, as it is handed out. On a copy that leaves its readings for later (`Room.later`) it
        is said when a newer one is being made (somebody pressed "Read again", which app.Projects would have
        read there and then, with them waiting), or could not be made for this person since this one was.

        This is not what the `decided` condition in `_report` is for, and neither does the other's work. That one
        says a copy's own reading from before a decision is no longer young, on every kind of copy. This one is
        about a reading that IS young, while "Read again" has left a newer one to be made: only a copy that
        leaves its readings for later can be in that state at all."""
        if not self.room.later:
            return report
        job, failed = (said.get("jobs") or {}).get("reading"), self._failed(said)
        failed = failed if failed is not None and failed["at"] > at else None
        if job is None and failed is None:
            return report
        if job is not None:
            self._nudge("reading", job)
        return {**report, "reading": job is not None, "reading_failed": failed["why"] if failed else None, **self._progress(job)}

    def _nudge(self, kind: str, job) -> None:
        """A job somebody else's request left is still there. Where a run is asked for and paid for (`Room.later`),
        one more is asked for only when the first plainly never began: the job has waited JOB_START seconds and
        no copy holds its lease. Otherwise every ask the page makes while a reading takes its minute would start
        a run that finds it taken. (On a long-lived copy asking is free: its own thread is told, as before.)"""
        room = self.room
        if not room.later:
            return room.kick()
        try:
            if room.clock() - job["asked"] >= JOB_START and not room.store.leased(f"job/{kind}/{room.kept_as}"):
                room.kick()
        except (stores.StoreError, KeyError, TypeError):
            pass

    def _failed(self, said: dict) -> dict | None:
        """Why this person's last reading failed, when it did so in the last five minutes: it is not tried again sooner."""
        failed = ((said.get("failed") or {}).get("reading") or {}).get(str(self.session))
        return failed if failed is not None and self.room.clock() - failed["at"] < app.KEPT_SECONDS else None

    def run(self, kind: str, job=None):
        """Do one job that was left to be done, as this person, and say in the store how it went. -> the reading
        or the report made, or None when it could not be. `job`: the job as it was left, on a copy that says how
        far a reading has got to those waiting for it (`Progress`)."""
        # Asked under this floor's own name (it is one person's floor for one project): on a listed floor the Room's
        # name follows the record's spelling, which may have changed since this floor was made (app.OnDemand).
        project, room = next(iter(self.tokens), self.room.project), self.room
        if kind == "reading":
            why = report = sort = None
            progress = Progress(room, self.session, self.standing in ("admin", "write"), job) if room.later and isinstance(job, dict) else None
            # A reading left to be done is always a reading of GitHub: one this copy made for this person a moment
            # ago (before somebody decided something, or before they pressed "Read again" on another copy) is not
            # handed out in its place.
            self.kept.pop((project, "report"), None)
            clock = None
            if app.kept.measuring():
                from . import measure                    # (loaded only then)
                clock, self.to_draw = measure.Clock(), None
            try:
                report = self._read(project, progress)
                if clock is not None:
                    took, to_draw, self.to_draw = clock.took(), self.to_draw, None
                    room.measure = lambda: measure.reading(room.say, project, took, self.hubs[project], to_draw() if to_draw is not None else None)
            except app.CannotAnswer as e:
                why, sort = str(e), placed(e)
            except Exception as e:  # noqa: BLE001  a reading left to be done must not take the server down
                why, sort = f"The factory could not work that out ({type(e).__name__}).", placed(e)
            finally:
                if progress is not None:
                    progress.close()
            room.finish("reading", why, by=self.session, **({"sort": sort} if sort else {}))
            return report
        why, report, asked = self._cost_now(project)
        more = {}
        if why is None:
            quietly(lambda: room.history.add_cost(report))
            quietly(room.history.save)
            try:
                more = {"cost": {"at": room.clock(), "tag": room.keep_cost(report), "questions": asked}}
            except Exception as e:  # noqa: BLE001
                why = str(e) if isinstance(e, keep.KeepError) else f"The cost report could not be kept ({type(e).__name__}). Try again."
        room.finish("cost", why, **more)
        return report

    def forget(self, project: str) -> None:
        """As app.Projects.forget, for "Read again"."""
        if "reading" in (self.room.glance().get("jobs") or {}):
            self.joining.add(project)
            return
        with self.lock:
            self.kept = {key: held for key, held in self.kept.items() if key[0] != project}
        self.afresh.add(project)
        if self.room.copies is not None:                 # everything is asked of GitHub again, not only what its lists show to have moved
            quietly(lambda: self.room.alter(lambda said: {**said, "whole_asked": self.room.clock()}))

    def watch(self, project: str) -> None:
        """As app.Projects.watch: something was decided, so the reading everybody shares is out of date, on every
        copy. The reading itself is left as a job by the next ask."""
        if project not in self.hubs:
            raise app.NotFound(project)
        room, wall, mine = self.room, self.room.clock(), [project in self.prompt, False]
        self.prompt.discard(project)

        def watch(said):
            decided = mine[0] or self.session in (said.get("prompt") or {})      # (they may have decided through another copy)
            theirs = dict((said.get("failed") or {}).get("reading") or {})
            failed = theirs.get(str(self.session))
            mine[1] = bool(failed and wall - failed["at"] < 60 and not decided)
            if mine[1]:
                return None                              # their last reading failed a moment ago: not again at once
            if room.later:
                # The page watches for what was decided by asking for a new reading every half minute, for up to
                # twelve. Here each is a run of its own, so they are spaced out: the first at once, as a person
                # who has just decided is owed, and each later one further from the last (WATCH_GAPS). An ask
                # that comes sooner is answered with the reading there is, and nothing is marked out of date.
                watched = {k: v for k, v in (said.get("watched") or {}).items() if wall - v["at"] < app.ASKED_SECONDS}
                # (That they have just decided is in the store, for whichever copy the watch reaches, and is taken
                # out by the first watch. The copy the decision was pressed on remembers it as well: that is not a
                # second decision, and does not begin the spacing again.)
                anew = str(self.session) in (said.get("prompt") or {}) or (mine[0] and str(self.session) not in watched)
                before = None if anew else watched.get(str(self.session))
                if before is not None and wall - before["at"] < WATCH_GAPS[min(before["n"], len(WATCH_GAPS)) - 1]:
                    mine[1] = True
                    return None
                said["watched"] = {**watched, str(self.session): {"n": (before["n"] if before else 0) + 1, "at": wall}}
            theirs.pop(str(self.session), None)          # (somebody who has just decided is owed one reading now, whatever went wrong before)
            said["prompt"] = {k: v for k, v in (said.get("prompt") or {}).items() if k != self.session}
            said["failed"] = {**(said.get("failed") or {}), "reading": theirs}
            said["newest"], said["decided"] = None, wall
            return said
        quietly(lambda: room.alter(watch))
        held = self.kept.get((project, "report"))
        if held and not mine[1]:
            self.kept[(project, "report")] = (float("-inf"), held[1])

    def act(self, project: str, what: str, asked: dict) -> dict:
        """As app.Projects.act, with what was asked already and whose turn it is known to every copy."""
        marks = self.room.asked
        if not isinstance(self.opener, Sending):         # everything this person sends to GitHub from here goes through `Sending`
            self.opener = Sending(self.opener, self.room)
        self.opener.begin()
        marks.mine.unsure = False
        try:
            done = super().act(project, what, asked)
        except decide.NotKnown:
            marks.settle()                               # it may have been done: the mark stays, for everybody
            self._prompted()
            raise
        except decide.Refused as e:
            marks.withdraw()                             # nothing was sent
            if getattr(marks.mine, "unsure", False) and str(e).startswith("This was already asked for from here"):
                # Somebody began sending this and nothing says how it ended (their copy died, or the answer was
                # lost). The words must not say more than is known.
                raise decide.NotKnown("This may already have been asked for from here a few minutes ago: sending it had begun, and it is not known whether it was sent. "
                                      "Look on GitHub before trying again; it can be asked for from here again a quarter of an hour after that.") from None
            raise
        except stores.StoreError:
            marks.withdraw()
            raise decide.Refused("The record of what has been decided here could not be reached, so nothing was sent. Try again in a moment.") from None
        except BaseException:
            marks.settle()                               # it is not known whether it was sent: the mark stays
            raise
        marks.settle()
        self._prompted()
        return done

    def _prompted(self) -> None:
        """This person has just decided something: their next watch reads at once, whichever copy it reaches."""
        room, now = self.room, self.room.clock()
        quietly(lambda: room.alter(lambda said: {**said, "prompt": {**{k: v for k, v in (said.get("prompt") or {}).items() if now - v < app.ASKED_SECONDS}, str(self.session): now}}))

    def what_it_cost(self, project: str) -> dict:
        """As app.Projects.what_it_cost: one report for everybody let in, on every copy, worked out one at a time
        by whichever copy has the chance, and handed out again for an hour."""
        if project not in self.hubs:
            raise app.NotFound(project)
        self._still_let_in(project)
        room = self.room

        def stands():
            said, wall = room.look(), room.clock()
            cost, failed = said.get("cost"), (said.get("failed") or {}).get("cost")
            room.history.catch_up(said.get("history"))   # (the short history of the cost is kept with the history)
            fresh = isinstance(cost, dict) and wall - cost["at"] < app.COST_SECONDS
            return cost if isinstance(cost, dict) else None, fresh, (said.get("jobs") or {}).get("cost"), failed if failed and wall - failed["at"] < 60 else None
        try:
            cost, fresh, job, failed = stands()
            if not fresh and job is None and failed is None and not room.ask("cost", self.session):
                raise stores.Unreachable("")
            if not fresh and failed is None:
                room.kick() if job is None else self._nudge("cost", job)
                if not room.later:                       # (a copy that leaves its work for later answers `working` at once: the page asks again)
                    room.wait_for("cost", app.COST_WAIT)
                cost, fresh, job, failed = stands()
        except stores.StoreError:
            raise app.CannotAnswer("The cost could not be asked for just now. Try again in a moment.") from None
        report = room.cost_report(cost["tag"]) if cost else None
        if cost and report is None and job is None:      # the report that was kept cannot be read back: the next ask works it out again
            quietly(lambda: room.alter(lambda said: {**said, "cost": None} if said.get("cost") == cost else None))
        failed = None if job is not None or failed is None else failed["why"]
        if report is None and failed:
            raise app.CannotAnswer(failed)
        return {"report": report, "age_seconds": max(0, int(room.clock() - cost["at"])) if report is not None else None, "kept_seconds": app.COST_SECONDS,
                "working": job is not None, "failed": None if report is not None and fresh else failed, "questions": cost.get("questions") if report is not None else None,
                "history": room.history.cost_history()}
