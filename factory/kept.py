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

import json
import os
import pathlib
import threading
import time
import urllib.error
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


class KeptHub(review_gate.GitHub):
    """GitHub, asked conditionally. Reads (GET) go through the store; anything else is passed straight on.

    `counts` says what the reading cost: `asked` (requests sent), `free` (answered "not modified"), `paid` (counted
    against the allowance). `allowance` is what GitHub last said is left: {"limit", "remaining", "resets"}."""

    def __init__(self, repo: str, token: str, store: Store | None = None, opener=urllib.request.urlopen, sleep=time.sleep):
        super().__init__(repo, token)
        self.store, self.opener, self.sleep = store or Store(), opener, sleep
        self.counts, self.allowance, self.tally = {"asked": 0, "free": 0, "paid": 0}, None, threading.Lock()

    def start_counting(self) -> None:
        with self.tally:
            self.counts = {"asked": 0, "free": 0, "paid": 0}

    def _note(self, headers, free: bool) -> None:
        with self.tally:
            self.counts["asked"] += 1
            self.counts["free" if free else "paid"] += 1
            try:
                self.allowance = {"limit": int(headers.get("x-ratelimit-limit")), "remaining": int(headers.get("x-ratelimit-remaining")),
                                  "resets": int(headers.get("x-ratelimit-reset"))}
            except (TypeError, ValueError):
                pass                                     # an answer without the headers says nothing new about the allowance

    def low(self) -> bool:
        a = self.allowance
        return bool(a) and a["remaining"] <= a["limit"] * FLOOR and a["resets"] > time.time()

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
        # An empty path asks about the repository itself.
        req = urllib.request.Request(f"{review_gate.API}/repos/{self.repo}" + (f"/{path}" if path else ""), method="GET", headers=headers)
        for attempt in range(1, review_gate.ATTEMPTS + 1):
            try:
                with self.opener(req, timeout=60) as resp:
                    raw = resp.read()
                    self._note(resp.headers, free=False)
                    tag = resp.headers.get("ETag")
                    if tag and len(raw) <= MAX_BODY:
                        try:
                            self.store.put(key, tag, raw.decode("utf-8"))
                        except UnicodeDecodeError:
                            pass                         # not text: asked for again next time
                    return raw
            except urllib.error.HTTPError as e:
                if e.code == 304 and held:               # nothing changed: free, and what was kept is the answer
                    self._note(e.headers, free=True)
                    return held[1].encode("utf-8")
                if e.code in (403, 429) and e.headers is not None and e.headers.get("x-ratelimit-remaining") == "0":
                    self._note(e.headers, free=False)
                    raise                                # the allowance is used up: trying again only waits
                if attempt == review_gate.ATTEMPTS or e.code not in (403, 429, 500, 502, 503, 504):
                    raise
            except (urllib.error.URLError, TimeoutError):
                if attempt == review_gate.ATTEMPTS:
                    raise
            self.sleep(review_gate.RETRY_SECONDS * attempt)
        raise RuntimeError("unreachable")
