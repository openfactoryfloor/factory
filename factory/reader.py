"""THE READER: a small function of its own that reads one project on GitHub while nobody is looking, so that the floor can
be up to date when somebody opens it (docs/READER.md). It serves nobody and nothing on the internet reaches it.

IT KEEPS WHAT IT READS, and no floor shows it yet. Asked for a project, it reads it as a page does and keeps the reading, and GitHub's answers
it was made from, in the floor's table of stored copies, by one way only (copied.Readings) and under names of its own. A reading that
lacks any answer is not kept. NOTHING IS DECIDED FROM IT, and the reader cannot write to GitHub.

    handler(event, context)     what Lambda will call: factory.reader.handler. Exactly {"read": NUMBER}, GitHub's number for
                                the project, and nothing else is taken from whoever started it. -> {"reader": a word of SAID}
    Reader(pass_for, readings)  the same, for whoever hands it a way to get a pass (below) and somewhere to keep: it knows nothing of AWS

ONE READING AT A TIME for a project, and one begins PACE seconds after the last at the soonest. Who asks meanwhile is told "busy", and the
one whose turn it is reads once more.

IT FORGETS when the office says "not installed" or "suspended", which is GitHub's word: what it kept, and the floor's own copy. At "not
listed", which is our own list's, only what it kept. At any other no it deletes nothing.

WHERE A PASS COMES FROM is the one thing it is handed: something called with the project's number, that gives a Pass or
raises NoPass. Here that is `Office`: a function beside an account service, which holds the GitHub App's key, decides by itself
whether this project may be read, and hands out a pass for that ONE repository that can only read, for an hour at most.

A PASS STAYS IN MEMORY: in `Passes`, for PASS_SECONDS at most, and in `Way`. Never logged, kept, answered or put in an
error. What asks the questions holds only the word STAND_IN.

THE ONLY QUESTIONS are QUESTIONS, by their shape: those a page's reading asks. Of files, the factory file and the lessons file at
their fixed paths, and never another. Of branches, the one the factory file names, and of the factory file at a commit, that branch's tip
(`Hub._may`). Never an archive, a run's log, or git's own addresses. Every one is a GET of
https://api.github.com about that one repository, with no body, and no redirect is followed (`Way`). There is no way here to
write to GitHub, and none to ask in GraphQL.

A QUESTION THAT IS NOT ON THE LIST is never sent, and the log says its shape (`shape`). The reading goes on, so as to say all that the list
lacks, and is not kept.

IT STOPS at half of what GitHub allows the installation in an hour, for the builder and the merger share it: by the lowest figure GitHub has
given in that hour or by this copy's own count, whichever leaves less (`Hour`); after SECONDS in all; and at any "no" from the office.

THE LOG has numbers and fixed words, each line with the project's number: never a name, a title, a login, a path, an address or a
token. Of an error, its kind, by our own word for it."""
from __future__ import annotations

import collections
import contextlib
import datetime
import hashlib
import io
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config, copied, keep, kept, review_gate, served, signin, status, wake

JSON, RAW = "application/vnd.github+json", "application/vnd.github.raw+json"
GITHUB, STAND_IN = "api.github.com", "the-reader-holds-no-pass"
LESSONS = "docs/LESSONS.md"
SECONDS, REQUEST_SECONDS = 120.0, 20.0                    # all of it, under the function's own limit; and one question
TURN = SECONDS + 2 * REQUEST_SECONDS                     # how long a turn is held, should this copy die in it
SETTLE, PACE = 2.0, 15.0                                 # waited before GitHub is asked, as its answers can run behind its messages; and from one reading's beginning to the next one's
LEFT = 30.0                                              # with less time than this left, another reading is not begun
PASS_SECONDS = 50 * 60                                   # a pass is used again for this long at most; GitHub gives it for an hour
OFFICE_SECONDS, LARGEST = 9.0, 16 * 1024                 # what the office is waited for, and the bytes of its answer
DONE, BUSY, REFUSED, NO_PASS, STOPPED = "done", "busy", "refused", "no pass", "stopped"
SAID = (DONE, BUSY, REFUSED, NO_PASS, STOPPED)
# What the office may say in place of a pass. At GONE, which is GitHub's word, all that is kept of the project goes; at UNLISTED, which is our own list's, only what the reader kept.
GONE, UNLISTED = ("not installed", "suspended"), "not listed"
NOES = (*GONE, UNLISTED, "too many", "unavailable", "refused")
PASS = re.compile(r"ghs_[A-Za-z0-9_.\-]{16,4092}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/(?!\.{1,2}\Z)[A-Za-z0-9_.-]{1,100}")
FUNCTION = re.compile(r"[A-Za-z0-9_-]{3,58}-reads")

