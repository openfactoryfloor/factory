"""Asking GitHub without paying twice: what it said last time is kept, and it is asked only whether that changed.

GitHub gives each login an hourly allowance of requests (5,000), shared by everything that login does. The status
report and the app read a great deal: several hundred requests for one reading of a busy project. Read again a few
times, by a few people, and the allowance is gone, and with it everything else that login does on GitHub.

GitHub's own answer to this is the conditional request. Every answer carries a tag (`ETag`). Send the tag back with
the next request for the same thing (`If-None-Match`) and GitHub answers "not modified" when nothing changed, with
no body, and DOES NOT COUNT IT against the allowance. So:

    KeptHub     a GitHub that keeps each answer with its tag, sends the tag next time, and hands out what it kept
                when GitHub says nothing changed. A reading of a project where little has changed costs little.
    Store       where the answers are kept: one file for each project, in the person's own cache directory, readable
                by them alone. It survives a restart, so the first reading after one is cheap too.
    the floor   when the allowance is nearly used, KeptHub will not spend the rest. It still asks "has this
                changed?", which is free when it has not, and refuses to ask anything it has no kept answer for.

WHAT IS KEPT is what GitHub said about the project: pull requests, comments, statuses, the factory file. For a private
repository that is private text, on this machine, in a file only its owner can read. The token is never kept.
"""
from __future__ import annotations

import http.client
import io
import json
import os
import pathlib
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import review_gate

FLOOR = 0.1                      # the part of the hourly allowance this will not spend
MAX_BODY = 2_000_000             # an answer larger than this is not kept (bytes)
MAX_KEPT = 6000                  # answers kept for one project; the least lately used go first
FORMAT = 1


class LowAllowance(Exception):
    """The login's hourly allowance is nearly used, and this would spend more of it. The message is safe to show."""


def cache_dir(environ=os.environ) -> pathlib.Path:
    base = environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return pathlib.Path(base) / "factory"


def sweep(path: pathlib.Path, older: float = 3600.0) -> None:
    """Remove temporary files a run of the app left beside `path` when it was stopped in the middle of saving."""
    try:
        for stale in path.parent.glob(path.stem + ".*.tmp"):
            if time.time() - stale.stat().st_mtime > older:
                stale.unlink()
    except OSError:
        pass


class Store:
    """Answers kept for one project: {key: [tag, body, when last used]}. Kept in memory, and in one file when a
    path is given. A file that cannot be read is treated as empty: it is a cache, and losing it loses nothing."""

    def __init__(self, path: pathlib.Path | None = None):
        self.path, self.lock, self.kept, self.dirty = path, threading.Lock(), {}, False
        if path is not None:
            sweep(path)
            try:
                found = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(found, dict) and found.get("format") == FORMAT and isinstance(found.get("kept"), dict):
                    self.kept = {k: v for k, v in found["kept"].items() if isinstance(v, list) and len(v) == 3}
            except (OSError, ValueError):
                self.kept = {}

    def get(self, key: str):
        with self.lock:
            held = self.kept.get(key)
            if held:
                held[2] = int(time.time())
            return (held[0], held[1]) if held else None

    def put(self, key: str, tag: str, body: str) -> None:
        with self.lock:
            self.kept[key] = [tag, body, int(time.time())]
            self.dirty = True
            if len(self.kept) > MAX_KEPT:
                for old in sorted(self.kept, key=lambda k: self.kept[k][2])[:len(self.kept) - MAX_KEPT]:
                    del self.kept[old]

    def save(self) -> None:
        """Write the file, whole, readable by its owner alone. A failure to write is not a failure of the reading."""
        if self.path is None or not self.dirty:
            return
        with self.lock:
            text, self.dirty = json.dumps({"format": FORMAT, "kept": self.kept}), False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = self.path.with_suffix(f".{os.getpid()}.tmp")      # two copies of the app on one project each write their own
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, self.path)
        except OSError:
            pass


def store_for(project: str, environ=os.environ) -> Store:
    # A repository named "x.history" must not land on the file that keeps the history of "x" (history.py).
    return Store(cache_dir(environ) / (project.replace("/", "__") + ("_" if project.endswith(".history") else "") + ".json"))


class _Answer:
    """What an opener hands back: the body and the headers, usable in a `with`."""

    def __init__(self, body: bytes, headers):
        self.body, self.headers = body, headers

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self) -> bytes:
        return self.body


THAWS = [0]                      # how many times this process has been told it may have been frozen (`thawed`)


def thawed() -> None:
    """The process may have been frozen since it last ran, for minutes or hours (AWS Lambda freezes a copy between
    requests: on_lambda.py says so before each one). A connection that was open across that may be dead without
    this end knowing, and a question sent down a dead one can hang for its whole timeout. So no connection made
    before now is used again: each `Keepalive` opens a new one the next time it is asked."""
    THAWS[0] += 1


