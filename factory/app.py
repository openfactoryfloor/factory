#!/usr/bin/env python3
"""The factory's API and its app, run on your own machine: see what your factory is, and what it is doing.

    python3 -m factory.app --repo OWNER/REPO [--port 8787] [--no-open]      (signed in with `gh`)

It starts a small web server on this machine only and opens the app in your browser. The app is one page; it draws
the factory's floor (what comes in, the front door every change passes, each release line with its stations) and
puts today's work on it. docs/APP.md. The app talks to the API below and to nothing else. docs/API.md.

    GET /api/v1/me                                   who is asking, and what they may do
    GET /api/v1/projects                             the projects this server answers for
    GET /api/v1/projects/OWNER/REPO/describe         what the factory is (describe.py)
    GET /api/v1/projects/OWNER/REPO/state            what it is doing now (status.py)
    GET /api/v1/projects/OWNER/REPO/history          what happened lately, as steps a picture can replay
    GET /api/v1/projects/OWNER/REPO/cost             what the factory cost to run this week (cost.py), when a person asks

READ ONLY. This version answers questions. It changes nothing on GitHub: there is no request that writes.

BUILT TO BE HOSTED LATER, without being hosted now. Four rules are kept so that the same app can run on a server
shared by a team, or as a service, by adding to this and not rewriting it:

  1. The app only talks to the API. The page never reads a file or a login from the machine it is shown on.
  2. Every request names its project. Here there is one, and nothing assumes there will only ever be one.
  3. Who is asking is its own step (`who`). Here it is you, with the GitHub access you already have, and you may
     look. A hosted server puts a sign-in there, and gives each person what they may do.
  4. Anything kept is kept behind one interface (`Projects`). Here answers are held in memory for five minutes,
     and what GitHub said is kept in a file of your own (kept.py), so that asking again costs almost nothing.

WHOSE WORDS. A change's title, a reviewer's summary and an issue's title are written by other people. The API hands
them on as data, and the page shows them as text: it never builds a page out of them.
"""
from __future__ import annotations

import argparse
import datetime
import http.cookies
import secrets
import signal
import http.client
import http.server
import ipaddress
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
import urllib.error
import webbrowser

from . import __version__, config, cost, decide, describe, keep, kept, review_gate, signin, status
from . import history as kept_history

PROJECT = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}")
ROUTE = re.compile(r"/api/v1/projects/(?P<project>[^/]+/[^/]+)/(?P<what>describe|state|history|access|cost)")
PAGE = pathlib.Path(__file__).with_name("app_page.html")
KEPT_SECONDS = 300               # how long an answer worked out from GitHub is handed out again. A reading of a busy
                                 # project is several hundred requests, and a person has 5,000 an hour for everything
COST_SECONDS = 3600              # how long a cost report is handed out again: it is several hundred questions to GitHub, sometimes far more
COST_DAYS = 7                    # how far back the app's cost report looks
COST_WAIT = 20                   # how long an ask waits for a report being worked out before it says "still working": shorter than any proxy waits
LOOK = "look"                    # what anybody may do
ASKED_SECONDS = 900              # how long the same thing is not asked of GitHub a second time from here
DECIDE = "decide"                # merge what has passed, release what is held, give a go-ahead: only when the app was started to allow it,
                                 # and only for someone GitHub lets write to the project (decide.py)
ACT = re.compile(r"/api/v1/projects/(?P<project>[^/]+/[^/]+)/(?P<what>release|go-ahead|merge|send-back|bin|unbin)")
LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")
# A hosted server's own address: https, a name (not a bare number), nothing after it. The proxy in front holds the certificate.
ADDRESS = re.compile(r"https://((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?(?::\d{1,5})?)/?")
LET_IN = {"write": ("admin", "write"), "read": ("admin", "write", "read")}      # whom a hosted server lets in, by their standing on the project


SHARED = ipaddress.ip_network("100.64.0.0/10")


class Site:
    """Where this server is reached, and so which requests are its own page's.

    On your own machine: any of this machine's names, over http. Hosted (`--hosted https://NAME`): that one name,
    over https, behind a proxy that holds the certificate; the session cookie is then for https only and for
    that name only."""

    def __init__(self, address: str = ""):
        found = ADDRESS.fullmatch(address) if address else None
        if address and not found:
            raise ValueError(address)
        self.hosted, self.host = bool(found), found.group(1) if found else ""
        self.cookie = "__Host-" + COOKIE if self.hosted else COOKIE

    def named(self, host: str) -> bool:
        """Is this the address the server answers at?"""
        host = (host or "").lower()
        return host == self.host if self.hosted else host.rsplit(":", 1)[0] in LOCAL_HOSTS

    def own_page(self, host: str, origin: str) -> bool:
        """Does the request say it comes from this server's own page?"""
        return self.named(host) and (origin or "").lower() == ("https://" if self.hosted else "http://") + (host or "").lower()


class Callers:
    """How often each caller may begin something: `most` times in `seconds`. Kept in memory, and never more than
    `room` callers at once: past that nobody new is let begin until some have aged out."""

    def __init__(self, most: int = 5, seconds: float = 600, clock=time.monotonic, room: int = 5000):
        self.most, self.seconds, self.clock, self.room, self.seen, self.lock = most, seconds, clock, room, {}, threading.Lock()

    def allow(self, caller: str) -> bool:
        with self.lock:
            now = self.clock()
            if len(self.seen) >= self.room:
                self.seen = {k: v for k, v in ((k, [t for t in v if now - t < self.seconds]) for k, v in self.seen.items()) if v}
            times = [t for t in self.seen.get(caller, []) if now - t < self.seconds]
            if len(times) >= self.most or (caller not in self.seen and len(self.seen) >= self.room):
                if times:
                    self.seen[caller] = times
                return False
            self.seen[caller] = times + [now]
            return True


def caller(forwarded: str | None, peer: str) -> str:
    """Who a hosted server takes a request to be from, for counting: the address the proxy in front says it came
    from (the LAST one in X-Forwarded-For: the only one the proxy itself wrote), else the connection's own. An
    IPv6 caller is counted by network (/64), since one caller holds a whole one. What cannot be read counts as one caller."""
    def read(text):
        text = (text or "").strip()
        if text.startswith("["):                         # [v6]:port
            text = text[1:].split("]", 1)[0]
        elif text.count(":") == 1:                       # v4:port, as some proxies write it
            text = text.split(":", 1)[0]
        try:
            return ipaddress.ip_address(text)
        except ValueError:
            return None
    found, near = None, read(peer)
    near = near.ipv4_mapped or near if near is not None and near.version == 6 else near
    # The header is the proxy's word only when the connection is from where a proxy is: inside the private network.
    # A caller who reaches the server straight from the internet is counted by their own address, whatever they wrote.
    # (The shared range 100.64.0.0/10 is where some platforms' own load balancers connect from; nobody on the
    # internet can.)
    if near is None or near.is_private or near.is_loopback or near.is_link_local or near in SHARED:
        found = read((forwarded or "").split(",")[-1])
    found = found or near
    if found is None:
        return "unknown"
    if found.version == 6:
        if found.ipv4_mapped is None:
            return str(ipaddress.ip_network(f"{found}/64", strict=False).network_address) + "/64"
        found = found.ipv4_mapped
    return str(found)


class NotFound(Exception):
    """This server does not answer for that project, or there is no such thing to ask for."""


class CannotAnswer(Exception):
    """The question was a fair one and could not be answered now. The message is safe to show."""


def who(headers) -> dict:
    """Who is asking, and what they may do. On your own machine that is you, and you may look.

    This is the one place a hosted server changes: it reads a sign-in from the request, and answers with that
    person and what they may do (`may`: look, and later the things a person with deciding access may do). Every
    route asks it, so a route added later cannot forget to."""
    return {"login": None, "where": "local", "may": [LOOK]}