_N, _SHA, _PAGE, _V = r"[1-9][0-9]{0,18}", r"[0-9a-f]{40}", r"(?:&page=[1-9][0-9]?)?", r"[A-Za-z0-9_.:%-]{1,300}"
_SIZE = r"per_page=[1-9][0-9]{0,2}"
_LOGIN = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})(?:%5Bbot%5D)?"
_BRANCH = r"(?!.*\.\.)[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}"      # one plain part: no `/` (which is asked as `%2F`), no `..`, and nothing under the branch
# WHAT IT MAY ASK, and nothing else, each with our own word for it: what a page's reading asks (status.gather), and the question
# about one author. A new one is a reviewed change here and in tests/test_reader.py.
QUESTIONS = tuple((word, re.compile(shape)) for word, shape in (
    ("factory file", r"contents/factory\.yml"),
    ("lessons file", r"contents/docs/LESSONS\.md"),
    ("lessons changed", rf"commits\?path=docs/LESSONS\.md&{_SIZE}"),
    ("changes", rf"pulls\?state=(?:open|closed|all)&sort=(?:created|updated)&direction=desc&{_SIZE}{_PAGE}"),
    ("change", rf"pulls/{_N}"),
    ("change commits", rf"pulls/{_N}/commits\?{_SIZE}{_PAGE}"),
    ("requests", rf"issues\?state=(?:open|closed)(?:&labels={_V}&since={_V})?&{_SIZE}{_PAGE}"),
    ("request", rf"issues/{_N}"),
    ("comments", rf"issues/{_N}/comments\?{_SIZE}{_PAGE}"),
    ("request events", rf"issues/{_N}/events\?{_SIZE}{_PAGE}"),
    ("comment", rf"issues/comments/{_N}"),
    ("statuses", rf"commits/{_SHA}/statuses\?{_SIZE}{_PAGE}"),
    ("checks", rf"commits/{_SHA}/check-runs\?filter=latest&{_SIZE}{_PAGE}"),
    ("notices", rf"check-runs/{_N}/annotations\?{_SIZE}"),
    ("runs", rf"actions/runs\?created={_V}&{_SIZE}{_PAGE}"),
    ("workflow runs", rf"actions/workflows/[A-Za-z0-9_-][A-Za-z0-9_.-]{{0,99}}\.ya?ml/runs\?(?:(?:branch|status)={_V}&)?{_SIZE}{_PAGE}"),
    ("jobs", rf"actions/runs/{_N}/jobs\?{_SIZE}(?:&filter=all)?"),
    ("compared", rf"compare/{_SHA}\.\.\.{_SHA}"),
    ("commit", rf"commits/{_SHA}"),
    ("author access", rf"collaborators/{_LOGIN}/permission"),
    # How a batch stands (waiting.report). The first two are held further by `Hub._may`: to the one branch, and to the commit at its tip.
    ("batch branch", rf"branches/{_BRANCH}"),
    ("batch factory file", rf"contents/factory\.yml\?ref={_SHA}"),
    ("requests by one account", rf"issues\?state=open&creator={_LOGIN}&{_SIZE}{_PAGE}"),
))
AS_WRITTEN = ("factory file", "batch factory file")      # the questions that may be asked for as the file is written


def question(path, accept: str = JSON) -> str | None:
    """Our word for a question on the list, or None for one that is not. Only the factory file is asked for as it is written.
    This looks at the shape alone: what a shape cannot say is held by `Hub._may`."""
    if not isinstance(path, str) or accept not in (JSON, RAW):
        return None
    word = next((word for word, shape in QUESTIONS if shape.fullmatch(path)), None)
    return word if accept == JSON or word in AS_WRITTEN else None