class Keepalive:
    """An opener that keeps its connection to the host open between requests, one for each thread.

    A reading is a few hundred small questions of one host. Asked the ordinary way, each opens a connection of
    its own, and most of a question's time goes on that. Here a thread asks all its questions down one connection.
    It behaves as `urllib.request.urlopen` does for what KeptHub needs: the body and headers of a good answer, and
    `urllib.error.HTTPError` for anything else (including "not modified"). For reading only (GET): a question
    whose connection has gone stale is asked once more on a new one, which is safe only for a question that
    changes nothing. A redirect, or anything else unusual, is handed to `urlopen`."""

    def __init__(self):
        self.local = threading.local()

    def _connection(self, scheme: str, host: str, timeout: float, fresh: bool = False):
        held = getattr(self.local, "held", None)
        if held is None:
            held = self.local.held = {}
        if getattr(self.local, "thaws", THAWS[0]) != THAWS[0]:      # opened before a freeze (`thawed`): none is used again
            self.close()
            held = self.local.held
        self.local.thaws = THAWS[0]
        if fresh and (scheme, host) in held:
            try:
                held.pop((scheme, host)).close()
            except OSError:
                pass
        if (scheme, host) not in held:
            held[(scheme, host)] = (http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection)(host, timeout=timeout)
        conn = held[(scheme, host)]
        if getattr(conn, "timeout", timeout) != timeout:      # a connection kept from an earlier question waits only as long as THIS one may (reach.py's budget)
            conn.timeout = timeout
            if getattr(conn, "sock", None) is not None:
                conn.sock.settimeout(timeout)
        return conn

    def close(self) -> None:
        """Close this thread's connections."""
        for conn in (getattr(self.local, "held", None) or {}).values():
            try:
                conn.close()
            except OSError:
                pass
        self.local.held = {}

    def __call__(self, req, timeout: float = 60):
        url = urllib.parse.urlsplit(req.full_url)
        # Anything but a plain read, and any machine that reaches the network through a proxy (which `urlopen`
        # knows how to use and this does not), goes the ordinary way.
        if req.get_method() != "GET" or url.scheme not in ("http", "https") or (urllib.request.getproxies().get(url.scheme) and not urllib.request.proxy_bypass(url.hostname or "")):
            return urllib.request.urlopen(req, timeout=timeout)
        path = (url.path or "/") + ("?" + url.query if url.query else "")
        for attempt in (1, 2):
            conn = self._connection(url.scheme, url.netloc, timeout, fresh=attempt == 2)
            try:
                conn.request("GET", path, headers=dict(req.header_items()))
                resp = conn.getresponse()
                body = resp.read()
                break
            except (http.client.HTTPException, OSError) as e:
                # A kept connection the host has since closed is worth one more try on a new one. A new connection
                # that fails too, or a host that is simply slow, is not: the caller has its own patience.
                if attempt == 2 or isinstance(e, TimeoutError):
                    self._connection(url.scheme, url.netloc, timeout, fresh=True).close()
                    raise urllib.error.URLError(e) from e
        if resp.status in (301, 302, 303, 307, 308):
            try:
                return urllib.request.urlopen(req, timeout=timeout)
            except urllib.error.HTTPError as e:
                raise review_gate.quiet(e) from None
        if resp.status >= 400 or resp.status == 304:
            raise review_gate.HTTPError(req.full_url, resp.status, resp.reason, resp.headers, io.BytesIO(body))     # (nothing left open)
        return _Answer(body, resp.headers)


# (0.143.0) WHAT A READING IS MADE OF, a measuring aid for whoever runs a floor, ONLY when FACTORY_MEASURE_READINGS is
# exactly "1" (`measuring`; off by default, and then nothing is counted beyond the counts above and nothing is
# written). Each request is then counted under its kind, the shape of its path with every name and number taken
# out, so that a log line can say where the charged requests went without naming anything in the project but the
# project itself (no branch, file, change or commit). A word GitHub's REST paths use is kept; anything else is `*`,
# a number `N`, a commit id `SHA`; and everything after `contents/`, `branches/` and `git/ref/` is one `*`, whatever
# words it holds. Counted only, never sent anywhere: the reading's log line says it (app.Projects.made_of).
MEASURE = "FACTORY_MEASURE_READINGS"
TAIL_AFTER = (("contents",), ("branches",), ("git", "ref"))      # a file's path, a branch's name, a ref: never read word by word


def measuring(environ=None) -> bool:
    """Is the reading's log line on? Only for the exact value "1"."""
    return (os.environ if environ is None else environ).get(MEASURE) == "1"
PATH_WORDS = frozenset(("actions", "artifacts", "branches", "check-runs", "check-suites", "commits", "comments", "compare", "contents",
                        "events", "git", "issues", "jobs", "labels", "merge", "protection", "pulls", "ref", "refs", "releases",
                        "required_status_checks", "reviews", "rules", "rulesets", "runs", "status", "statuses", "tags", "timeline",
                        "trees", "workflows", "installations", "repositories", "user", "files", "heads", "branch"))