def github_login(token: str, opener=urllib.request.urlopen) -> dict | None:
    """Whose access this is, as GitHub names them: {"login", "name"}. None when GitHub will not say. One request."""
    req = urllib.request.Request(f"{review_gate.API}/user", headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                                                       "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "factory"})
    try:
        with opener(req, timeout=30) as resp:
            found = json.loads(resp.read())
    except (OSError, ValueError, http.client.HTTPException):
        return None
    login = found.get("login") if isinstance(found, dict) else None
    return {"login": login, "name": " ".join(str(found.get("name") or "").split())[:80] or None} if isinstance(login, str) and login else None


# What a person's standing on the repository lets them do there, in GitHub's own terms. Deciding from the app
# (releasing what is held, giving a go-ahead) will be for those GitHub lets write: the app will act AS them, so
# GitHub enforces it; this only says what to expect.
STANDINGS = (("admin", "admin"), ("maintain", "write"), ("push", "write"), ("triage", "read"), ("pull", "read"))


class Room:
    """What the people let in to one hosted project share: its kept history (with the last reading whole), and the
    newest reading anybody made. Every one of them may read the project (the door asked GitHub), so one person's
    reading of it is no secret from another. Tokens, and who may do what, are never shared.

    What has been asked for from here is shared too: two people looking at the same floor see the same button, and
    the second to press it is told it was already asked for. Decisions are taken one at a time across all of them.

    The cost report is shared as well (`Costs`). It is made of the project's workflow runs and their notes, its
    changes and which files and labels they carry: all of it what anybody who may read the project may read, and
    none of it worked out from one person's standing (unlike whether a waiting request may start by itself:
    `for_a_reader`). So whoever is let in may be handed the one somebody else's access paid for."""

    def __init__(self, allowed: tuple = ("admin", "write"), history=None):
        self.history, self.newest = history or kept_history.History(), None      # newest: (when by the clock, the report)
        self.decided = None          # when somebody last decided something: a reading begun before then is not everybody's newest
        self.allowed = allowed       # the standings the door lets in: asked of GitHub again as a session goes on
        self.asked, self.acting = {}, threading.Lock()      # (project, what was asked): when, whoever asked; and one decision at a time
        self.turns = [0]             # how many decisions have had their turn: a reading taken before somebody else's turn is taken again
        self.costs = Costs()         # the cost report: worked out by whoever asked first, with their access, and everybody's for an hour


class Costs:
    """One project's cost report (cost.py) as the app keeps it: the last one made, whether one is being made now,
    and why the last try failed. In memory. One is made at a time, only when somebody asks, and handed out again
    for COST_SECONDS."""

    def __init__(self):
        self.lock, self.kept, self.going, self.failed, self.done = threading.Lock(), None, False, None, threading.Event()
        # kept: (when by the clock, the report, what it cost to ask); failed: (when, why in words)


class Projects:
    """The projects this server answers for, and the answers it is keeping. One project, on your own machine.

    The interface a hosted server keeps: `names()`, `describe(project)`, `state(project)`. Behind it there may be
    a database; here there is GitHub, asked afresh when an answer is older than KEPT_SECONDS."""

    def __init__(self, tokens: dict[str, str], clock=time.monotonic, hub=None, histories=None, start=None, whoami=None, deciding=False, opener=urllib.request.urlopen, room: Room | None = None):
        # GitHub is asked through kept.KeptHub: what it said last time is kept on this machine, and it is asked only
        # whether that changed, which GitHub does not count against the login's hourly allowance.
        # What has happened is kept too (history.py), with the last reading whole: the floor shows at once when
        # the app starts, and GitHub is read behind it. A hub of the caller's own (a test's) keeps nothing on disk.
        own = hub is None            # no hub of the caller's: this is the real thing, reading GitHub with the person's access
        histories = histories or (kept_history.history_for if hub is None else lambda name: kept_history.History())
        # The cost report asks through a GitHub of its own, which keeps what it is told in memory only: its many
        # answers (every run's jobs and notes) do not crowd the readings' out of the kept file, and what one
        # costs to ask is counted apart from what a reading costs.
        costing = (lambda name, token: kept.KeptHub(name, token, kept.Store(), opener=kept.Keepalive())) if own else hub
        hub = hub or (lambda name, token: kept.KeptHub(name, token, kept.store_for(name), opener=kept.Keepalive()))
        self.hubs = {name: hub(name, token) for name, token in tokens.items()}
        self.histories = {name: histories(name) for name in tokens}
        self.cost_hubs, self.costing = {}, lambda name: costing(name, tokens[name])      # made when first asked for
        self.costs = {name: room.costs if room is not None else Costs() for name in tokens}
        self.room = room             # hosted, behind a door: the history and the newest reading are everybody's who was let in
        if room is not None:
            self.histories = {name: room.history for name in tokens}
        self.clock, self.kept, self.lock, self.small = clock, {}, threading.Lock(), threading.Lock()
        self.start = start or (lambda work: threading.Thread(target=work, daemon=True).start())
        # Whose access this server reads GitHub with: asked once, when first wanted.
        self.whoami = whoami or (lambda: github_login(next(iter(tokens.values()))) if own and tokens else None)
        self.me = False              # False: not asked yet
        self.deciding, self.opener = bool(deciding), opener
        # (project, what was asked): when. The reading goes on saying "held" for a while after. Behind a door both
        # this and the one-at-a-time lock are the room's: everybody's, so that two people cannot each ask the same.
        self.asked, self.acting, self.turns = (room.asked, room.acting, room.turns) if room is not None else ({}, threading.Lock(), [0])
        self.prompt = set()          # projects where this person has just decided something: their next watch is not put off
        self.standing = None         # behind a door: what GitHub last said this person may do on the project
        self.settled = {}            # project: what is remembered of its ended changes (status.gather)
        self.joining = set()         # projects whose reading under way is being waited for
        self.afresh = set()          # projects whose next reading is waited for: the person asked for it
        self.behind = {}             # project: (when a reading behind the scenes began, why it failed or None, whether it is still going)

    def names(self) -> list[str]:
        return sorted(self.hubs)

    def forget(self, project: str) -> None:
        """Drop what is kept in memory about a project: the next question reads GitHub afresh and waits for it.
        For "Read again": the person asked."""
        if (self.behind.get(project) or (None, None, False))[2]:
            self.joining.add(project)                    # a reading is under way: that one is the fresh one, wait for it
            return                                       # (looked at before the lock: the lock is what that reading holds)
        with self.lock:
            self.kept = {key: held for key, held in self.kept.items() if key[0] != project}
        self.afresh.add(project)

    def watch(self, project: str) -> None:
        """Have GitHub read again behind the scenes now, however young the last reading: the person has just
        decided something and is waiting to see it come through. Nobody waits for it; one reading at a time."""
        if project not in self.hubs:
            raise NotFound(project)
        held = self.kept.get((project, "report"))
        began, failed, going = self.behind.get(project) or (None, None, False)
        decided = project in self.prompt
        self.prompt.discard(project)                     # one reading for one decision
        if failed and began is not None and self.clock() - began < 60:
            # The last reading behind the scenes failed a moment ago: not again at once, or a failing GitHub is
            # asked over and over. But a person who has just decided something is owed one reading now, whatever
            # went wrong before they decided. If that one fails too, the next watch waits like any other.
            if not decided:
                return
            self.behind.pop(project, None)               # (a reading that failed is not one under way)
        if self.room is not None:
            # Something was decided: the reading everybody shares is out of date too. Whether or not this person
            # has a reading of their own, the next ask finds nothing young and starts one. A reading under way
            # (this person's own, begun before the decision) is noted as decided over as well: it is not
            # everybody's newest when it ends.
            self.room.newest, self.room.decided = None, self.clock()
            if not going:
                self.behind.pop(project, None)
        if held and not going:
            self.kept[(project, "report")] = (float("-inf"), held[1])      # as old as can be: the next ask starts a reading
            self.behind.pop(project, None)

    def _config(self, project: str) -> dict:
        gh = self.hubs[project]
        try:
            return config.parse(gh._request("GET", f"contents/{config.FILE}", accept="application/vnd.github.raw+json").decode("utf-8", "replace"))
        except config.ConfigError as e:
            raise CannotAnswer(f"The factory file cannot be used: {e}") from e

    def _ask(self, project: str, what: str, work) -> dict:
        if project not in self.hubs:
            raise NotFound(project)
        # One reading of GitHub at a time: its hourly allowance is shared. The factory's shape is one small question
        # with a lock of its own, so that drawing the building never waits behind a reading of the week's work.
        with self.lock if what == "report" else self.small:
            held = self.kept.get((project, what))
            if held and self.clock() - held[0] < KEPT_SECONDS:
                return held[1]
            gh = self.hubs[project]
            if what == "report" and hasattr(gh, "start_counting"):
                gh.start_counting()
            try:
                answer = work()
            except kept.LowAllowance as e:
                raise CannotAnswer(str(e)) from e
            except urllib.error.HTTPError as e:
                raise CannotAnswer(f"No {config.FILE} on the default branch, or the repository cannot be read with this access." if e.code == 404
                                   else f"GitHub failed on a request (HTTP {e.code}); try again shortly." if e.code >= 500
                                   else f"GitHub refused a request (HTTP {e.code}): the access may not cover this repository, or has reached its hourly limit.") from e
            except (OSError, http.client.HTTPException, json.JSONDecodeError) as e:
                raise CannotAnswer("GitHub could not be reached, or its answer could not be read.") from e
            except CannotAnswer:
                raise
            except Exception as e:  # noqa: BLE001
                raise CannotAnswer(f"The factory could not work that out ({type(e).__name__}). Try reading again.") from e
            if hasattr(gh, "store"):
                gh.store.save()
            if what == "report":
                # What THIS reading cost, kept with it: the counters go on to count the next question of any kind.
                answer = {**answer, "github": self.cost(project)}
            self.kept[(project, what)] = (self.clock(), answer)
            return answer

    def cost(self, project: str) -> dict | None:
        """What the last reading of GitHub cost, and what is left of the login's hourly allowance, as far as known."""
        gh = self.hubs.get(project)
        if gh is None or not hasattr(gh, "counts"):
            return None
        return {"last_reading": dict(gh.counts), "allowance": dict(gh.allowance) if gh.allowance else None}

    def what_it_cost(self, project: str) -> dict:
        """What the project's factory cost to run over the last COST_DAYS days (cost.gather, quick mode), with the
        short history of earlier reports: {"report", "age_seconds", "working", "failed", "questions", "history"}.

        A report is several hundred questions to GitHub, and on a busy project far more. So it is worked out only
        here, when somebody asks (never as part of a reading), one at a time, and the one made is handed out
        again for COST_SECONDS with its age. Behind a door it is everybody's who is let in (Room says why that is
        safe), made with the access of whoever asked first.

        Nobody waits long: an ask waits COST_WAIT seconds for a report being worked out and then answers
        `working`, with the last report if there is one; asking again a little later gets the new one. A try that
        failed says why (`failed`, or CannotAnswer when there is nothing to show), and is not made again for a
        minute, so that a failing GitHub is not asked over and over."""
        if project not in self.hubs:
            raise NotFound(project)
        self._still_let_in(project)
        costs, begin = self.costs[project], False
        with costs.lock:
            fresh = costs.kept is not None and self.clock() - costs.kept[0] < COST_SECONDS
            if not fresh and not costs.going and not (costs.failed and self.clock() - costs.failed[0] < 60):
                costs.going, costs.failed, costs.done, begin = True, None, threading.Event(), True
            done = costs.done

        def work():
            why = report = asked = None
            try:
                if project not in self.cost_hubs:
                    self.cost_hubs[project] = self.costing(project)
                gh = self.cost_hubs[project]
                if hasattr(gh, "start_counting"):
                    gh.start_counting()
                try:
                    cfg = config.parse(gh.raw_file(config.FILE, "HEAD"))
                except (config.ConfigError, urllib.error.HTTPError):
                    cfg = None                           # no factory file, or one that cannot be used: the factory's own workflows are still named
                report = cost.gather(gh, cfg, COST_DAYS, dict(cost.PRICES), False)
                asked = dict(gh.counts) if hasattr(gh, "counts") else None
            except kept.LowAllowance as e:
                why = str(e)
            except urllib.error.HTTPError as e:
                why = f"GitHub failed on a request (HTTP {e.code}); try again shortly." if e.code >= 500 \
                    else f"GitHub refused a request (HTTP {e.code}): your access may not cover this project's workflow runs, or has reached its hourly limit."
            except (OSError, http.client.HTTPException, json.JSONDecodeError):
                why = "GitHub could not be reached, or its answer could not be read."
            except Exception as e:  # noqa: BLE001  working it out behind the scenes must not take the server down
                why = f"The cost could not be worked out ({type(e).__name__}). Try again."
            if why is None:
                try:
                    self.histories[project].add_cost(report)
                    self.histories[project].save()
                except Exception:  # noqa: BLE001  a failure to keep the summary is not a failure of the report
                    pass
            with costs.lock:
                if why is None:
                    costs.kept = (self.clock(), report, asked)
                else:
                    costs.failed = (self.clock(), why)
                costs.going = False
            done.set()
        if begin:
            self.start(work)
        if not fresh:
            done.wait(COST_WAIT)
        with costs.lock:
            held, failed = costs.kept, None if costs.going or not costs.failed else costs.failed[1]
            if held is None and failed:
                raise CannotAnswer(failed)
            return {"report": held[1] if held else None, "age_seconds": max(0, int(self.clock() - held[0])) if held else None, "kept_seconds": COST_SECONDS,
                    "working": costs.going, "failed": None if held and self.clock() - held[0] < COST_SECONDS else failed, "questions": held[2] if held else None,
                    "history": self.histories[project].cost_history()}

    def describe(self, project: str) -> dict:
        return self._ask(project, "describe", lambda: describe.describe(self._config(project), project))

    def _read(self, project: str) -> dict:
        """Read GitHub now (or hand out a reading young enough), and add what it says happened to the kept history."""
        def work():
            report = status.gather(self.hubs[project], self._config(project), 7, keep_events=True, remembered=self._settled(project))
            found = history(report)
            self.histories[project].add(report, found["steps"], found["changes"], shown=everybodys)
            return report
        # Behind a door that lets readers in, a reading made by somebody who may only read is short: GitHub will
        # not tell them other people's standing, so it has no hoppers and no bin. It is theirs alone. What it saw
        # happen is added to the history; it is never the room's newest and never the reading kept, or people who
        # may write would be shown a floor without hoppers. Only a standing GitHub has stated counts as a writer's.
        everybodys = self.room is None or self.standing in ("admin", "write")
        began = self.clock()
        report = self._ask(project, "report", work)
        self.histories[project].save()
        if self.room is not None and everybodys and (self.room.newest is None or self.room.newest[1] is not report):
            held = self.kept.get((project, "report"))
            # This one's own reading: now everybody's, without what it cost them. Not when somebody decided something
            # after it began: it may show the floor as it was before, and the reading that decision started is coming.
            if held and held[1] is report and (self.room.decided is None or began >= self.room.decided):
                self.room.newest = (held[0], {k: v for k, v in report.items() if k != "github"})
        return report

    def _settled(self, project: str) -> dict:
        """What is remembered of the changes that have ended, so that a reading does not ask about them again
        (status.gather). Begun from the last reading that was kept, so the first reading after a restart is quick too."""
        if project not in self.settled:
            kept_one = self.histories[project].reading or {}
            self.settled[project] = {c["number"]: (c["updated"], c["events"], kept_one.get("as_of") or "") for c in [*(kept_one.get("accepted") or []), *(kept_one.get("closed") or [])]
                                     if isinstance(c, dict) and type(c.get("number")) is int and c.get("updated") and isinstance(c.get("events"), list)}
            if isinstance(kept_one.get("rules"), str):
                self.settled[project]["rules"] = kept_one["rules"]      # under which factory file the kept reading was worked out
        return self.settled[project]

    def _still_let_in(self, project: str) -> None:
        """Behind a door: is this person still one GitHub lets in? Raises CannotAnswer when not, or when it cannot
        be known. Everything shared (the reading, the history, the cost report) asks this first."""
        if self.room is None:
            return
        # What is shared is for those GitHub still lets in. Asked again with the person's own access as the
        # session goes on (one small question, kept for a few minutes): access taken away on GitHub ends it here.
        try:
            self.standing = self.access(project)["standing"]
            allowed = self.standing in self.room.allowed
            # Remembered only as a yes: a no is forgotten at once, so nothing below can stand in for it.
            self.let_in_at = self.clock() if allowed else None
        except CannotAnswer as e:
            # GitHub saying no is an answer, and ends it. GitHub not answering (unreachable, or failing on its
            # own side) is not: somebody it said yes to a short while ago goes on being shown the floor for a
            # while, not for ever. Anything else that goes wrong (the person's allowance used up, among them)
            # is no reason to show anything.
            cause, last = e.__cause__, getattr(self, "let_in_at", None)
            down = (isinstance(cause, urllib.error.HTTPError) and cause.code >= 500) or (isinstance(cause, (OSError, http.client.HTTPException)) and not isinstance(cause, urllib.error.HTTPError))
            if isinstance(cause, urllib.error.HTTPError) and cause.code < 500:
                self.let_in_at = self.standing = None
            if not down or last is None or self.clock() - last >= 3 * KEPT_SECONDS:
                raise
            allowed = True
        if not allowed:
            raise CannotAnswer("GitHub no longer lets you in to this project, so this factory is no longer open to you. Sign out.")

    def _report(self, project: str) -> dict:
        """The status report with each change's events kept: one reading of GitHub answers both `state` and
        `history`. A reading takes a while, so nobody waits for one who need not: when there is an older reading
        (from before a restart, or one that has aged), that is handed out at once, marked `reading`, and GitHub is
        read behind it. Asking again a little later gets the new one."""
        if project not in self.hubs:
            raise NotFound(project)
        if project in self.joining:
            self.joining.discard(project)
            with self.lock:                              # the reading under way holds this until it is done
                pass
        self._still_let_in(project)
        held = self.kept.get((project, "report"))
        shared = self.room.newest if self.room is not None else None
        if shared and self.clock() - shared[0] < KEPT_SECONDS and project not in self.afresh and (not held or shared[0] > held[0]):
            return shared[1]                             # somebody else read it since: GitHub is not asked again
        if held and self.clock() - held[0] < KEPT_SECONDS:
            return held[1]
        old = held[1] if held else self.histories[project].reading
        if project in self.afresh or not isinstance(old, dict) or "as_of" not in old:
            self.afresh.discard(project)
            return self._read(project)
        began, failed, going = self.behind.get(project) or (None, None, False)
        if not going and (began is None or self.clock() - began >= KEPT_SECONDS):
            self.behind[project] = (self.clock(), None, True)

            def behind():
                why = None
                try:
                    self._read(project)
                except CannotAnswer as e:
                    why = str(e)
                except Exception as e:  # noqa: BLE001  a reading behind the scenes must not take the server down
                    why = f"The factory could not work that out ({type(e).__name__})."
                self.behind[project] = (self.behind[project][0], why, False)
            self.start(behind)
            held = self.kept.get((project, "report"))    # a `start` that ran it there and then has it already
            if held and self.clock() - held[0] < KEPT_SECONDS:
                return held[1]
        began, failed, going = self.behind[project]
        return {**old, "reading": going, "reading_failed": failed}

    def login(self) -> dict | None:
        if not self.me:              # not asked yet, or GitHub would not say last time: a blip at the start is not for ever
            last = getattr(self, "asked_who", None)
            if self.me is False or last is None or self.clock() - last >= KEPT_SECONDS:
                self.asked_who = self.clock()
                try:
                    self.me = self.whoami()
                except Exception:  # noqa: BLE001  not knowing who is asking must not stop anybody looking
                    self.me = None
        return self.me or None

    def access(self, project: str) -> dict:
        """What the person this server reads GitHub as may do on a project, as GitHub says: `standing` is admin,
        write, read or none; `archived` says the repository is archived, and then nothing can be decided by
        anybody. `could_decide` says whether GitHub would let them decide; `may` carries deciding only when the
        app was started to allow it as well. `merge_kind` is how a merge from here would be made (decide.merge_kind)."""
        def work():
            said = self.hubs[project].get("")
            rights = said.get("permissions") if isinstance(said, dict) and isinstance(said.get("permissions"), dict) else {}
            standing = next((to for key, to in STANDINGS if rights.get(key) is True), "none")
            # No `permissions` in the answer says nothing about standing: the project was read, so reading is allowed.
            if standing == "none" and not rights:
                standing = "read"
            # Nobody writes to an archived repository, whatever standing GitHub still shows them with: it is said
            # (`archived`), and no deciding is offered. They may still look, by the standing they have.
            archived = isinstance(said, dict) and said.get("archived") is True
            could = standing in ("admin", "write") and not archived
            return {"project": project, "standing": standing, "archived": archived, "could_decide": could, "merge_kind": decide.merge_kind(said),
                    "deciding": self.deciding, "may": [LOOK, DECIDE] if could and self.deciding else [LOOK]}
        me = self.login() or {}      # asked outside the lock: a slow answer must not hold up drawing the building
        found = self._ask(project, "access", work)
        # The kind of merge the factory file asks for, when it asks: what the page tells the person before they
        # confirm. A file that cannot be read asks for nothing here; the merge itself reads it again, and refuses.
        def wanted():
            try:
                return {"asked": self._config(project).get("merge")}
            except CannotAnswer:                         # the file cannot be used: said where the file is needed, not here
                return {"asked": None}
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
                return {"asked": None}                   # no factory file: the same
        try:
            asked = self._ask(project, "merge", wanted)["asked"]
        except CannotAnswer:
            asked = None
        kind = decide.ASKED_KINDS[asked][1] if asked in decide.ASKED_KINDS else found["merge_kind"]
        return {**found, "merge_kind": kind, "login": me.get("login"), "name": me.get("name")}

    def act(self, project: str, what: str, asked: dict) -> dict:
        """Do one thing a person pressed a button for (decide.py), as them, once. Refused unless the app was
        started to allow deciding and GitHub lets this person write. One at a time."""
        if project not in self.hubs:
            raise NotFound(project)
        if not self.deciding:
            raise decide.Refused("This app was started to look only. Start it with --decide to decide from it.")
        allowed = self.access(project)
        if DECIDE not in allowed["may"]:
            raise decide.Refused("This project is archived on GitHub: nobody can change it, so there is nothing to decide from here." if allowed.get("archived") and allowed.get("standing") in ("admin", "write")
                                 else "GitHub does not let your account change this project, so there is nothing to decide from here.")
        # The reading and the factory file are taken before the one-at-a-time lock, not inside it: a reading can
        # take a minute, and inside the lock one person's slow reading would hold up everybody else's decisions.
        # It is still the reading it would have been. If anybody's decision had its turn between this reading
        # and this decision's own turn, the reading is taken again inside the lock, as it always was; if nobody's
        # did, nothing was decided from here in between and it is this one. Whether the same thing was already
        # asked for is looked at inside the lock, so two presses of one thing are still one.
        turn = self.turns[0]
        report, cfg, gh = self._report(project), self._config(project), self.hubs[project]
        with self.acting:
            try:
                if self.turns[0] != turn:
                    report, cfg = self._report(project), self._config(project)
                return self._decide(project, what, asked, report, cfg, gh)
            finally:
                self.turns[0] += 1

    def _decide(self, project: str, what: str, asked: dict, report: dict, cfg: dict, gh) -> dict:
        """One decision, in its turn (`act` holds the lock), on the reading and the factory file given."""
        of_change = what in ("merge", "send-back", "bin")
        number, line = asked.get("change") if of_change else asked.get("item") if what == "unbin" else asked.get("request"), asked.get("line")
        if (what == "release" and not isinstance(line, str)) or (what != "release" and type(number) is not int):
            raise decide.Refused("Which line?" if what == "release" else "Which change?" if of_change else "Which one?" if what == "unbin" else "Which request?")
        # A send-back is of one version: a new version may be sent back again at once.
        version = next((c.get("head") for c in report.get("open") or [] if c.get("number") == number), None) if what == "send-back" else None
        mark = (project, "release", line) if what == "release" else (project, what, number, version) if version else (project, what, number)
        # The reading this is checked against is a few minutes old, and goes on saying "held" or "waiting" after
        # the thing was asked for. Asked once, it is not asked again until GitHub has had time to show it:
        # whether or not GitHub's answer came back.
        before = self.asked.get(mark)
        ago = self.clock() - before if before is not None else self.histories[project].asked_ago(what, mark[2], head=version)      # the note outlives a restart
        if ago is not None and 0 <= ago < ASKED_SECONDS:
            raise decide.Refused(f"This was already asked for from here {max(1, round(ago / 60))} minute(s) ago. Give GitHub a few minutes, "
                                 "then read the project again; look on GitHub if it has not moved.")
        try:
            if what == "release":
                done = decide.release_held(gh, cfg, report, mark[2], self.opener)
                note = {"line": done["line"], "step": "asked_release", "carries": done["carries"]}
            elif what == "unbin":
                done = decide.out_of_the_bin(gh, cfg, report, number, self.opener)
                note = {"item": number, "step": "asked_unbin", "change" if done["change"] else "request": number}
            elif what in ("send-back", "bin"):
                me = (self.login() or {}).get("login")
                done = (decide.send_back if what == "send-back" else decide.to_the_bin)(gh, cfg, report, number, asked.get("reason"), me, self.opener)
                note = {"change": number, "step": "asked_send_back" if what == "send-back" else "asked_bin", "why": " ".join(str(asked.get("reason") or "").split())[:200],
                        **({"head": version} if version else {})}
            elif what == "merge":
                # A merge is judged by what the reading says has passed, so the reading must be a young one:
                # one handed out while a newer is being made may be minutes old, or from before a restart, and
                # a review may have gone against the change since without its version moving.
                if report.get("reading") or report.get("reading_failed"):
                    raise decide.Refused("This page's reading of the project is not fresh enough to merge by. Press “Read again”, look at the change once more, then merge.")
                try:
                    allows = gh.get("")
                except Exception as e:  # noqa: BLE001  nothing has been sent yet: say so, in words
                    raise decide.Refused("GitHub could not be asked how this project merges, so nothing was sent. Try again in a moment.") from e
                # The kind the factory file asks for (`merge:`), refused if the project does not allow it;
                # otherwise the kind the project allows, a merge commit first.
                kind = decide.merge_kind(allows, cfg.get("merge"))
                done = decide.merge(gh, cfg, report, number, self.opener, kind=kind)
                note = {"change": number, "step": "asked_merge"}
            else:
                if type(number) is not int:
                    raise decide.Refused("Which request?")
                done = decide.go_ahead(gh, cfg, report, number, self.opener)
                note = {"request": number, "step": "go_ahead"}
        except decide.NotKnown:
            self.prompt.add(project)                 # it may have been done: their next watch reads at once,
            self.asked[mark] = self.clock()          # and it is not sent again in a hurry,
            when = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            in_bin = next((i for i in ((report.get("hoppers") or {}).get("bin") or {}).get("items") or [] if i.get("number") == number), {}) if what == "unbin" else {}
            unsure = {"line": line, "step": "asked_release", "carries": []} if what == "release" \
                else {"item": number, "step": "asked_unbin", "change" if in_bin.get("change") else "request": number} if what == "unbin" \
                else {"request": number, "step": "go_ahead"} if not of_change \
                else {"change": number, "step": {"merge": "asked_merge", "send-back": "asked_send_back", "bin": "asked_bin"}[what], **({"head": version} if version else {})}
            self.histories[project].note({**unsure, "when": when, "by": (self.login() or {}).get("login"), "unsure": True})
            self.histories[project].save()           # ...nor after a restart
            raise
        self.asked[mark] = self.clock()
        self.prompt.add(project)                     # they are waiting to see it come through (watch)
        if what in ("bin", "unbin"):                 # the one undoes the other: it may be asked for again
            self.asked.pop((project, "unbin" if what == "bin" else "bin", number), None)
        # Noted in the kept history, so that the replay says who decided. GitHub's own record is the proof.
        when = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.histories[project].note({**note, "when": when, "by": (self.login() or {}).get("login")})
        self.histories[project].save()
        return {**done, "when": when}

    def state(self, project: str) -> dict:
        report = self._report(project)
        strip = lambda changes: [{k: v for k, v in c.items() if k != "events"} for c in changes]      # noqa: E731
        # The words for where an open change stands are the report's own; the page shows them, it does not coin them.
        if self.room is not None and self.standing not in ("admin", "write"):
            report = for_a_reader(report)                # the reading may be a writer's: see for_a_reader
        return {**report, "open": strip(report["open"]), "accepted": strip(report["accepted"]), "closed": strip(report["closed"]),
                "stands": [{"id": key, "label": label} for key, label in status.STANDS]}

    def history(self, project: str) -> dict:
        report = self._report(project)
        return {**self.histories[project].answer(report), "reading": bool(report.get("reading"))}


def for_a_reader(report: dict) -> dict:
    """A reading as somebody who may only look is shown it, behind a door where readings are shared.

    Whether work on a waiting request may start by itself depends, in a hopper an agent may start from, on whether
    its author may write to the project. GitHub tells that only to somebody who may write there themselves. So a
    reading made by a writer carries it, and handed whole to a reader it would tell them what GitHub would not:
    something that came of another person's standing. It is left out for them (`start` and `why` on each request
    waiting in such a hopper, and the builder's `next`, which is worked out from them), whoever made the reading."""
    found = report.get("hoppers")
    if not isinstance(found, dict) or not isinstance(found.get("hoppers"), list):
        return report
    hoppers, agents = [], False
    for hopper in found["hoppers"]:
        if isinstance(hopper, dict) and hopper.get("pick_up") != "person":      # anything not plainly a person's hopper is treated as an agent's
            agents = True
            hopper = {**hopper, "waiting": [{k: v for k, v in item.items() if k not in ("start", "why")} if isinstance(item, dict) else item
                                            for item in hopper.get("waiting") or []]}
        hoppers.append(hopper)
    builder = found.get("builder")
    if agents and isinstance(builder, dict):
        builder = {k: v for k, v in builder.items() if k != "next"}
    return {**report, "hoppers": {**found, "hoppers": hoppers, "builder": builder}}


# What a change's event means for where it is on the floor. The page moves a crate by these words alone.
STEPS = {("change.opened", None): "opened", ("change.updated", None): "new_version", ("change.merged", None): "merged", ("change.closed", None): "closed"}


def person(login) -> str:
    """A person, by the name GitHub gives them when it is known."""
    return "@" + login if isinstance(login, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}(\[bot\])?", login) else "a person"


def history(report: dict) -> dict:
    """What happened in the report's window, oldest first, as steps a picture can replay: each says when, which
    change or line, and what (`step`). Worked out from the same events the report was (events.py). This is one
    reading's worth; history.py adds it to what earlier readings gave, and adds the hoppers and the bin."""
    steps, changes = [], {}
    for change in report["open"] + report["accepted"] + report["closed"]:
        changes[change["number"]] = {"title": change.get("title") or "", "url": change.get("url"), "item": change.get("item"), "author": change.get("author")}
        for e in change.get("events") or []:
            step = STEPS.get((e.get("type"), None))
            if e.get("type") == "station.finished":
                tests = status.events.is_checks(e)
                step = {"pass": "tests_passed" if tests else "review_passed", "failed": "tests_failed", "sent_back": "sent_back",
                        "skipped": "review_passed"}.get(e.get("outcome"))
            if step:
                actor = e.get("actor") or {}
                steps.append({"when": e["time"], "change": change["number"], "step": step,
                              "by": status.events.agent_words(actor, lambda login: person(login) if login else None) if step in ("review_passed", "sent_back") and actor.get("kind") == "agent"
                              else person(actor.get("id")) if actor.get("kind") == "person" else None})
        if change.get("ended") and not any(s["change"] == change["number"] and s["step"] in ("merged", "closed") for s in steps):
            steps.append({"when": change["ended"], "change": change["number"], "step": "merged" if change in report["accepted"] else "closed", "by": None})
    for line in report.get("lines") or []:
        for item in line.get("recent") or []:
            steps.append({"when": item["when"], "line": line["line"], "step": item["what"], "carries": item.get("carries") or [],
                          "by": person(item.get("by")) if item.get("by_hand") else None, "why": item.get("why"), "station": item.get("station")})
    steps.sort(key=lambda s: s["when"])
    return {"from": steps[0]["when"] if steps else report["as_of"], "to": report["as_of"], "days": report["days"], "steps": steps, "changes": changes,
            "kept": False}


def answer(projects: Projects, path: str, headers) -> tuple[int, dict]:
    """(status, body) for a GET of an API path. Every route asks who is asking first."""
    asker = who(headers)
    if LOOK not in asker["may"]:
        return 403, {"error": "You may not look at this."}
    path, _, query = path.partition("?")
    path = path.rstrip("/")
    if path == "/api/v1/me":
        me = (projects.login() or {}) if asker["where"] == "local" else {}      # on your own machine, you are whoever the GitHub access is
        return 200, {**asker, "login": asker["login"] or me.get("login"), "name": me.get("name"), "factory_version": __version__,
                     "read_only": not getattr(projects, "deciding", False)}
    if path == "/api/v1/projects":
        return 200, {"projects": [{"id": name} for name in projects.names()]}
    route = ROUTE.fullmatch(path)
    if not route or not PROJECT.fullmatch(route["project"]):
        return 404, {"error": "There is nothing at that address."}
    try:
        if query == "fresh=1" and route["what"] == "state":     # the page's "Read again": the person asked for it
            projects.forget(route["project"])
        if query == "watch=1" and route["what"] == "state":     # after a decision: read again behind, and hand out what there is
            projects.watch(route["project"])
        # The cost is asked for by its own request alone (the page's "Cost"): nothing else works it out.
        body = getattr(projects, {"cost": "what_it_cost"}.get(route["what"], route["what"]))(route["project"])
    except NotFound:
        return 404, {"error": "This server does not answer for that project."}
    except CannotAnswer as e:
        return 503, {"error": str(e)}
    return 200, body


def act(projects: Projects, path: str, headers, body: bytes) -> tuple[int, dict]:
    """(status, body) for a POST: one of the two things a person may decide. Every route asks who is asking first."""
    asker = who(headers)
    if LOOK not in asker["may"]:
        return 403, {"error": "You may not do this."}
    route = ACT.fullmatch(path.rstrip("/"))
    if not route or not PROJECT.fullmatch(route["project"]):
        return 404, {"error": "There is nothing at that address."}
    try:
        asked = json.loads(body.decode("utf-8")) if body else {}
        if not isinstance(asked, dict):
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        return 400, {"error": "The request could not be read."}
    try:
        return 200, projects.act(route["project"], route["what"], asked)
    except NotFound:
        return 404, {"error": "This server does not answer for that project."}
    except decide.NotKnown as e:
        return 409, {"error": str(e), "not_known": True}
    except (decide.Refused, CannotAnswer) as e:
        return 409, {"error": str(e)}


COOKIE = "factory_session"
SESSION_SECONDS = 12 * 3600      # how long a sign-in lasts at most; the token's own life ends it sooner
MAX_SESSIONS = 200               # people signed in or signing in at once. When that is reached, a sign-in begun and never
                                 # finished gives up its place to a new one, the oldest first: codes nobody typed in cannot
                                 # keep people out for long.
SAFE_SECONDS = 120               # ...but not in its first two minutes, which are enough to finish in: a crowd that keeps
                                 # beginning sign-ins cannot put out somebody who is typing their code. When the house is
                                 # full and every unfinished sign-in is that young, or everybody is signed in, a newcomer
                                 # is turned away.


class SignIns:
    """The people signed in to a server that has no access of its own (`--sign-in`), and those part-way through.

    Each person who signs in gets a `Projects` of their own, reading and deciding with THEIR token, and keeping
    what it reads in memory only: one person's reading is never handed to another. Sessions are named by a long
    random id in a cookie the page's script cannot read. Tokens live in memory, never on disk or in a log."""

    def __init__(self, client_id: str, project: str, deciding: bool = False, opener=urllib.request.urlopen, clock=time.time, make=None, let_in: str = "", standing=None, history=None):
        # The clock is the wall's: a session's twelve hours pass while the machine sleeps too.
        self.client_id, self.project, self.deciding, self.opener, self.clock = client_id, project, deciding, opener, clock
        # Whom to let in once GitHub says who they are: "" anybody who signs in (your own machine), "write" those
        # GitHub lets write to the project, "read" those it lets read it. Asked of GitHub with the person's own access.
        def asked(mine):
            try:
                return mine.access(project)["standing"]
            except CannotAnswer as e:                    # GitHub says there is no such project for them: that is an answer
                if isinstance(e.__cause__, urllib.error.HTTPError) and e.__cause__.code == 404:
                    return "none"
                raise
        self.let_in, self.standing = let_in, standing or asked
        # Behind a door, everybody let in may read the project: they share one history and the newest reading (Room).
        self.room = Room(LET_IN[let_in], history) if let_in else None      # `history`: one kept beyond this run (--keep)
        self.make = make or (lambda token: Projects({project: token}, deciding=deciding, whoami=lambda: github_login(token),
                                                    hub=lambda name, tok: kept.KeptHub(name, tok, kept.Store(), opener=kept.Keepalive()),
                                                    histories=lambda name: kept_history.History(), room=self.room))
        self.lock, self.pending, self.signed = threading.Lock(), {}, {}

    def _sweep(self) -> None:
        now = self.clock()
        self.pending = {k: v for k, v in self.pending.items() if v["until"] > now}
        self.signed = {k: v for k, v in self.signed.items() if v["until"] > now}

    def begin(self) -> tuple[str, dict]:
        """(a new session id, what the page shows: the code to type and where)."""
        full = signin.SignInError("Too many people are signed in to this server at once. Try again later.")
        busy = signin.SignInError("Too many people are signing in to this server at once. Try again in a couple of minutes.")
        # A sign-in begun and not finished may be put out for a newcomer only once it is stale: SAFE_SECONDS old.
        stale = lambda: [held for held, wait in self.pending.items() if self.clock() - wait["began"] >= SAFE_SECONDS]      # noqa: E731
        with self.lock:                                  # looked at before GitHub is asked for anything
            self._sweep()
            if len(self.signed) >= MAX_SESSIONS:
                raise full
            if len(self.pending) + len(self.signed) >= MAX_SESSIONS and not stale():
                raise busy
        found = signin.begin(self.client_id, self.opener)
        with self.lock:
            # Full: the oldest stale sign-in is let go, and this one has its place. Whoever was part-way through it
            # is told it has lapsed, and begins again. Nobody signed in is ever put out, and nobody in the first
            # SAFE_SECONDS of signing in: if no place can be had (the house filled while GitHub was asked), the
            # newcomer is turned away.
            while len(self.pending) + len(self.signed) >= MAX_SESSIONS and (old := stale()):
                del self.pending[min(old, key=lambda held: self.pending[held]["began"])]
            if len(self.signed) >= MAX_SESSIONS:
                raise full
            if len(self.pending) + len(self.signed) >= MAX_SESSIONS:
                raise busy
            sid = secrets.token_urlsafe(32)
            self.pending[sid] = {"device_code": found["device_code"], "interval": found["interval"], "asked": self.clock(), "began": self.clock(),
                                 "until": self.clock() + found["expires_in"]}
        return sid, {k: found[k] for k in ("user_code", "verification_uri", "interval", "expires_in")}

    def check(self, sid: str | None) -> str:
        """Has this session's person approved yet? "signed_in", "waiting", "refused" or "expired". GitHub is asked no
        more often than it said to be."""
        with self.lock:
            self._sweep()
            if sid in self.signed:
                return "signed_in"
            wait = self.pending.get(sid)
            if wait is None:
                return "expired"
            if wait.get("asking") or self.clock() - wait["asked"] < wait["interval"]:
                return "waiting"
            wait["asked"], wait["asking"] = self.clock(), True      # one asking of GitHub at a time for a session
        try:
            how, token, lasts = signin.finish(self.client_id, wait["device_code"], self.opener)
            mine, verdict = None, ""
            if how == signin.OK and self.let_in:             # who they are is known: may they come in?
                with self.lock:
                    still = self.pending.get(sid) is wait
                if still:
                    mine = self.make(token)
                    try:
                        verdict = "" if self.standing(mine) in LET_IN[self.let_in] else "not_allowed"
                    except Exception:  # noqa: BLE001  GitHub would not say: nobody comes in on a guess
                        verdict = "unchecked"
        finally:
            wait["asking"] = False
        with self.lock:
            if self.pending.get(sid) is not wait:        # signed out, or begun afresh, while GitHub was being asked: the token is let go
                return "expired"
            if how == signin.OK:
                self.pending.pop(sid, None)
                if verdict:                              # the token goes with `mine`: nothing of theirs is kept
                    return verdict
                self.signed[sid] = {"projects": mine if mine is not None else self.make(token), "until": self.clock() + min(SESSION_SECONDS, lasts or SESSION_SECONDS)}
                return "signed_in"
            if how == signin.SLOW:
                wait["interval"] = min(60, wait["interval"] + 5)
            if how in (signin.EXPIRED, signin.REFUSED):
                self.pending.pop(sid, None)
                return how
        return "waiting"

    def projects_for(self, sid: str | None):
        with self.lock:
            self._sweep()
            held = self.signed.get(sid)
            return held["projects"] if held else None

    def out(self, sid: str | None) -> None:
        with self.lock:
            self.pending.pop(sid, None)
            self.signed.pop(sid, None)


def handler(projects: Projects | None, page: bytes, signins: SignIns | None = None, site: Site | None = None, callers: Callers | None = None):
    site = site or Site()
    callers = callers or (Callers() if site.hosted else None)

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version, sys_version = "factory", ""      # it does not say what it is built with
        timeout = 30 if site.hosted else None            # a hosted server does not wait for ever on a caller who says nothing

        def _sid(self) -> str | None:
            try:
                found = http.cookies.SimpleCookie(self.headers.get("Cookie") or "").get(site.cookie)
            except http.cookies.CookieError:
                return None
            return found.value if found else None

        def _mine(self) -> Projects | None:
            """Whose `Projects` this request is answered from: the server's own, or the signed-in person's."""
            return projects if signins is None else signins.projects_for(self._sid())

        def _json(self, code: int, body: dict, cookie: str | None = None) -> None:
            self._cookie = cookie
            self._send(code, "application/json; charset=utf-8", json.dumps(body).encode())

        def _send(self, code: int, kind: str, body: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if getattr(self, "_cookie", None) is not None:      # a session's name: not for the page's script, and only for this site
                self.send_header("Set-Cookie", f"{site.cookie}={self._cookie}; Path=/; HttpOnly; SameSite=Strict" + ("; Secure" if site.hosted else "")
                                 + ("" if self._cookie else "; Max-Age=0"))
                self._cookie = None
            if site.hosted:                              # this address is only ever https
                self.send_header("Strict-Transport-Security", "max-age=31536000")
            # The page runs its own script and styles and fetches only from this server.
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):                                # noqa: N802
            # This server is for the machine it runs on, or hosted for its one address. A page on another site that
            # names it by another address is turned away.
            if site.hosted and self.path == "/healthz":      # the proxy in front asks by number whether it is up: told that, and nothing else
                return self._send(200, "text/plain; charset=utf-8", b"ok\n")
            if not site.named(self.headers.get("Host")):
                return self._send(403, "text/plain; charset=utf-8", b"This server answers at its own address only.\n" if site.hosted else b"This server answers on this machine only.\n")
            if self.path.split("?", 1)[0] in ("/", "/index.html"):
                return self._send(200, "text/html; charset=utf-8", page)
            mine = self._mine()
            if mine is None:
                # A server people sign in to, and this person has not: it says so, and nothing else.
                if self.path.split("?", 1)[0].rstrip("/") == "/api/v1/me":
                    return self._json(200, {"login": None, "where": "sign-in", "may": [], "sign_in": True, "signed_in": False, "let_in": signins.let_in or None,
                                            "factory_version": __version__, "read_only": True})
                return self._json(401, {"error": "Sign in with GitHub to see this.", "sign_in": True})
            try:
                code, body = answer(mine, self.path, self.headers)
                if signins is not None and self.path.split("?", 1)[0].rstrip("/") == "/api/v1/me":
                    body = {**body, "where": "sign-in", "sign_in": True, "signed_in": True}
            except Exception as e:  # noqa: BLE001  whatever went wrong, the page is told in words
                code, body = 503, {"error": f"The factory could not work that out ({type(e).__name__}). Try reading again."}
            self._send(code, "application/json; charset=utf-8", json.dumps(body).encode())

        def do_POST(self):                               # noqa: N802
            # Deciding. Only from this server's own page: the address must be this machine's, the request must say
            # it comes from this page's own origin, and it must carry a header that a page on another website
            # cannot send without asking first (which this server never grants).
            if not site.own_page(self.headers.get("Host"), self.headers.get("Origin")) or self.headers.get("X-Factory") != "decide" \
                    or not (self.headers.get("Content-Type") or "").startswith("application/json"):
                return self._send(403, "application/json; charset=utf-8", b'{"error": "Only this server\'s own page may decide."}')
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 <= length <= 4096:
                return self._send(400, "application/json; charset=utf-8", b'{"error": "The request could not be read."}')
            sent, where = self.rfile.read(length), self.path.split("?", 1)[0].rstrip("/")
            if signins is not None and where in ("/api/v1/sign-in", "/api/v1/sign-in/check", "/api/v1/sign-out"):
                try:
                    if where == "/api/v1/sign-in":
                        if callers is not None and not callers.allow(caller(self.headers.get("X-Forwarded-For"), self.client_address[0])):
                            return self._json(429, {"error": "Too many sign-ins were begun from where you are. Try again in ten minutes."})
                        signins.out(self._sid())
                        sid, show = signins.begin()
                        return self._json(200, show, cookie=sid)
                    if where == "/api/v1/sign-out":
                        signins.out(self._sid())
                        return self._json(200, {"signed_in": False}, cookie="")
                    return self._json(200, {"state": signins.check(self._sid())})
                except signin.SignInError as e:
                    return self._json(503, {"error": str(e)})
                except Exception as e:  # noqa: BLE001
                    return self._json(503, {"error": f"The sign-in could not be done ({type(e).__name__}). Try again."})
            mine = self._mine()
            if mine is None:
                return self._json(401, {"error": "Sign in with GitHub first.", "sign_in": True})
            try:
                code, body = act(mine, self.path, self.headers, sent)
            except Exception as e:  # noqa: BLE001  it may or may not have been sent: say so, never just hang up
                code, body = 409, {"error": f"Something went wrong here ({type(e).__name__}), so it is not known whether this was done. Look on GitHub before trying again.", "not_known": True}
            self._send(code, "application/json; charset=utf-8", json.dumps(body).encode())

        def log_message(self, *args):                    # quiet: the terminal is for the address and for failures
            pass
    return Handler


def find_token(environ, run=subprocess.run) -> str:
    """The GitHub access to read with: GITHUB_TOKEN, or the one `gh` is signed in with. Never printed."""
    token = environ.get("GITHUB_TOKEN") or ""
    if not token:
        try:
            token = run(["gh", "auth", "token"], capture_output=True, text=True, timeout=20).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            token = ""
    return token if re.fullmatch(r"[!-~]+", token) else ""


def find_project(environ, run=subprocess.run) -> str:
    """OWNER/REPO: GITHUB_REPOSITORY, or the `origin` of the checkout this was started in."""
    named = environ.get("GITHUB_REPOSITORY") or ""
    if not named:
        try:
            url = run(["git", "remote", "get-url", "origin"], capture_output=True, text=True, timeout=20).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            url = ""
        found = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?/?$", url)
        named = found.group(1) if found else ""
    return named if PROJECT.fullmatch(named) else ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="See your factory: its lines, and what is on them now. Runs on this machine only.")
    parser.add_argument("--repo", default="", help="OWNER/REPO (default: GITHUB_REPOSITORY, or this checkout's origin)")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--no-open", action="store_true", help="do not open the browser")
    parser.add_argument("--decide", action="store_true", help="allow deciding from the page: merging a change that has passed, releasing what a gate holds, giving a request the go-ahead. "
                        "Each is done on GitHub as you, after you confirm it. Without this the app only looks.")
    parser.add_argument("--sign-in", metavar="CLIENT_ID", default="", help="have each person sign in with GitHub (its device flow) and use THEIR access, in place of "
                        "this machine's own. CLIENT_ID is the public client id of a GitHub App with device flow enabled, installed on the repository. No secret is needed.")
    parser.add_argument("--hosted", metavar="ADDRESS", default=os.environ.get("FACTORY_HOSTED", ""), help="host it for a team at https://NAME, behind a proxy that holds the certificate "
                        "and sets X-Forwarded-For. Needs --sign-in. Only people GitHub lets write to the project are let in (see --let-in).")
    parser.add_argument("--let-in", choices=sorted(LET_IN), default=os.environ.get("FACTORY_LET_IN") or "write", help="with --hosted: whom to let in, by what GitHub lets them do on "
                        "the project (default: write). `read` on a public project lets in anybody with a GitHub account.")
    parser.add_argument("--keep", metavar="WHERE", default=os.environ.get("FACTORY_KEEP", ""), help="with --hosted: where to keep the project's history so that a restart does not "
                        "begin from nothing: a directory on a disk that stays, or s3://BUCKET/PREFIX (docs/HOSTING.md)")
    parser.add_argument("--bind", metavar="IP", default="", help="with --hosted: the address to listen on (default: every address). Without --hosted the app listens on 127.0.0.1 only.")
    args = parser.parse_args(argv)
    args.sign_in = args.sign_in or os.environ.get("FACTORY_SIGN_IN", "")
    args.decide = args.decide or os.environ.get("FACTORY_DECIDE", "") == "1"
    if args.let_in not in LET_IN:
        print("FACTORY_LET_IN is `write` or `read`.", file=sys.stderr)
        return 2
    try:
        site = Site(args.hosted)
    except ValueError:
        print("--hosted takes the https address people will use, such as https://floor.example.com, with nothing after the name.", file=sys.stderr)
        return 2
    if args.bind and not site.hosted:
        print("--bind goes with --hosted. Without it the app is for this machine only, and listens only there.", file=sys.stderr)
        return 2
    if args.keep and not site.hosted:
        print("--keep goes with --hosted. On your own machine the history is already kept, in your cache directory.", file=sys.stderr)
        return 2
    if site.hosted and not args.sign_in:
        print("--hosted needs --sign-in: a hosted server has no access of its own, and each person uses theirs.", file=sys.stderr)
        return 2
    project = args.repo if PROJECT.fullmatch(args.repo or "") else find_project(os.environ)
    if args.sign_in and not signin.CLIENT_ID.fullmatch(args.sign_in):
        print("--sign-in takes the client id of a GitHub App (it starts with Iv), not a secret or a token.", file=sys.stderr)
        return 2
    token = "" if args.sign_in else find_token(os.environ)
    if not project:
        print("Which project? Give --repo OWNER/REPO, or run this inside a checkout of it.", file=sys.stderr)
        return 2
    if not token and not args.sign_in:
        print("No GitHub access found: sign in with `gh auth login`, or set GITHUB_TOKEN to a token that can read the repository.", file=sys.stderr)
        return 2
    history = None
    if args.keep:
        try:
            keeper = keep.keeper(args.keep, os.environ)
        except keep.KeepError as e:
            print(str(e), file=sys.stderr)
            return 2
        said = lambda text: print(f"Keeping: {text}", file=sys.stderr, flush=True)      # noqa: E731
        history = kept_history.History(keeper=keeper, name=keep.name_for(project), say=said)
        print(f"The history is kept in {keeper}: " + ("what was kept has been read back." if history.reading else "nothing was kept there yet, or it could not be read."), flush=True)
    try:
        server = http.server.ThreadingHTTPServer((args.bind or ("0.0.0.0" if site.hosted else "127.0.0.1"), args.port),
                                                 handler(None, PAGE.read_bytes(), SignIns(args.sign_in, project, args.decide, let_in=args.let_in if site.hosted else "", history=history), site) if args.sign_in
                                                 else handler(Projects({project: token}, deciding=args.decide), PAGE.read_bytes()))
    except OSError:
        print(f"Port {args.port} cannot be listened on here: give another with --port.", file=sys.stderr)
        return 2
    address = f"http://127.0.0.1:{args.port}/"
    if site.hosted:
        print(f"The factory app for {project} is hosted at https://{site.host}/ (listening on port {args.port}). It has no access of its own: each person signs in with "
              f"GitHub and it reads{' and decides' if args.decide else ''} as them. Let in: those GitHub lets {args.let_in} to the project.", flush=True)
    else:
        print(f"The factory app for {project} is at {address}  (this machine only; Ctrl-C stops it)")
    if site.hosted:
        pass
    elif args.sign_in:
        print(f"Started {datetime.datetime.now().strftime('%H:%M')}. It has no access of its own: each person signs in with GitHub on the page, and it reads"
              + (" and decides" if args.decide else "") + " as them.")
    else:
        print(f"Started {datetime.datetime.now().strftime('%H:%M')}. It reads GitHub with your access" + (", and with --decide it will release what is held or give a go-ahead "
          "when you press and confirm it on the page: as you, on GitHub." if args.decide else " and changes nothing."))
    if not args.no_open and not site.hosted:
        threading.Timer(0.4, lambda: webbrowser.open(address)).start()
    if site.hosted:                                      # a container is stopped with SIGTERM: stop cleanly, at once
        signal.signal(signal.SIGTERM, lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