# The names a question's parameters have on GitHub, as far as this knows them. Any other is `*`.
PARAMETERS = frozenset(("branch", "created", "creator", "direction", "event", "filter", "head", "labels", "page", "path", "per_page", "ref", "sha", "since", "sort", "state", "status"))
SHAPES = 12                                              # shapes said of one reading, the commonest first; and then how many more there were


def shape(path, accept: str = JSON) -> str:
    """What a question looks like, for the log: GitHub's own words, `N` for a number, `SHA` for a commit's id and `*` for anything else
    (kept.path_kind), with the names of its parameters and none of their values. Nothing of the project's is in it."""
    if not isinstance(path, str):
        return "*"
    names = [name if name in PARAMETERS else "*" for name in (one.partition("=")[0] for one in path.partition("?")[2].split("&") if one)]
    return kept.path_kind(path) + ("?" + "&".join(names[:SHAPES]) if names else "") + ("" if accept == JSON else " as written" if accept == RAW else " in another form")


class NoPass(Exception):
    """No pass. The message is one of NOES."""


class Stop(Exception):
    """The reading goes no further. The message is a fixed word of ours."""


class Unlisted(review_gate.HTTPError, Stop):
    """A question that is not on the list: it was not sent. The reading goes on, and is not kept."""

    def __init__(self):
        super().__init__("", 404, "not on the list", {}, io.BytesIO(b""))


class NotAsked(ValueError):
    """GraphQL, which there is none of here: whoever wanted it goes on without, as where it cannot be had."""


class Pass(collections.namedtuple("Pass", "token until name")):
    """A pass, when it ends (seconds since 1970), and the repository it is for. It is never shown."""

    def __repr__(self) -> str:
        return "<a pass>"
    __str__ = __repr__


# ── where a pass comes from ───────────────────────────────────────────────────────────────────────────────────────
class Office:
    """The read office: one signed call of one function, which waits for its answer (the Lambda API Reference: Invoke, invocation
    type RequestResponse). The reader's role has leave for that one function.

        POST https://lambda.REGION.amazonaws.com/2015-03-31/functions/FUNCTION/invocations        {"read": NUMBER}"""

    def __init__(self, function: str, region: str, access=keep.container_access, opener=signin.straight, wall=time.time):
        if not FUNCTION.fullmatch(function or "") or not keep.REGION.fullmatch(region or ""):
            raise ValueError("FACTORY_READ_OFFICE")
        self.function, self.region, self.access, self.opener, self.wall = function, region, keep.Access(access), opener, wall

    def __repr__(self) -> str:
        return "<the read office>"

    def __call__(self, number: int) -> Pass:
        try:
            said = self._ask(number)
        except Exception:  # noqa: BLE001  nothing of it is repeated: what was answered may be in it
            raise NoPass("unavailable") from None
        word = said.get("read") if type(said) is dict else None
        if word != "given":
            raise NoPass(word if type(word) is str and word in NOES and set(said) == {"read"} else "unavailable")
        token, until, name = said.get("token"), said.get("expires"), said.get("name")
        if (set(said) != {"read", "token", "expires", "name"} or type(token) is not str or not PASS.fullmatch(token) or type(name) is not str or not NAME.fullmatch(name)
                or type(until) is not int or not self.wall() < until <= self.wall() + 3660):
            raise NoPass("unavailable")
        return Pass(token, until, name)

    def _ask(self, number: int):
        sent = json.dumps({"read": number}).encode()
        host, path = f"lambda.{self.region}.amazonaws.com", f"/2015-03-31/functions/{self.function}/invocations"
        headers = keep.sign("POST", host, path, {"content-type": "application/json", "x-amz-invocation-type": "RequestResponse"}, hashlib.sha256(sent).hexdigest(),
                            self.region, self.access(), self.access.clock(), service="lambda")
        with self.opener(urllib.request.Request(f"https://{host}{path}", data=sent, method="POST", headers=headers), timeout=OFFICE_SECONDS) as resp:
            if getattr(resp, "status", None) != 200 or resp.headers.get("X-Amz-Function-Error"):
                raise OSError("no answer")               # (a failure's description is never read)
            body = resp.read(LARGEST + 1)
        if len(body) > LARGEST:
            raise OSError("too large")
        return json.loads(body)