def path_kind(path: str) -> str:
    """`pulls/123/commits?per_page=100` -> `pulls/N/commits`; `commits/<40 hex>/status` -> `commits/SHA/status`."""
    words = [w for w in path.split("?", 1)[0].split("/") if w]
    if not words:
        return "(the repository)"
    for lead in TAIL_AFTER:
        if words[:len(lead)] == list(lead) and len(words) > len(lead):
            return "/".join(lead) + "/*"
    out = []
    for w in words:
        out.append(w if w in PATH_WORDS else "N" if w.isdigit() else "SHA" if len(w) == 40 and all(c in "0123456789abcdef" for c in w) else "*")
    kind = "/".join(out)
    while "*/*" in kind:
        kind = kind.replace("*/*", "*")                      # a file's path, however deep, is one `*`
    return kind


class KeptHub(review_gate.GitHub):
    """GitHub, asked conditionally. Reads (GET) go through the store; anything else is passed straight on.

    `counts` says what the reading cost: `asked` (requests sent), `free` (answered "not modified"), `paid` (counted
    against the allowance). `allowance` is what GitHub last said is left: {"limit", "remaining", "resets"}."""

    def __init__(self, repo: str, token: str, store: Store | None = None, opener=urllib.request.urlopen, sleep=time.sleep):
        super().__init__(repo, token)
        self.store, self.opener, self.sleep = store or Store(), opener, sleep
        self.counts, self.allowance, self.tally = {"asked": 0, "free": 0, "paid": 0}, None, threading.Lock()
        # (0.143.0) path_kind -> [charged, free], since start_counting; None (nothing counted) unless `measuring`
        self.kinds: dict[str, list[int]] | None = {} if measuring() else None

    def start_counting(self) -> None:
        with self.tally:
            self.counts = {"asked": 0, "free": 0, "paid": 0}
            if self.kinds is not None:
                self.kinds = {}

    def _note(self, headers, free: bool, path: str = "") -> None:
        with self.tally:
            self.counts["asked"] += 1
            self.counts["free" if free else "paid"] += 1
            if self.kinds is not None:
                self.kinds.setdefault(path_kind(path), [0, 0])[1 if free else 0] += 1
            try:
                self.allowance = {"limit": int(headers.get("x-ratelimit-limit")), "remaining": int(headers.get("x-ratelimit-remaining")),
                                  "resets": int(headers.get("x-ratelimit-reset"))}
            except (TypeError, ValueError):
                pass                                     # an answer without the headers says nothing new about the allowance

    def low(self) -> bool:
        a = self.allowance
        return bool(a) and a["remaining"] <= a["limit"] * FLOOR and a["resets"] > time.time()

    def _url(self, path: str) -> str:
        """Where a read is asked: under the project. An empty path asks about the repository itself. (reach.py's
        hub asks under the signed-in person instead, and changes only this.)"""
        return review_gate.repo_url(self.repo, path)

    def _request(self, method: str, path: str, body: dict | None = None, accept: str = "application/vnd.github+json") -> bytes:
        if method != "GET":
            return super()._request(method, path, body, accept)
        key = accept + " " + path
        held = self.store.get(key)
        if held is None and self.low():
            a = self.allowance
            raise LowAllowance(f"GitHub's hourly allowance for your login is nearly used ({a['remaining']:,} of {a['limit']:,} requests left; it refills at "
                               f"{time.strftime('%H:%M', time.localtime(a['resets']))}). This page will not spend the rest: everything else you do on GitHub draws on it too.")
        headers = {"Authorization": f"Bearer {self.token}", "Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "factory"}
        if held:
            headers["If-None-Match"] = held[0]
        req = urllib.request.Request(self._url(path), method="GET", headers=headers)
        for attempt in range(1, review_gate.ATTEMPTS + 1):
            try:
                with self.opener(req, timeout=60) as resp:
                    raw = resp.read()
                    self._note(resp.headers, free=False, path=path)
                    tag = resp.headers.get("ETag")
                    if tag and len(raw) <= MAX_BODY:
                        try:
                            self.store.put(key, tag, raw.decode("utf-8"))
                        except UnicodeDecodeError:
                            pass                         # not text: asked for again next time
                    return raw
            except urllib.error.HTTPError as e:
                if e.code == 304 and held:               # nothing changed: free, and what was kept is the answer
                    self._note(e.headers, free=True, path=path)
                    e.close()                            # (its body is not wanted: nothing is left for the garbage collector)
                    return held[1].encode("utf-8")
                if e.code in (403, 429) and e.headers is not None and e.headers.get("x-ratelimit-remaining") == "0":
                    self._note(e.headers, free=False, path=path)
                    raise review_gate.quiet(e) from None  # the allowance is used up: trying again only waits
                if attempt == review_gate.ATTEMPTS or e.code not in (403, 429, 500, 502, 503, 504):
                    raise review_gate.quiet(e) from None
                e.close()                                # asked again: this answer is done with
            except (urllib.error.URLError, TimeoutError):
                if attempt == review_gate.ATTEMPTS:
                    raise
            self.sleep(review_gate.RETRY_SECONDS * attempt)
        raise RuntimeError("unreachable")