class Passes:
    """The passes in hand, each used again for PASS_SECONDS at most and never in its last minutes: GitHub's free "not modified" ends with the pass."""

    def __init__(self, pass_for, wall=time.time):
        self.pass_for, self.wall, self.held = pass_for, wall, {}

    def __repr__(self) -> str:
        return "<the passes>"

    def has(self, number: int) -> bool:
        return number in self.held and self.wall() < self.held[number][1]

    def __call__(self, number: int) -> Pass:
        if not self.has(number):
            self.drop(number)
            began, given = self.wall(), self.pass_for(number)
            self.held[number] = (given, min(began + PASS_SECONDS, given.until - 2 * SECONDS))
        return self.held[number][0]

    def drop(self, number: int) -> None:
        self.held.pop(number, None)


class Hour:
    """One account's allowance in GitHub's hour now, as this copy knows it: GitHub's lowest figure, and how many questions it charged us for."""

    def __init__(self, wall=time.time):
        self.wall, self.resets, self.limit, self.lowest, self.ours, self.lock = wall, 0, 0, 0, 0, threading.Lock()

    def note(self, said: dict | None, charged: bool) -> None:
        with self.lock:
            if said and said["resets"] > self.resets + 60:      # another hour than the one counted
                self.resets, self.limit, self.lowest, self.ours = said["resets"], said["limit"], said["remaining"], 0
            if said and abs(said["resets"] - self.resets) <= 60:
                self.lowest = min(self.lowest, said["remaining"])
            self.ours += charged

    def half(self) -> bool:
        return self.wall() < self.resets and min(self.lowest, self.limit - self.ours) * 2 <= self.limit


# ── the one way to GitHub ─────────────────────────────────────────────────────────────────────────────────────────
class Straight(kept.Keepalive):
    """Connections kept open, as for a page's reading, and no redirect ever followed."""

    @staticmethod
    def otherwise(req, timeout: float):
        return signin.straight(req, timeout=timeout)

    def _connection(self, scheme: str, host: str, timeout: float, fresh: bool = False):
        conn = super()._connection(scheme, host, timeout, fresh)
        if getattr(conn, "sock", None) is None:
            try:
                conn.connect()
            except OSError as e:
                raise urllib.error.URLError(e) from e
        return conn


class Way:
    """The reader's only way to GitHub, and the only thing that holds a pass. What it is handed carries STAND_IN; the pass is put on here,
    on a request made afresh, and only when it is a question on the list about that one repository."""

    def __init__(self, given: Pass, until: float, clock, inner=None):
        self._pass, self.until, self.clock, self.inner = given, until, clock, inner if inner is not None else Straight()

    def __repr__(self) -> str:
        return "<the reader's way to GitHub>"

    def __call__(self, req, timeout: float = REQUEST_SECONDS):
        at, about = urllib.parse.urlsplit(req.full_url), f"/repos/{self._pass.name}/"
        path = at.path[len(about):] + ("?" + at.query if at.query else "")
        if (req.get_method() != "GET" or req.data is not None or (at.scheme, at.netloc, at.fragment) != ("https", GITHUB, "") or not at.path.startswith(about)
                or question(path, req.get_header("Accept")) is None or req.get_header("Authorization") != "Bearer " + STAND_IN):
            raise Stop("not on the list")
        left = self.until - self.clock()
        if left <= 0:
            raise Stop("time")
        headers = {"Accept": req.get_header("Accept"), "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "factory-reader", "Authorization": "Bearer " + self._pass.token}
        if req.get_header("If-none-match"):
            headers["If-None-Match"] = req.get_header("If-none-match")
        return self.inner(urllib.request.Request(req.full_url, method="GET", headers=headers), timeout=min(timeout, REQUEST_SECONDS, left))


def _absent(self):
    raise AttributeError("the reader has none")


class Hub(kept.KeptHub):
    """GitHub about one project, for the reader. What asks in any way but a question on the list is not there. `told`: of each kind of
    question, [asked, charged, free, failed, seconds, characters]."""

    redirected = job_log = request_once = set_status = raw_file = property(_absent)

    def __init__(self, name: str, way: Way, hour: Hour | None = None, number: int | None = None):
        super().__init__(name, STAND_IN, kept.Store(), opener=way, sleep=lambda seconds: time.sleep(max(0.0, min(seconds, way.until - way.clock()))))
        self.kinds = self.spent = None                   # (this counts for itself, by words of its own)
        self.told, self.unlisted, self.graphqls, self.ended = {}, collections.Counter(), 0, None
        self.hour, self.number, self.of = hour or Hour(), number, None
        self.lost, self.figures = 0, []                  # answers that could not be had; and what GitHub said was left
        self.branch, self.tips = None, frozenset()       # the one branch the project's own factory file names, and the commits GitHub said are at its tip, in this reading

    def _may(self, word: str | None, path: str) -> bool:
        """What the shape of a question cannot say: of branches, the one the factory file names, as read in this very reading; of the
        factory file at a commit, one that GitHub has named in this very reading as that branch's tip. Never a change's own head."""
        if word == "batch branch":
            return self.branch is not None and path == "branches/" + self.branch
        if word == "batch factory file":
            return path.rpartition("=")[2] in self.tips
        return word is not None

    def _tip(self, said: bytes) -> None:
        with contextlib.suppress(ValueError, AttributeError):
            sha = (json.loads(said).get("commit") or {}).get("sha")
            if isinstance(sha, str) and re.fullmatch(_SHA, sha):
                self.tips |= {sha}

    def _note(self, headers, free: bool, path: str = "") -> None:
        super()._note(headers, free, path)
        self.hour.note(self.allowance, not free)
        if self.allowance:
            self.figures.append(self.allowance["remaining"])

    def half(self) -> bool:
        return self.hour.half()

    def missing(self) -> bool:
        """Is there anything the reading wanted and did not get? (GitHub's "not there" is an answer.)"""
        return bool(self.lost or self.graphqls or self.unlisted)

    def _whose(self, said: bytes) -> None:
        """The project's name and whether it is public (served.public, as the floor's door says it), in GitHub's own words, from a list that carries them; and that it is the project asked for."""
        rows = json.loads(said)
        rows = rows.get("workflow_runs") if isinstance(rows, dict) else rows
        row = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
        found = row.get("repository") or (row.get("base") or {}).get("repo") or {}
        if type(found.get("private")) is not bool:
            return
        if found.get("id") != self.number or str(found.get("full_name")).lower() != self.repo.lower():
            raise Stop("another project")
        self.of = [self.repo.lower(), served.public(found)]

    def graphql(self, query: str, variables: dict) -> dict:
        with self.tally:
            self.graphqls += 1
        raise NotAsked("the reader has none")

    def _request(self, method: str, path: str, body: dict | None = None, accept: str = JSON) -> bytes:
        if method != "GET" or body is not None:
            raise Stop("not a question")
        return self.conditional(path, accept)[0]

    def conditional(self, path: str, accept: str = JSON) -> tuple:
        word = question(path, accept)
        if not self._may(word, path):
            with self.tally:
                self.unlisted[shape(path, accept)] += 1
            raise Unlisted()
        if self.half():
            self.ended = "half the allowance"
            raise Stop(self.ended)
        began, found = time.perf_counter(), None
        try:
            found = self._conditional(path, accept)
            if word == "batch branch":
                self._tip(found[0])
            if self.number is not None and self.of is None and found[1] and word in ("changes", "runs", "workflow runs"):
                self._whose(found[0])
            return found
        except Stop as e:
            self.ended = str(e)
            raise
        except Exception as e:
            self.hour.note(None, True)
            if getattr(e, "code", None) != 404:
                with self.tally:
                    self.lost += 1
            raise
        finally:
            took = time.perf_counter() - began
            with self.tally:
                held = self.told.setdefault(word, [0, 0, 0, 0, 0.0, 0])
                held[0], held[1 if found and found[1] else 2 if found else 3] = held[0] + 1, held[1 if found and found[1] else 2 if found else 3] + 1
                held[4], held[5] = held[4] + took, held[5] + (len(found[0]) if found and found[1] else 0)


# ── the readings ──────────────────────────────────────────────────────────────────────────────────────────────────
def _why(e: BaseException) -> str:
    """Our own word for what went wrong: never any of its."""
    if isinstance(e, Stop):
        return "not on the list" if isinstance(e, Unlisted) else str(e)
    if isinstance(e, urllib.error.HTTPError):
        return f"github said {e.code}" if type(e.code) is int else "github"
    return ("github not reached" if isinstance(e, (urllib.error.URLError, TimeoutError, OSError)) else "factory file" if isinstance(e, config.ConfigError) else
            "half the allowance" if isinstance(e, kept.LowAllowance) else "the table" if isinstance(e, copied.stores.StoreError) else "a fault")


class Reader:
    """`pass_for`: where a pass comes from. `readings`: where it keeps (copied.Readings). `on(number)`: is it switched on (wake.py)? `inner`: how a question is sent, for the tests.
    Between two calls it holds the passes in hand and how much of each account's hour is used, in memory alone."""

    def __init__(self, pass_for, readings, on, say=None, inner=None, wall=time.time, clock=time.monotonic, sleep=lambda seconds: time.sleep(seconds)):
        self.on, self.passes, self.readings, self.inner, self.wall, self.clock, self.sleep, self.hours = on, Passes(pass_for, wall), readings, inner, wall, clock, sleep, {}
        out = sys.stderr
        self.say = say or (lambda line: print(line, file=out, flush=True))

    def __call__(self, number: int) -> str:
        """Nothing that what it calls may print gets to the log: those words are not ours."""
        nowhere = io.StringIO()
        with contextlib.redirect_stdout(nowhere), contextlib.redirect_stderr(nowhere):
            return self._turn(number)

    def _turn(self, number: int) -> str:
        until, say, me = self.clock() + SECONDS, lambda text: self.say(f"Reader {number}: {text}."), secrets.token_hex(8)
        try:
            if not self.readings.take_turn(number, me, TURN):
                say("busy")
                return BUSY
            try:
                while True:
                    began = self.clock()
                    self.sleep(SETTLE)
                    self.readings.asked_again(number)        # (whatever was asked until now, this reading answers)
                    self._kept(number, until, say)
                    self.sleep(max(0.0, min(began + PACE, until) - self.clock()))
                    if until - self.clock() < LEFT or not self.readings.asked_again(number):
                        return DONE
            finally:
                self.readings.end_turn(number, me)
        except NoPass as e:
            say(f"no pass, {e}")
            return NO_PASS
        except Exception as e:  # noqa: BLE001  nothing of it is repeated but our word for its kind
            say(f"stopped, {_why(e)}")
            return STOPPED

    def _kept(self, number: int, until: float, say) -> None:
        """One reading, kept. With a pass from before that GitHub no longer takes, another is asked for, once: the office then says why, if it is a no."""
        if not self.on(number):
            self.passes.drop(number)
            raise Stop("switched off")
        for again in (self.passes.has(number), False):
            try:
                given = self.passes(number)
            except NoPass as e:
                if str(e) in (*GONE, UNLISTED):
                    self.readings.forget(number, floors_too=str(e) in GONE)
                    say("forgotten")
                raise
            try:
                return self._read(number, given, until, say)
            except urllib.error.HTTPError as e:
                self.passes.drop(number)
                if not again or e.code not in (401, 403, 404):
                    raise

    def _read(self, number: int, given: Pass, until: float, say) -> None:
        """As a page's reading is made (shared.Projects._through_the_copy): what GitHub's lists show to have moved is asked, and everything when that is due."""
        way = Way(given, until, self.clock, self.inner() if self.inner is not None else None)
        hub = Hub(given.name, way, self.hours.setdefault(given.name.partition("/")[0].lower(), Hour(self.wall)), number)
        began, cpu, now, looked, ended, what = time.perf_counter(), time.process_time(), self.wall(), None, "cut short", "first"
        try:
            cfg = config.parse(hub._request("GET", f"contents/{config.FILE}", accept=RAW).decode("utf-8", "replace"))
            hub.branch = _branch(cfg)
            held, of, whole, at = self.readings.copy(number, given.name)
            reading, part = copied.Reading(hub, held), bool(held) and copied.due(now, whole, at)[0]
            if part:
                what = "as a page does"
                reading.look(now)
            else:
                reading.look_whole()
            looked = time.perf_counter() - began
            before = self.readings.reading(number, of) if of is not None else None
            report = status.gather(reading, cfg, 7, now=datetime.datetime.fromtimestamp(now, datetime.timezone.utc), keep_events=True, remembered=_settled(before))
            if hub.ended:                                # a part of a reading may go on without an answer: the whole may not
                raise Stop(hub.ended)
            if hub.missing():
                raise Stop("an answer is missing")
            of = hub.of or of
            if of is None:
                raise Stop("whose it is was not said")
            if not self.readings.keep(number, of, report, reading.next_copy(), whole if part else now, now):
                raise Stop("not kept")
            ended = "whole"
        finally:
            asked, charged, free, failed, seconds, size = (sum(one[n] for one in hub.told.values()) for n in range(6))
            say(f"reading {what}: {ended}, {time.perf_counter() - began:.2f} s, processor {time.process_time() - cpu:.2f} s, {looked or 0:.2f} s to what was held")
            say(f"questions {what}: {asked} asked, {charged} charged, {free} free, {failed} failed, {seconds:.2f} s added up, {size} characters, "
                f"{sum(hub.unlisted.values())} not on the list, {hub.graphqls} wanted graphql")
            for form, times in hub.unlisted.most_common(SHAPES):
                say(f"not on the list {what}: {times} of {form}")
            if len(hub.unlisted) > SHAPES:
                say(f"not on the list {what}: and {len(hub.unlisted) - SHAPES} more shapes")
            for left in (max, min) if hub.figures else ():      # GitHub's own figures; ours is what was charged, above
                say(f"allowance {what}: {left(hub.figures)} of {hub.hour.limit} left")


def _branch(cfg: dict) -> str:
    """The branch the releases come from, as waiting.report takes it from the factory file."""
    named = (cfg.get("raw") or {}).get("branch")
    return named if isinstance(named, str) and named else "main"


def _settled(report: dict | None) -> dict:
    """What a reading remembers of the changes that have ended, from the last one (as app.Projects._settled)."""
    if report is None:
        return {}
    return {"rules": report.get("rules"), **{one["number"]: (one["updated"], one["events"], report["as_of"], one.get("commit_authors")) for one in [*report["accepted"], *report["closed"]]
                                             if one.get("updated") and isinstance(one.get("events"), list)}}


def asked(event) -> int | None:
    """The project's number in exactly {"read": NUMBER}, or None."""
    number = event.get("read") if type(event) is dict and set(event) == {"read"} else None
    return number if type(number) is int and 0 < number < 10 ** 19 else None


READY: dict = {}                                         # the one reader of this copy of the function, by its settings: what it holds in memory stays while the copy does


def handler(event, context=None) -> dict:
    """What Lambda will call. Nothing gets out of here as an error, which Lambda would write down whole."""
    try:
        number = asked(event)
        if number is None:
            print("Reader: refused.", file=sys.stderr, flush=True)
            return {"reader": REFUSED}
        named = tuple(os.environ.get(name, "") for name in ("FACTORY_READ_OFFICE", "AWS_REGION", "FACTORY_COPY", "FACTORY_HOSTED", "FACTORY_GITHUB_NEWS"))
        try:
            if named not in READY:
                readings = copied.Readings.at(os.environ)
                READY[named] = Reader(Office(*named[:2]), readings, wake.switch(os.environ, readings.store.space))
        except ValueError:
            print("Reader: stopped, its settings.", file=sys.stderr, flush=True)
            return {"reader": STOPPED}
        return {"reader": READY[named](number)}
    except Exception:  # noqa: BLE001
        return {"reader": STOPPED}
