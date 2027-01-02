#!/usr/bin/env python3
"""Open Factory Floor's API and its app, run on your own machine: see what your factory is, and what it is doing.

    python3 -m factory.app --repo OWNER/REPO [--port 8787] [--no-open]      (signed in with `gh`)

It starts a small web server on this machine only and opens the app in your browser. The app is one page; it draws
the factory's floor (what comes in, the front door every change passes, each release line with its stations) and
puts today's work on it. docs/APP.md. The app talks to the API below and to nothing else. docs/API.md.

    GET /api/v1/me                                   who is asking, and what they may do
    GET /api/v1/projects                             the projects this server answers for
    GET /api/v1/projects/OWNER/REPO/open             all a page needs to show a project, in one answer (opening)
    GET /api/v1/projects/OWNER/REPO/describe         what the factory is (describe.py)
    GET /api/v1/projects/OWNER/REPO/state            what it is doing now (status.py)
    GET /api/v1/projects/OWNER/REPO/history          what happened lately, as steps a picture can replay
    GET /api/v1/projects/OWNER/REPO/cost             what the factory cost to run this week (cost.py), when a person asks
    GET /signin/start, /signin/callback              a hosted server's one-click sign-in: off to GitHub, and back (signin.py)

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
import calendar
import collections
import concurrent.futures
import contextlib
import datetime
import hashlib
import hmac
import html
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
import urllib.parse
import urllib.request
import webbrowser

from . import __version__, config, cost, decide, describe, hoppers, keep, kept, kms, review_gate, served, signin, status, stay, themes
from . import history as kept_history

PROJECT = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}")
ROUTE = re.compile(r"/api/v1/projects/(?P<project>[^/]+/[^/]+)/(?P<what>open|describe|state|history|access|cost|my-requests|version|keys|settings)")
PAGE = pathlib.Path(__file__).with_name("app_page.html")
# The fonts the page's Transit drawing is set in, shipped with the app (factory/fonts, each beside its licence) and
# served by it at /fonts/NAME: these names and no others, so that no other file can ever be asked for this way. The
# page loads nothing from anywhere else; a font that is missing is a 404, and the page falls back to the system's.
FONTS = pathlib.Path(__file__).with_name("fonts")
# THE PAGES ARE STRICT (from 0.141.0). Every page this server sends runs only script, and uses only styles, that are
# files from this server itself: no inline script, no inline event handler, no style attribute and no <style> in a
# page, and a policy that refuses them. The floor's page is still written as one file (app_page.html, which the
# tests read); the server serves its scripts and styles as files of their own (`as_files`), each named by a digest
# of what it holds, so a page can only ever load the very code it was made with. tests/test_strict_pages.py fails if
# an inline script, an inline handler, a style attribute or a looser policy comes back.
STRICT_POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src data:; font-src 'self'; "
                 "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
INLINE = re.compile(rb"<(script|style)>(.*?)</\1>", re.S)
KINDS = {"js": "text/javascript; charset=utf-8", "css": "text/css; charset=utf-8"}


def as_files(page: bytes) -> tuple[bytes, dict[str, tuple[bytes, str]]]:
    """The page with each of its scripts and styles taken out into a file of its own, in the same place and order:
    (the page, {"/page/DIGEST.js" or ".css": (what it holds, its type)}). A blocking <script src> runs where its
    inline script ran, and a <link> applies where its <style> did, so the page behaves exactly as it was written."""
    files: dict[str, tuple[bytes, str]] = {}

    def out(found) -> bytes:
        kind = "js" if found.group(1) == b"script" else "css"
        name = f"/page/{hashlib.sha256(found.group(2)).hexdigest()[:24]}.{kind}"
        files[name] = (found.group(2), KINDS[kind])
        return (f'<script src="{name}"></script>' if kind == "js" else f'<link rel="stylesheet" href="{name}">').encode()
    return INLINE.sub(out, page), files
FONT_FILES = ("InterVariable.woff2", "IBMPlexMono-Variable.woff2")
KEPT_SECONDS = 300               # how long an answer worked out from GitHub is handed out again. A reading of a busy
                                 # project is several hundred requests, and a person has 5,000 an hour for everything
# (0.145.0) HOW OLD A READING MAY BE is the server's to decide (kept_for), from how busy the project is and what a
# reading of it costs: a project where something happened in the last hour is read again after QUICK_SECONDS; one
# where nothing has happened for a day, after QUIET_SECONDS; anything between, KEPT_SECONDS. Never so often that
# readings of one project by one person would spend more than READING_SHARE of the hourly allowance, at what the
# last one cost: a reading that GitHub answers "not modified" costs nothing, one that has to read everything does.
# WHAT IS KEPT IS FOR SHOWING: no deciding route decides on a kept reading alone (decide.py, "what is decided on").
QUICK_SECONDS, QUIET_SECONDS, READING_SHARE = 60, 900, 0.2
LOG_MOST = 500                   # characters of one line in the log (log_line)
VERSION_EVERY = 2                # one session's "has it changed?" is answered at most this often; sooner, from memory
COST_SECONDS = 3600              # how long a cost report is handed out again: it is several hundred questions to GitHub, sometimes far more
COST_DAYS = 7                    # how far back the app's cost report looks
COST_WAIT = 20                   # how long an ask waits for a report being worked out before it says "still working": shorter than any proxy waits
LOOK = "look"                    # what anybody may do
ASKED_SECONDS = 900              # how long the same thing is not asked of GitHub a second time from here
WRITE_OFF = "Write access is switched off for this project on this floor."      # (0.160.29) said wherever the floor, not GitHub, keeps a project read only
NO_KEYS = "AI keys are not kept on this floor."
DECIDE = "decide"                # merge what has passed, release what is held, give a go-ahead: only when the app was started to allow it,
                                 # and only for someone GitHub lets write to the project (decide.py)
ACT = re.compile(r"/api/v1/projects/(?P<project>[^/]+/[^/]+)/(?P<what>release|go-ahead|merge|send-back|review|bin|unbin|keys|requests-most|settings)")
BODY_SECONDS = 30                # time a keyed caller of the request door has to send its body
REQUESTS = re.compile(r"/api/v1/projects/(?P<project>[^/]+/[^/]+)/requests/?")      # the request door (intake.py), with --intake
JOB = re.compile(r"/api/v1/projects/(?P<project>[^/]+/[^/]+)/requests/(?P<number>[1-9][0-9]{0,8})(?P<cancel>/cancel)?/?")    # a request it filed
# The Request page's own routes (intake.Page), a person's and never a key's: send one, or cancel one of theirs. Each is
# a deciding route, matched only after the deciding checks and the sign-in, and only these read a body as large as a brief.
ASKS = re.compile(r"/api/v1/projects/(?P<project>[^/]+/[^/]+)/my-requests(?:/(?P<number>[1-9][0-9]{0,8})/(?P<what>cancel|send-back|accept|talk|go))?")
# The conversation before building (intake.Talks), read by short polls: what is new since a turn and a character.
TALK_READ = re.compile(r"/api/v1/projects/(?P<project>[^/]+/[^/]+)/my-requests/(?P<number>[1-9][0-9]{0,8})/talk")
PICTURES = re.compile(r"/api/v1/projects/(?P<project>[^/]+/[^/]+)/my-requests/(?P<number>[1-9][0-9]{0,8})/pictures")
CHANGE_PICTURES = re.compile(r"/api/v1/projects/(?P<project>[^/]+/[^/]+)/changes/(?P<number>[1-9][0-9]{0,8})/pictures")      # of the exact version `head` names
PICTURES_NOTED_SECONDS = 3600     # how long the fingerprints of the pictures a person was given are kept, for the note of their decision
LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")
# A hosted server's own address: https, a name (not a bare number), nothing after it. The proxy in front holds the certificate.
ADDRESS = re.compile(r"https://((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?(?::\d{1,5})?)/?")
LET_IN = {"write": ("admin", "write"), "read": ("admin", "write", "read")}      # whom a hosted server lets in, by their standing on the project
MAX_PROJECTS = 50                # how many projects one hosted server answers for at most: the door asks GitHub about each, for each person
REFUSED_SECONDS = 60             # how long a "no" (or no answer) about one project is not asked of GitHub again for one person
# Where the page sends somebody whose project has no factory file yet: the setup guide. Whoever runs a floor may
# name their own (--setup-guide, or FACTORY_SETUP_GUIDE): an https address, refused at start if it is not one.
SETUP_GUIDE = "https://openfactoryfloor.org/guides/setup/"
# A FLOOR WHOSE PROJECTS ARE RECORDS IN ITS STORE (FACTORY_PROJECTS=store, `--projects store`: served.Listed). It has
# no list to walk, so its door asks GitHub which repositories each person can reach (factory/reach.py) and asks
# about those. `build` loads that module for such a floor alone, and hands it to the floor's door: a floor given a
# fixed list, the server on your own machine, and anything started without the setting never load it
# (tests/test_reach.py keeps it so).
ROOMS_KEPT = 500                 # listed: the most projects' Rooms (and kept places) one copy keeps in memory at once (OnDemand)
NOT_SERVED = "None of the projects you can reach on GitHub is served by this floor, so you have been signed out."
NOT_SERVED_HERE = "None of your projects is on this floor."
NOT_SERVED_LINK = "Add a project"      # the words of the link FACTORY_NOT_SERVED_LINK names, when it is given
MORE = "Show more projects"      # the page's button for the listing's next page (`more`, `next`), a listed floor's alone
# A listed floor's listing is worked out A PAGE AT A TIME, walking the repositories GitHub says the person can reach,
# in GitHub's order, from where the last page stopped (Floors.page). One page stops at whichever comes first:
PAGE_PROJECTS = 50               # projects the person is let in to, found (app.PAGE is the page itself)
PAGE_EXAMINED = 300              # repositories looked at: one read of the store's list for each (served.Listed keeps each five seconds)
PAGE_ASKED = 100                 # projects asked about with the person's own access (`_let_in`: one question to GitHub each, unless kept)
# (0.144.0) The repositories listing (Floors.available): how long one person's is kept, and on a listed floor how many
# repositories' records it reads at most (one read of the store's list each; served.Listed keeps each five seconds).
LISTING_SECONDS = 600
LISTING_CHECKED = 300
LISTING_AGAIN_SECONDS = 60       # (0.145.1) "Look again" lets go of the kept listing only once it is this old
SIGN_IN_ROUNDS = 3               # at sign-in, pages walked at most to find ONE project the person is let in to (Floors._door_listed)
NONE_SECONDS = 5                 # listed: a sign-out on "none" rests on a walk of every candidate begun at most this long before (served.CACHE_SECONDS: the list's own memory)
FLOORS_KEPT = 200                # listed: a person's floors kept at most, the least recently used let go first (they are made again when wanted)
CURSOR = re.compile(r"([1-9][0-9]{0,3})\.([0-9a-f]{12})")      # `next`: where the next page starts, and which list it is a place in (Floors._position)
BAD_CURSOR = "That is not a place in the list of your projects. Ask for the list again from the start."
STALE_CURSOR = "The list of repositories you can reach on GitHub has changed since that page. Ask for the list again from the start."
NOT_YET = "None of your projects was found on this floor. Nothing was signed in."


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


# A cookie's value as RFC 6265 has it: printable ASCII but for the double quote, comma, semicolon and backslash, or the
# same between double quotes (kept as sent, quotes and all).
COOKIE_VALUE = re.compile(r'[\x21\x23-\x2B\x2D-\x3A\x3C-\x5B\x5D-\x7E]*|"[\x21\x23-\x2B\x2D-\x3A\x3C-\x5B\x5D-\x7E]*"')


def cookies_sent(lines) -> dict:
    """The cookies a request sent, read strictly: {name: value}. `lines`: each Cookie header as sent (several are read
    as one; on AWS Lambda the cookies arrive as a list, joined into one header: on_lambda.as_request). Every cookie
    this server reads is read through here, and nowhere else.

    Split exactly at `;`; each part at its first `=`; spaces and tabs around a name and a value trimmed; a part with
    no `=`, or no name, skipped. Names are matched exactly, capitals and all, and nothing inside a value is ever
    looked at as a name. A name sent MORE THAN ONCE counts as not sent at all, whatever each says. A value that is
    not a cookie's value (COOKIE_VALUE) counts as not sent either; a quoted one is kept as sent, quotes and all."""
    seen, twice = {}, set()
    for line in lines or ():
        for part in str(line).split(";"):
            name, equals, value = part.partition("=")
            name, value = name.strip(" \t"), value.strip(" \t")
            if not equals or not name:
                continue
            if name in seen:
                twice.add(name)
            seen[name] = value
    return {name: value for name, value in seen.items() if name not in twice and COOKIE_VALUE.fullmatch(value)}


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


class NotYet(CannotAnswer):
    """There is no reading to show yet, and one is being made: asking again shortly will have it (`reading` in the
    answer says so to the page). Only a server that leaves its readings to be done later says this (shared.py)."""


class NotSetUp(CannotAnswer):
    """The project can be read, and has no factory file on its default branch: it is not set up yet (`not_set_up`
    in the answer says so to the page, with the setup guide). Only ever said after the door has let somebody in."""


class SignedOut(Exception):
    """GitHub says no to this person on every project here, so their sign-in was ended. The message is safe to show.
    `ended` is what the answer tells the page about why."""
    ended = "no_access"


class NotServed(SignedOut):
    """Listed: none of the projects this person can reach on GitHub is served here (or GitHub lets them in to none of
    those that are), every answer a definite one, so their sign-in was ended."""
    ended = "not_served"


class BadCursor(Exception):
    """(Listed.) `after` names no place in this person's list of projects (`stale`: one in a list that has changed
    since). The message is safe to show."""

    def __init__(self, message: str, stale: bool = False):
        super().__init__(message)
        self.stale = stale


# (Listed.) What the door holds of the repositories GitHub says a person can reach, for KEPT_SECONDS: when it was
# asked; the candidates (reach.Candidate), in GitHub's order, NOT yet held to the store's list or asked about; whether
# GitHub's list was cut (reach.Reach.more); whether it was asked afresh before a possible sign-out; a short digest of
# the whole list (a page's `next` names it, so that a place in one list is never taken as a place in another); and
# each candidate's place, by its name in small letters.
# (0.144.0) And the accounts the app is installed on that GitHub lists for the person (reach.Reach.accounts): for the
# repositories listing alone (Floors.available), never for the door.
Hint = collections.namedtuple("Hint", "when candidates cut fresh digest index accounts installations", defaults=((), ()))


NO_ACCESS = "GitHub no longer lets you in to any project here, so you have been signed out."


def who(headers) -> dict:
    """Who is asking, and what they may do. On your own machine that is you, and you may look.

    This is the one place a hosted server changes: it reads a sign-in from the request, and answers with that
    person and what they may do (`may`: look, and later the things a person with deciding access may do). Every
    route asks it, so a route added later cannot forget to."""
    return {"login": None, "where": "local", "may": [LOOK]}


def setup_guide(address: str) -> str:
    """The setup guide's address as given (FACTORY_SETUP_GUIDE), or ValueError: https, a name, no user name or
    password in it, nothing but printable ASCII (no spaces, no unseen characters, no backslash), at most 500
    characters. The default when nothing is given."""
    if not address:
        return SETUP_GUIDE
    if len(address) > 500 or not all(0x21 <= ord(c) <= 0x7e and c != "\\" for c in address):
        raise ValueError(address)
    try:
        found = urllib.parse.urlsplit(address)
        found.port                                       # (a port that is not a number is refused here)
    except ValueError:
        raise ValueError(address) from None
    if found.scheme != "https" or not found.hostname or "@" in found.netloc:
        raise ValueError(address)
    return address


# (0.144.0) The floor's GitHub App, by its slug (FACTORY_APP_SLUG): GitHub's own pattern, and used for one link alone,
# `install_page`. And the account service's setup page (FACTORY_ACCOUNT): https, one host, no query or fragment, the
# repository added only as a hint (`?repository=OWNER/REPO`, by the page): the account service checks everything itself.
APP_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def install_page(slug: str) -> str:
    """GitHub's page for installing the app on another account: the one link the slug is used for."""
    if len(slug) > 100 or not APP_SLUG.fullmatch(slug):
        raise ValueError(slug)
    return f"https://github.com/apps/{slug}/installations/new"


def account_page(address: str) -> str:
    """FACTORY_ACCOUNT as given, or "" when none is: checked as the setup guide's address is (`setup_guide`), and with
    no query or fragment either (the page adds the repository as the query). ValueError otherwise."""
    if not address:
        return ""
    setup_guide(address)
    found = urllib.parse.urlsplit(address)
    if found.query or found.fragment or "?" in address or "#" in address:
        raise ValueError(address)
    return address


def not_served_link(address: str) -> str:
    """FACTORY_NOT_SERVED_LINK as given, or "" when none is: checked exactly as the setup guide's address is
    (`setup_guide`), and ValueError for anything that address may not be. There is no default."""
    return setup_guide(address) if address else ""


def github_login(token: str, opener=urllib.request.urlopen) -> dict | None:
    """Whose access this is, as GitHub names them: {"login", "name"}, and "id", the account's number, where GitHub gives it.
    None when GitHub will not say. One request."""
    req = urllib.request.Request(f"{review_gate.API}/user", headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                                                       "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "factory"})
    try:
        with opener(req, timeout=30) as resp:
            found = json.loads(resp.read())
    except (OSError, ValueError, http.client.HTTPException) as e:
        if isinstance(e, urllib.error.HTTPError):
            e.close()                                    # nothing of it is read: nothing is left open
        return None
    login = found.get("login") if isinstance(found, dict) else None
    return {"login": login, "name": " ".join(str(found.get("name") or "").split())[:80] or None,
            **({"id": found["id"]} if type(found.get("id")) is int else {})} if isinstance(login, str) and login else None


# What a person's standing on the repository lets them do there, in GitHub's own terms. Deciding from the app
# (releasing what is held, giving a go-ahead) will be for those GitHub lets write: the app will act AS them, so
# GitHub enforces it; this only says what to expect.
STANDINGS = (("admin", "admin"), ("maintain", "write"), ("push", "write"), ("triage", "read"), ("pull", "read"))


def every_one(serving) -> tuple:
    """WALKING EVERY PROJECT THIS SERVER SERVES: the one way to, for the few places that must (each is marked "A
    WALK" where it is done). Only the fixed list given at start (served.Fixed) can be walked. A list kept in the
    store (served.Listed) cannot: the store finds a record only by its name. So anything else is refused here, out
    loud (TypeError), and never walked as if it were empty: each walk is one that a server serving the listed
    projects must put something of its own in place of. Whether ONE project is served is asked with
    `serving.has(project)`, never by walking."""
    if type(serving) is not served.Fixed:
        raise TypeError("Only the fixed list of projects given at start can be walked; this walk has not been made for any other.")
    return serving.names


def log_line(text) -> None:
    """One line in the server's log, whatever it is given: what does not print (a line break, a control or a
    direction character) is a space, and it is LOG_MOST characters at most. So nothing said there can look like
    another line."""
    print("".join(c if c.isprintable() else " " for c in str(text)[:LOG_MOST]), file=sys.stderr, flush=True)


def kept_name(entry) -> str:
    """(A listed floor.) What everything kept for a project is kept under, in the store and in memory: its name in
    small letters and GitHub's number for the repository its record is for, `owner/repo#123456789`. `#` is in no
    project's name (PROJECT) and is a plain character the store's names take, so this can never be another
    project's name, and a repository that comes to have the name later (another number) never meets what was kept
    for the one before. The same repository put back under the name (the same number) finds its own again."""
    return f"{entry.id.lower()}#{entry.repo}"


def listed(holder) -> bool:
    """IS THIS A FLOOR WHOSE PROJECTS ARE RECORDS IN ITS STORE? Asked of what was made for one (SignIns, Floors,
    Built: each says so itself, `listed`, and is then given served.Listed). Every place that walks the fixed list
    asks this first and does the listed floor's own thing in its place: never by walking an empty list. Something
    merely handed a served.Listed without being made a listed floor is not one: every walk it reaches still refuses
    out loud (every_one)."""
    return getattr(holder, "listed", False) is True


class OnDemand:
    """One thing for each project a server serves (each project's `Room`; where its history and cost report are
    kept), made by `make(project)` THE FIRST TIME it is wanted, and the same one handed out after. Nothing is made
    for a project the server does not serve (`serving.has`): `get` gives None and `[]` raises KeyError, as a dict
    without it would. Server-wide, and safe from any thread: two people wanting the same project's at the same
    moment get one, made once. A slow making (a history read back from S3) holds up only those waiting for that
    same project, never anybody else's.

    Going over it (`items`, `values`, `for name in`) goes over WHAT HAS BEEN MADE SO FAR, never over the projects
    served: walking those is app.every_one's alone. `name in` says whether it has been made, and makes nothing.

    ONE NAME FOR A PROJECT: the one its entry gives (`serving.has(project).id`). On the fixed list that is the name
    asked for, exactly as given. On a listed floor it is the record's own spelling, whatever capitals the project
    was asked for in, so that one project has one Room (and one kept place, one set of jobs) and never two.

    NOTHING IS LET GO on the fixed list: there is one of each for each project given at start. Where the set of
    projects can grow without end (a listed floor), `most` bounds it: what has been made is kept in the order last
    used, and past `most` the least recently used one is let go. That is only for what can be let go freely: a
    shared.Room, which keeps its jobs, leases, turns, marks and readings in the store and its history and cost
    report in the kept place, and so is made again as it was. A floor that still holds the one let go goes on with
    it (it is not closed, only no longer handed out), and anything it still writes goes to the store as before. An
    addition to the kept history that could not be kept, and was waiting for the next save, is lost with it: the
    history is a cache of GitHub's own account, and the next reading adds it again. (app.Room keeps the newest
    reading and what was asked for in memory alone: it is never bounded.)

    ONE REPOSITORY, ONE OF EACH (`kept`, a listed floor's): what is made is made for the project's record as it is
    now, under `kept_name(entry)` (its name and GitHub's number for the repository), and `make` is handed the
    entry. A record put again for another repository at the same name (another number) gets one of its own, made
    afresh: never the one made for the repository that had the name before."""

    def __init__(self, make, serving, most: int | None = None, kept: bool = False):
        self._make, self._serving, self._most, self._kept = make, serving, most, bool(kept)
        self._lock, self._made, self._making = threading.Lock(), {}, {}      # made: {project: the one made}, oldest used first; making: {project: the lock its making is done under}

    def _used(self, project) -> None:
        """(Bounded only.) The one made for this project was just handed out: it is the most recently used."""
        with self._lock:
            found = self._made.pop(project, None)
            if found is not None:
                self._made[project] = found

    def get(self, project, default=None):
        found = None if self._kept else self._made.get(project)      # (listed: never by the name alone, which another repository may have had)
        if found is not None:
            if self._most is not None:
                self._used(project)
            return found
        entry = self._serving.has(project) if isinstance(project, str) else None
        if entry is None:
            return default
        return self.for_entry(entry)

    def for_entry(self, entry):
        """The one made for this entry (served.Entry, as `serving.has` gave it), made now if it is not yet. A listed
        floor's Room asks its kept places for the very entry it was made for, so the two are for one repository."""
        given = entry if self._kept else entry.id
        project = kept_name(entry) if self._kept else entry.id      # (the fixed list: the very name asked for)
        found = self._made.get(project)
        if found is not None:
            if self._most is not None:
                self._used(project)
            if self._kept and getattr(found, "project", entry.id) != entry.id:
                found.project = entry.id                 # (the record put again in other capitals: its spelling is the project's name from now on)
            return found
        with self._lock:
            found = self._made.get(project)
            if found is not None:
                return found
            making = self._making.setdefault(project, threading.Lock())
        with making:                                     # one making for a project; others wanting the same one wait for it
            found = self._made.get(project)
            if found is None:
                found = self._make(given)
                with self._lock:
                    self._made[project] = found
                    self._making.pop(project, None)
                    while self._most is not None and len(self._made) > self._most:
                        del self._made[next(iter(self._made))]      # the least recently used: let go
        return found

    def __getitem__(self, project):
        found = self.get(project)
        if found is None:
            raise KeyError(project)
        return found

    def made(self) -> dict:
        """What has been made so far, as a dict of its own (a copy: nothing is made by looking)."""
        with self._lock:
            return dict(self._made)

    def __contains__(self, project) -> bool:
        return project in self._made

    def __iter__(self):
        return iter(self.made())

    def __len__(self) -> int:
        return len(self._made)

    def __bool__(self) -> bool:                          # (never taken for "there are none": there is one for every project served, made when wanted)
        return True

    def keys(self):
        return self.made().keys()

    def values(self):
        return self.made().values()

    def items(self):
        return self.made().items()


def kept_for(report, cost=None, quick: float = QUICK_SECONDS, quiet: float = QUIET_SECONDS) -> float:
    """Seconds a reading is handed out again before GitHub is read again (see QUICK_SECONDS). `cost`: what the
    reading cost to make ({"last_reading": {"paid"}, "allowance": {"limit"}}), when known."""
    if not isinstance(report, dict):
        return KEPT_SECONDS
    times = [str(c.get(k) or "") for part in ("open", "accepted", "closed") for c in report.get(part) or [] if isinstance(c, dict)
             for k in ("last", "updated", "ended", "since")]
    times += [str(i.get("when") or "") for ln in report.get("lines") or [] if isinstance(ln, dict) for i in ln.get("recent") or [] if isinstance(i, dict)]
    times += [str(ln["now"].get("when") or "") for ln in report.get("lines") or [] if isinstance(ln, dict) and isinstance(ln.get("now"), dict) and ln["now"].get("what") == "releasing"]
    times = [t for t in times if len(t) >= 19 and t[:4].isdigit()]
    seconds = KEPT_SECONDS
    try:
        made = datetime.datetime.strptime(str(report.get("as_of")), "%Y-%m-%dT%H:%M:%SZ")
        if times:
            idle = (made - datetime.datetime.strptime(max(times)[:19], "%Y-%m-%dT%H:%M:%S")).total_seconds()
            seconds = quick if idle <= 3600 else quiet if idle >= 86400 else KEPT_SECONDS
    except ValueError:
        pass
    return float(max(seconds, afforded(cost)))


def afforded(cost) -> float:
    """The least time between one person's readings of one project, for what the last one cost them (READING_SHARE)."""
    paid = ((cost or {}).get("last_reading") or {}).get("paid") if isinstance(cost, dict) else None
    limit = ((cost or {}).get("allowance") or {}).get("limit") if isinstance(cost, dict) else None
    if type(paid) is int and paid > 0:
        return min(3600.0, paid * 3600 / (READING_SHARE * (limit if type(limit) is int and limit > 0 else 5000)))
    return 0.0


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

    def __init__(self, tokens: dict[str, str], clock=time.monotonic, hub=None, histories=None, start=None, whoami=None, deciding=False, opener=urllib.request.urlopen, room: Room | None = None,
                 entry_of=None, intake: bool = False):
        self.intake = bool(intake)   # the request door is open here (--intake): said by describe
        # GitHub is asked through kept.KeptHub: what it said last time is kept on this machine, and it is asked only
        # whether that changed, which GitHub does not count against the login's hourly allowance.
        # What has happened is kept too (history.py), with the last reading whole: the floor shows at once when
        # the app starts, and GitHub is read behind it. A hub of the caller's own (a test's) keeps nothing on disk.
        own = hub is None            # no hub of the caller's: this is the real thing, reading GitHub with the person's access
        tokens = self.tokens = dict(tokens)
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
        # A listed floor's project (its record in the store, read afresh by `entry_of()`, served.Listed's own short
        # memory between): what GitHub last said of the repository itself, (its number, whether it is public), is
        # held beside the access answer, and the record's rules are applied to it every time the door asks
        # (`_still_let_in`), and that it is still there every time deciding is (`_decides`). None on the fixed list.
        self.entry_of, self.repository = entry_of, None
        self.owner = None            # GitHub's number for the account the repository is in, said with `repository`
        self.pages = {}              # project: the Request page's way for this person (intake.Page), made when first used
        self.versioned = {}          # (0.145.0) project: (when, the last "has it changed?" answer), for VERSION_EVERY

    def _entry(self):
        """(Listed.) The project's record as it is now: its Entry, or None when it is not served. CannotAnswer when
        the store cannot say: never a yes, never a no."""
        try:
            return self.entry_of()
        except served.Unavailable as e:
            raise CannotAnswer(str(e)) from e

    def _decides(self) -> bool:
        """May the deciding buttons be offered here now: the server's own --decide, and on a listed floor the
        project still being served (served.may_decide). What GitHub lets the person do is asked beside it (`access`)."""
        return self.deciding and (self.entry_of is None or served.may_decide(self._entry()))

    def names(self) -> list[str]:
        return sorted(self.hubs)

    def renew(self, token: str) -> None:
        """The person's token was renewed (SignIns): everything asked of GitHub from now on is asked with the new one."""
        for name in self.tokens:
            self.tokens[name] = token
        for gh in [*self.hubs.values(), *self.cost_hubs.values()]:
            if hasattr(gh, "token"):
                gh.token = token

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
            text = gh._request("GET", f"contents/{config.FILE}", accept="application/vnd.github.raw+json")
        except urllib.error.HTTPError as e:
            # GitHub says "not found" both for a file that is not there and for a repository this access cannot
            # read. Only when the repository itself can be read is it the file that is missing: the project is
            # not set up yet. Otherwise, or when that cannot be asked, it is said as it always was (`_ask`).
            if e.code == 404 and self._readable(gh):
                raise NotSetUp(f"No {config.FILE} on the default branch: this project is not set up yet.") from e
            raise
        try:
            return config.parse(text.decode("utf-8", "replace"))
        except config.ConfigError as e:
            raise CannotAnswer(f"The factory file cannot be used: {e}") from e

    @staticmethod
    def _readable(gh) -> bool:
        """Can this access read the repository itself? One small question (usually answered from what is kept)."""
        try:
            return isinstance(gh.get(""), dict)
        except Exception:  # noqa: BLE001  not known is not a yes
            return False

    def _ask(self, project: str, what: str, work) -> dict:
        if project not in self.hubs:
            raise NotFound(project)
        # One reading of GitHub at a time: its hourly allowance is shared. The factory's shape is one small question
        # with a lock of its own, so that drawing the building never waits behind a reading of the week's work.
        with self.lock if what == "report" else self.small:
            held = self.kept.get((project, what))
            if held and self.clock() - held[0] < (self._kept_for(project, held[1]) if what == "report" else KEPT_SECONDS):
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
                if getattr(gh, "kinds", None) and kept.measuring():      # (off unless FACTORY_MEASURE_READINGS=1)
                    self.made_of(project, gh)
            self.kept[(project, what)] = (self.clock(), answer)
            return answer

    def made_of(self, project: str, gh) -> None:
        """(0.143.0) One line in the server's log for each reading: what it was made of, by kind of request (kept.path_kind),
        charged first. ONLY when FACTORY_MEASURE_READINGS is exactly "1" (kept.measuring: a hub counts kinds only then,
        and `_ask` calls this only for a hub that counted some). It names the project read, so it is a measuring aid for
        whoever runs the floor, off by default (docs/APP.md). It changes nothing the floor does or answers."""
        kinds = sorted(gh.kinds.items(), key=lambda kv: (-kv[1][0], -kv[1][1], kv[0]))
        said = ", ".join(f"{kind} {paid}+{free}" for kind, (paid, free) in kinds)
        c = gh.counts
        print(f"Reading of {project}: {c['paid']} charged, {c['free']} free (not modified), {c['asked']} asked; by kind, charged+free: {said}",
              file=sys.stderr, flush=True)

    def cost(self, project: str) -> dict | None:
        """What the last reading of GitHub cost, and what is left of the login's hourly allowance, as far as known."""
        gh = self.hubs.get(project)
        if gh is None or not hasattr(gh, "counts"):
            return None
        return {"last_reading": dict(gh.counts), "allowance": dict(gh.allowance) if gh.allowance else None}

    def _cost_now(self, project: str) -> tuple:
        """Work the cost report out now, with this person's access: (why it could not be, the report, what it cost
        to ask). It never raises: a failure is said in words."""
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
        return why, report, asked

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
            why, report, asked = self._cost_now(project)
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
            report = status.gather(kept.Reading(self.hubs[project]), self._config(project), 7, keep_events=True, remembered=self._settled(project))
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
            self.settled[project] = {c["number"]: (c["updated"], c["events"], kept_one.get("as_of") or "", c.get("commit_authors")) for c in [*(kept_one.get("accepted") or []), *(kept_one.get("closed") or [])]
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
        unserved = False
        try:
            self.standing = self.access(project)["standing"]
            allowed = self.standing in self.room.allowed
            if allowed and self.entry_of is not None:
                # A listed floor: the project's record, as it is now, must still serve what GitHub last said the
                # repository is (its number, and its visibility for `show: public`). Asked of GitHub again as
                # often as the standing is (`access`, kept KEPT_SECONDS). Not served is a no, as GitHub's own no
                # is; a store that cannot be read is not an answer (CannotAnswer, from served.Unavailable).
                allowed = self.repository is not None and served.serves_as(self._entry(), *self.repository)
                unserved = not allowed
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
            if self.entry_of is not None:                # (a listed floor: the record as it is now, against what GitHub said last)
                allowed = self.repository is not None and served.serves_as(self._entry(), *self.repository)
                unserved = not allowed
        if not allowed:
            no = CannotAnswer("GitHub no longer lets you in to this project, so this factory is no longer open to you. Sign out.")
            no.not_served = unserved                     # (a listed floor's record says no: Floors._let_in does not keep that no, as the record's own memory is shorter)
            raise no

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
        if shared and self.clock() - shared[0] < self._kept_for(project, shared[1]) and project not in self.afresh and (not held or shared[0] > held[0]):
            return shared[1]                             # somebody else read it since: GitHub is not asked again
        if held and self.clock() - held[0] < self._kept_for(project, held[1]):
            return held[1]
        old = held[1] if held else self.histories[project].reading
        if project in self.afresh or not isinstance(old, dict) or "as_of" not in old:
            self.afresh.discard(project)
            return self._read(project)
        began, failed, going = self.behind.get(project) or (None, None, False)
        if not going and (began is None or self.clock() - began >= self._kept_for(project, old)):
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
            if held and self.clock() - held[0] < self._kept_for(project, held[1]):
                return held[1]
        began, failed, going = self.behind[project]
        return {**old, "reading": going, "reading_failed": failed}

    # ── how old a reading may be, and "has this project changed?" (0.145.0) ───────────────────────────────────
    def _kept_for(self, project: str, report) -> float:
        """How long a reading is handed out again before the next ask has GitHub read again: the server's to
        decide, never the page's (kept_for). What the reading cost is this person's own last reading's."""
        return kept_for(report, self._last_cost(project, report))

    def _last_cost(self, project: str, report):
        own = (self.kept.get((project, "report")) or (None, None))[1]
        return (report or {}).get("github") if isinstance(report, dict) and report.get("github") else (own or {}).get("github") if isinstance(own, dict) else None

    def version(self, project: str) -> dict:
        """Has this project changed? `version`: an opaque word for the reading this person would be shown now, which
        moves when a newer reading is there to be shown; None when there is none yet to compare (the page asks for
        the state). `reading`: a newer one is being made; `failed`: the last try at one failed (the state says why). Answered from what this server holds, never by asking
        GitHub about the project; the door is the state's own (`_report` asks it), so somebody not let in is
        answered as for a project that does not exist. A reading too old for how busy the project is (kept_for)
        is begun behind the answer, as asking for the state would begin it. One session asks at most once in
        VERSION_EVERY seconds: sooner, it is told what it was told last, from memory."""
        if project not in self.hubs:
            raise NotFound(project)
        last = self.versioned.get(project)
        if last is not None and 0 <= self.clock() - last[0] < self._version_every(last[1]):
            return last[1]
        self._still_let_in(project)
        held = self.kept.get((project, "report"))
        known = held[1] if held else self._known(project)
        if project in self.afresh or not isinstance(known, dict) or "as_of" not in known:
            said = {"version": None, "reading": False, "failed": False}
        else:
            report = self._report(project)
            said = {"version": self._word(project, report), "reading": bool(report.get("reading")), "failed": bool(report.get("reading_failed"))}
        self.versioned[project] = (self.clock(), said)
        return said

    def _known(self, project: str):
        """The latest reading there is when this person has none of their own here."""
        return self.histories[project].reading

    def last_reading(self, project: str) -> dict | None:
        """The last reading there is of a project, for the list of projects, without asking GitHub."""
        return kept_reading(self)

    def _version_every(self, last: dict) -> float:
        return VERSION_EVERY

    def _word(self, project: str, report: dict) -> str:
        """The opaque word for a reading (`version`): the same reading, the same word; a newer one, another. Made from
        the reading's time and number and what GitHub lets this person do, so a reader's and a writer's differ. It
        opens nothing: the server is never given it back, it is only compared by the page that was given it."""
        mark = json.dumps([project, self.standing, report.get("as_of"), report.get("serial")], default=str)
        return hashlib.sha256(mark.encode()).hexdigest()[:20]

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
            if self.entry_of is not None:                # (a listed floor: what its record's rules are applied to, `_still_let_in`)
                self.repository = (said.get("id") if isinstance(said, dict) else None, served.public(said))
                self.owner = (said.get("owner") or {}).get("id") if isinstance(said, dict) and isinstance(said.get("owner"), dict) else None
            return {"project": project, "standing": standing, "archived": archived, "could_decide": could, "merge_kind": decide.merge_kind(said),
                    "deciding": self.deciding, "may": [LOOK, DECIDE] if could and self.deciding else [LOOK]}
        me = self.login() or {}      # asked outside the lock: a slow answer must not hold up drawing the building
        found = self._ask(project, "access", work)
        if self.entry_of is not None:
            # A listed floor: deciding is offered only while the project is served, as it is NOW (what GitHub said is
            # kept for minutes; the record is read afresh). Nothing in the record switches it off (0.160.44): `may`
            # carries deciding when the floor decides and GitHub lets this person write.
            decides, kept = self._decides(), self._entry()
            # (0.160.25) `by_hand`: a record put there by hand has no ending; an account service's always has one
            found = {**found, **({"by_hand": True} if kept is not None and kept.until is None else {}), "deciding": decides, "may": [LOOK, DECIDE] if found["could_decide"] and decides else [LOOK]}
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

    def requests_most(self, project: str) -> int:
        """How many requests this project may have in operation at once (intake.Door._in_operation): its admin's number, else five."""
        from . import intake, store as stores
        try:
            held = self._shared_store().get("requests-most/" + project.lower())
        except stores.StoreError as e:
            raise ValueError("the project's number could not be read") from e
        most = held.value.get("most") if held is not None else None
        return most if type(most) is int and 1 <= most <= intake.IN_OPERATION_MOST else intake.IN_OPERATION

    def set_requests_most(self, project: str, asked: dict) -> dict:
        """Change that number: only an admin of the project, as GitHub says now."""
        from . import intake, store as stores
        if project not in self.hubs:
            raise NotFound(project)
        if not self._decides():
            raise decide.Refused(WRITE_OFF)
        said, _, rights = self._for_keys(project)
        if rights.get("admin") is not True or said.get("archived") is True:
            raise decide.Refused("Only an admin of this project can change this.")
        most = asked.get("most")
        if type(most) is not int or not 1 <= most <= intake.IN_OPERATION_MOST:
            raise decide.Refused(f"Give a whole number from 1 to {intake.IN_OPERATION_MOST}.")
        try:
            self._shared_store().put("requests-most/" + project.lower(), {"most": most})
        except stores.StoreError:
            raise decide.Refused("It could not be saved just now. Try again in a moment.") from None
        return {"most": most}

    def act(self, project: str, what: str, asked: dict) -> dict:
        """Do one thing a person pressed a button for (decide.py), as them, once. Refused unless the app was
        started to allow deciding and GitHub lets this person write. One at a time."""
        if project not in self.hubs:
            raise NotFound(project)
        if not self._decides():                          # (the floor only looks, or the project is no longer served)
            raise decide.Refused(WRITE_OFF + ("" if self.room is not None else " Start the app with --decide to switch it on."))      # (the second to somebody running it for themselves)
        allowed = self.access(project)
        if DECIDE not in allowed["may"]:
            raise decide.Refused("This project is archived on GitHub: nobody can change it." if allowed.get("archived") and allowed.get("standing") in ("admin", "write")
                                 else "You have read only access to this project on GitHub.")
        # The reading and the factory file are taken before the one-at-a-time lock, not inside it: a reading can
        # take a minute, and inside the lock one person's slow reading would hold up everybody else's decisions.
        # It is still the reading it would have been. If anybody's decision had its turn between this reading
        # and this decision's own turn, the reading is taken again inside the lock, as it always was; if nobody's
        # did, nothing was decided from here in between and it is this one. Whether the same thing was already
        # asked for is looked at inside the lock, so two presses of one thing are still one.
        if what == "settings":                           # (not of a change or a release: no reading is needed, and it reads the file itself)
            with self.acting:
                return self._save_settings(project, asked)
        turn = self.turns[0]
        report, cfg, gh = self._report(project), self._config(project), self.hubs[project]
        with self.acting:
            try:
                if self.turns[0] != turn:
                    report, cfg = self._report(project), self._config(project)
                done = self._decide(project, what, asked, report, cfg, gh)
            finally:
                self.turns[0] += 1
        return self._noted(project, gh, done, asked)

    def settings(self, project: str) -> dict:
        """The settings a person may change here as GitHub has them now, and what an open change would make them
        (project_settings.py). `may`: whether this person may save one from here."""
        from . import project_settings
        may = DECIDE in self.access(project)["may"]
        try:
            return {**project_settings.read(self.hubs[project]), "may": may}
        except config.ConfigError as e:
            raise CannotAnswer("The project's settings on GitHub cannot be read as they stand.") from e
        except Exception as e:  # noqa: BLE001  the page goes on showing what it has
            raise CannotAnswer("GitHub could not be read just now.") from e

    def _save_settings(self, project: str, asked: dict) -> dict:
        """One save, in its turn (`act` holds the lock, and has asked whether this person may)."""
        from . import project_settings
        try:
            done = project_settings.save(self.hubs[project], asked.get("want"), asked.get("was"), self.opener)
        except project_settings.Moved:
            self.kept.pop((project, "describe"), None)   # (so that the page is drawn from the file as it is)
            raise
        self.prompt.add(project)                         # they are waiting to see it come through (watch)
        return done

    def _pictures_seen(self, project: str, number: int, head) -> dict | None:
        """The fingerprints this floor took of the pictures it gave this person of exactly this version of a change
        (`_pictures`), or None. Never raises: nothing about pictures may stand in a decision's way."""
        try:
            held = self._shared_store().get(self._pictures_name(project, self.login(), number, head))
            if held is None or not decide.picture_lines(held.value):      # (what cannot be said is not seen: found here, before anything is decided)
                return None
            return held.value
        except Exception:  # noqa: BLE001
            return None

    def _pictures_name(self, project: str, me: dict | None, number: int, head) -> str:
        who = (me or {}).get("id")
        if type(who) is not int and self.room is not None:
            raise ValueError("whose page it was is not known")      # (a floor for one person alone may not know their number)
        return f"pictures/{project.lower()}/{who or 0}/{int(number)}/{head}"

    def _noted(self, project: str, gh, done: dict, asked: dict) -> dict:
        """After a merge, and only where the page had pictures: the note of them, as the person (decide.note_pictures).
        The merge is done whatever becomes of the note; `pictures_noted` says whether it was added."""
        if done.get("did") != "merge" or not (isinstance(asked.get("pictures"), str) and decide.release_gate.SHA.fullmatch(asked["pictures"])):
            return done
        seen = self._pictures_seen(project, done["change"], done["head"]) if asked["pictures"] == done["head"] else None
        try:
            if seen is None and asked["pictures"] == done["head"]:
                raise decide.Refused("what was on the page is not known here now")
            decide.note_pictures(gh, done["change"], done["head"], seen, (self.login() or {}).get("login"), self.opener)
        except Exception:  # noqa: BLE001  the merge is done: whatever goes wrong with its note is said, and no more
            return {**done, "pictures_noted": False}
        return {**done, "pictures_noted": True}

    def _decide(self, project: str, what: str, asked: dict, report: dict, cfg: dict, gh) -> dict:
        """One decision, in its turn (`act` holds the lock), on the reading and the factory file given."""
        of_change = what in ("merge", "send-back", "review", "bin")
        number, line = asked.get("change") if of_change else asked.get("item") if what == "unbin" else asked.get("request"), asked.get("line")
        if (what == "release" and not isinstance(line, str)) or (what != "release" and type(number) is not int):
            raise decide.Refused("Which line?" if what == "release" else "Which change?" if of_change else "Which one?" if what == "unbin" else "Which request?")
        # A send-back, or a review started, is of one version: a new version may be sent back or reviewed at once.
        version = next((c.get("head") for c in report.get("open") or [] if c.get("number") == number), None) if what in ("send-back", "review") else None
        # (0.145.2) A release is of one hold: the hold shown (when the gate held it), so that a later hold on the line
        # may be started at once, and the same one is not started twice while GitHub's list goes on saying "held".
        held = asked.get("held") if what == "release" and isinstance(asked.get("held"), dict) else {}
        if what == "release" and isinstance(held.get("when"), str):
            now = next((ln.get("now") for ln in report.get("lines") or [] if ln.get("line") == line), None) or {}
            version = self._hold(now) if now.get("when") == held["when"] else held["when"]
        mark = (project, "release", line, version) if what == "release" and version else (project, "release", line) if what == "release" \
            else (project, what, number, version) if version else (project, what, number)
        # The reading this is checked against is a few minutes old, and goes on saying "held" or "waiting" after
        # the thing was asked for. Asked once, it is not asked again until GitHub has had time to show it:
        # whether or not GitHub's answer came back.
        before = self.asked.get(mark)
        ago = self.clock() - before if before is not None else self.histories[project].asked_ago(what, mark[2], head=version)      # the note outlives a restart
        if what == "merge" and self._pressed(project, report, "merge", number)[1]:
            ago = None                                   # (0.160.27) read since, and GitHub still has it open: it may be tried again
        if ago is not None and 0 <= ago < ASKED_SECONDS:
            if what == "release":
                raise decide.Refused(f"This was already asked for from here {max(1, round(ago / 60))} minute(s) ago, so the release was not started again. "
                                     "GitHub goes on showing it as held until its new run appears: give it a few minutes, then read the project again.")
            raise decide.Refused(f"This was already asked for from here {max(1, round(ago / 60))} minute(s) ago. Give GitHub a few minutes, "
                                 "then read the project again; look on GitHub if it has not moved.")
        try:
            if what == "release":
                done = decide.release_held(gh, cfg, report, mark[2], self.opener, shown=asked.get("held"))      # (0.145.0) what the person was shown
                note = {"line": done["line"], "step": "asked_release", "carries": done["carries"], **({"head": version} if version else {})}
            elif what == "unbin":
                done = decide.out_of_the_bin(gh, cfg, self._going(project, report), number, self.opener)      # (one put there a moment ago too)
                note = {"item": number, "step": "asked_unbin", "change" if done["change"] else "request": number}
            elif what in ("send-back", "bin"):
                me = (self.login() or {}).get("login")
                if what == "send-back":
                    # The note of the pictures goes at the end of the one comment. Where the page had some of this very
                    # version and their fingerprints are not known here, nothing is said of them, and the page says so.
                    shown = asked.get("pictures")
                    seen = self._pictures_seen(project, number, version) if isinstance(shown, str) and shown == version else None
                    say = isinstance(shown, str) and bool(shown) and (seen is not None or shown != version)
                    done = decide.send_back(gh, cfg, report, number, asked.get("reason"), me, self.opener, pictures=decide.picture_lines(seen) if say else None)
                    if shown:
                        done["pictures_noted"] = say
                else:
                    done = decide.to_the_bin(gh, cfg, report, number, asked.get("reason"), me, self.opener)
                note = {"change": number, "step": "asked_send_back" if what == "send-back" else "asked_bin", "why": " ".join(str(asked.get("reason") or "").split())[:200],
                        **({"head": version} if version else {})}
            elif what == "review":
                done = decide.review_now(gh, cfg, report, number, self.opener, shown=asked.get("head"))
                note = {"change": number, "step": "asked_review", "head": done["head"]}
            elif what == "merge":
                # A merge is judged by what the reading says has passed, so the reading must be a young one:
                # one handed out while a newer is being made may be minutes old, or from before a restart, and
                # a review may have gone against the change since without its version moving.
                if report.get("reading") or report.get("reading_failed"):
                    raise decide.Refused("This page's reading of the project is not fresh enough to merge by. Press “Refresh”, look at the change once more, then merge.")
                try:
                    allows = gh.get("")
                except Exception as e:  # noqa: BLE001  nothing has been sent yet: say so, in words
                    raise decide.Refused("GitHub could not be asked how this project merges, so nothing was sent. Try again in a moment.") from e
                # The kind the factory file asks for (`merge:`), refused if the project does not allow it;
                # otherwise the kind the project allows, a merge commit first.
                kind = decide.merge_kind(allows, cfg.get("merge"))
                if not report.get("read_now"):           # (0.160.9) and whether it still passes is asked of GitHub now: what is kept is for showing (the Request page has just asked: `_fresh`)
                    report = {**report, "open": [decide.change_now(gh, cfg, report, number)]}
                done = decide.merge(gh, cfg, report, number, self.opener, kind=kind)
                note = {"change": number, "step": "asked_merge"}
            else:
                if type(number) is not int:
                    raise decide.Refused("Which request?")
                done = decide.go_ahead(gh, cfg, report, number, self.opener, shown=asked.get("updated"))      # (0.145.0) GitHub's time for the request as it was shown
                note = {"request": number, "step": "go_ahead"}
        except decide.NotKnown:
            self.prompt.add(project)                 # it may have been done: their next watch reads at once,
            self.asked[mark] = self.clock()          # and it is not sent again in a hurry,
            when = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            in_bin = next((i for i in ((report.get("hoppers") or {}).get("bin") or {}).get("items") or [] if i.get("number") == number), {}) if what == "unbin" else {}
            unsure = {"line": line, "step": "asked_release", "carries": [], **({"head": version} if version else {})} if what == "release" \
                else {"item": number, "step": "asked_unbin", "change" if in_bin.get("change") else "request": number} if what == "unbin" \
                else {"request": number, "step": "go_ahead"} if not of_change \
                else {"change": number, "step": {"merge": "asked_merge", "send-back": "asked_send_back", "review": "asked_review", "bin": "asked_bin"}[what], **({"head": version} if version else {})}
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

    # ── the Request page (intake.Page): with this person's own access, as deciding is ──────────────────────────
    def _page(self, project: str):
        from . import intake                             # loaded only when the Request page is used
        with self.small:
            if project not in self.pages:
                self.pages[project] = intake.Page(project, store=self.talk_store)
            return self.pages[project]

    def _asker(self, project: str) -> tuple:
        """`_asking`, without the factory file."""
        if project not in self.hubs:
            raise NotFound(project)
        if not self._decides():
            raise decide.Refused(WRITE_OFF)
        me = self.login() or {}
        if type(me.get("id")) is not int or not isinstance(me.get("login"), str):
            raise CannotAnswer("Who you are on GitHub could not be told just now. Try again in a moment.")
        return self._page(project), self.hubs[project], me

    def _asking(self, project: str) -> tuple:
        """(the page's way for this project, its GitHub client, the factory file, who is asking) for the Request
        page, or Refused: only where the app was started to decide and the person is known by their account's number."""
        page, gh, me = self._asker(project)
        return page, gh, self._config(project), me

    def my_requests(self, project: str) -> dict:
        """The Request page's reading: whether requests can be sent from here, and the person's own, where each stands."""
        from . import intake
        if project not in self.hubs:
            raise NotFound(project)
        if not self._decides():
            return {"ready": False, "why": WRITE_OFF, "requests": []}
        page, gh, me = self._asker(project)
        try:
            listed = page.listing(gh, self, lambda: self._config(project), me)
            if listed.get("ready") and listed.get("may") and self.talk_engine is None and self.ai_keys is not None:
                listed.update(self._may_talk_over(gh))
        except intake.PageRefused as e:
            raise CannotAnswer(str(e)) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise CannotAnswer("GitHub could not be read just now. Try again in a moment.") from e
        finally:
            way = kept.way_of(gh)
            if way is not None:
                way.close()                              # (0.160.39) no connection outlives the listing it was opened for
        if listed.get("ready"):
            with contextlib.suppress(ValueError):        # (not to be read just now: not said)
                listed["most"] = self.requests_most(project)
        if (self.talk_engine is not None or listed.get("talk")) and listed.get("ready"):
            # The conversation is on here: the page offers it, and each request that has one says so (one store read each).
            listed["talk"] = True
            talks = self._talks(project)
            for row in listed.get("requests") or []:
                try:
                    held = talks.read(row["number"])
                except intake.TalkError:
                    held = None
                if held is not None:
                    row["talking"] = held.get("state")
        return listed

    def send_request(self, project: str, asked: dict) -> dict:
        from . import intake
        page, gh, cfg, me = self._asking(project)
        talk = asked.get("talk") is True
        if talk and not self._talks_here():
            raise decide.Refused(intake.NOT_ON)
        if talk:
            # Before anything is opened: can the store be written? Refused: nothing is
            # opened, and the page offers the ordinary Send.
            try:
                self._talks(project).reserve(me)
            except intake.TalkError as e:
                raise decide.Refused(f"{e} Nothing was sent: send it as it is, and the builder starts it.") from None
        try:
            said = page.send(gh, self, cfg, me, asked.get("title"), asked.get("body", ""), talk=talk, agent=self.sender)
        except intake.PageRefused as e:
            raise decide.Refused(str(e)) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise decide.Refused("GitHub could not be read just now, so nothing was sent. Try again in a moment.") from e
        self.prompt.add(project)                         # the floor reads again soon after, and shows the new request
        if said.get("talk") and type(said.get("number")) is int:
            brief = "\n\n".join(p for p in (str(asked.get("title") or "").strip(), str(asked.get("body") or "")) if p)
            try:
                value = self._talks(project).begin(said["number"], me, brief)
                self._hand_over(project, said["number"], value)
            except intake.TalkError:
                # The store failed between the count and the beginning: sent the ordinary way, with the go-ahead, so that
                # no request is left waiting for a label nobody will give.
                return {**said, "talk": False, **self._ordinary(page, gh, cfg, said["number"])}
        return said

    def _ordinary(self, page, gh, cfg, number: int) -> dict:
        """A request opened for a conversation that could not begin: given the go-ahead the ordinary way, as the person,
        and the builder started for it as for any request. The words say so."""
        from . import intake
        try:
            hopper, wanted, _ = page.setup(cfg)
            go = str(wanted["builder"]["go"])
            intake.post_once(gh, f"issues/{number}/labels", {"labels": [go]})
            back = gh.get(f"issues/{number}")
            started = page.start_now(gh, self, back, go, str((gh.get("") or {}).get("default_branch") or "main"), page.workflow(gh))
        except Exception:  # noqa: BLE001
            return {"said": "Sent, but neither the conversation nor the go-ahead could be given just now: give it the go-ahead from Your requests."}
        return {**started, "said": "Sent the ordinary way, because the conversation could not begin just now. " + started["said"].replace("Sent. ", "", 1)}

    # ── the conversation before building (intake.Talks, intake.Engine) ─────────────────────────────────────────
    talk_engine = None               # THE SEAM: an intake.Engine, or None (the conversation is off: nothing changes for anybody)
    talk_later = None                # how a reply is left for another run to write, on a floor whose copies share a store, or None
    talk_store = None                # the store the copies of this floor share (shared.SignIns hands its table over), or None

    def _talks_here(self) -> bool:
        return self.talk_engine is not None or self.ai_keys is not None

    def _may_talk_over(self, gh) -> dict:
        """{"talk": True} where a key resolves for this person on this project; else {"talk_needs": "key" (there is none) or "working" (the
        ones there are have stopped)}. It costs nobody the list: where it cannot be told, nothing is said."""
        from . import ai_keys
        if self.ai_keys.given:
            return {"talk": True}
        try:
            said = gh.get("")
            owners = self._owners(said, self.login() or {}) if isinstance(said, dict) else []
            held = [one for one in (self.ai_keys.look(*owner) for owner in owners) if one]
        except (urllib.error.URLError, OSError, ValueError, ai_keys.KeyRefused):
            return {}
        now = self.ai_keys.clock()
        if any(not one["stopped"] or now - one["stopped"]["at"] >= ai_keys.RESTS for one in held):
            return {"talk": True}
        return {"talk_needs": "working" if held else "key"}

    @staticmethod
    def _owners(said: dict, me: dict) -> list:
        """Whose AI keys count here, the nearest first: [[level, GitHub's number]]."""
        owner = said.get("owner") if isinstance(said.get("owner"), dict) else {}
        return [[level, number] for level, number in (("project", said.get("id")), ("organisation", owner.get("id") if owner.get("type") == "Organization" else None), ("person", me.get("id")))
                if type(number) is int]

    def _talks(self, project: str):
        """The conversations, in the store the copies of this floor share (a hosted floor's table), else, on a floor that
        truly has none, this process's own."""
        from . import intake
        return intake.Talks(self._shared_store(), project)

    def _shared_store(self):
        from . import store as stores
        shared = self.talk_store
        if shared is None:
            with _LOCAL_TALKS_LOCK:
                global _LOCAL_TALKS
                if _LOCAL_TALKS is None:
                    _LOCAL_TALKS = stores.Memory()
                shared = _LOCAL_TALKS
        return shared

    def _hand_over(self, project: str, number: int, value: dict, talks=None) -> None:
        """The conversation's newest reply, open and empty, handed to the engine to write."""
        from . import intake
        turns = value["turns"]
        reply = (talks or self._talks(project)).reply_to(number, len(turns) - 1, value)
        if self.talk_engine is not None:
            return self.talk_engine.begin(reply)
        from . import talker                             # the floor itself, with a key people put in (ai_keys.py)
        try:
            said = {} if self.ai_keys.given else self.hubs[project].get("")
            owners = self._owners(said, self.login() or {}) if isinstance(said, dict) else []
        except (urllib.error.URLError, OSError, ValueError):
            owners = []
        if self.talk_later is not None:                  # (a copy whose work is done by whichever copy has the chance: shared.SignIns)
            return self.talk_later(project, number, len(turns) - 1, owners, *(["work"] if reply.work else []))
        threading.Thread(target=talker.write, args=(reply, self.ai_keys, owners), daemon=True).start()

    def _talking(self, project: str, number: int) -> tuple:
        from . import intake
        if not self._talks_here():
            raise decide.Refused(intake.NOT_ON)
        page, gh, cfg, me = self._asking(project)
        talks = self._talks(project)
        try:
            value = talks.read(number)
            if value is None:
                raise decide.Refused("There is no conversation for that request.")
            page.may_talk(gh, me, value)
        except (intake.TalkError, intake.PageRefused) as e:
            raise decide.Refused(str(e)) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise decide.Refused("GitHub could not be read just now. Try again in a moment.") from e
        return page, gh, cfg, me, talks, value

    # ── people's own AI keys (ai_keys.py), with this person's own access ───────────────────────────────────────
    ai_keys = None                   # ai_keys.Keys, ai_keys.Given (the one key whoever runs this floor gave it), or None: no keys here

    def _for_keys(self, project: str) -> tuple:
        """(what GitHub says of the project now, who is asking): only for somebody it lets write to the project."""
        if project not in self.hubs:
            raise NotFound(project)
        me, said = self.login() or {}, None
        try:
            said = self.hubs[project].get("")
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise CannotAnswer("GitHub could not be read just now. Try again in a moment.") from e
        rights = said.get("permissions") if isinstance(said, dict) and isinstance(said.get("permissions"), dict) else {}
        if type(me.get("id")) is not int or not isinstance(me.get("login"), str):
            raise CannotAnswer("Who you are on GitHub could not be told just now. Try again in a moment.")
        return said, me, rights

    def keys(self, project: str) -> dict:
        """The AI keys this project could use, the nearest first, and which is in use: {"here": kept on this floor (or the server's one,
        "given"), "keys": {level: ai_keys.shown}, "in_use": level or None, "stopped": the level of a nearer one that stopped working or
        None, "may": may this person set the project's}. Only for somebody who may write to the project: nothing, for anybody else."""
        if project not in self.hubs:
            raise NotFound(project)
        if self.ai_keys is None or not self._decides():
            return {"here": False}
        said, me, rights = self._for_keys(project)
        if not any(rights.get(k) is True for k in ("admin", "maintain", "push")):
            return {"here": False}
        if self.ai_keys.given:
            return {"here": False, "given": self.ai_keys.given}
        from . import ai_keys
        try:
            found = {level: self.ai_keys.look(level, number) for level, number in self._owners(said, me)}
        except ai_keys.KeyRefused as e:
            raise CannotAnswer(str(e)) from None
        there = [level for level in ai_keys.LEVELS if found.get(level)]
        in_use = next((level for level in there if not found[level]["stopped"]), None)
        return {"here": True, "keys": found, "in_use": in_use, "stopped": there[0] if there and there[0] != in_use else None,
                "may": rights.get("admin") is True and said.get("archived") is not True}

    def set_key(self, project: str, asked: dict) -> dict:
        """Put this project's AI key in place, or take it away: only an admin of the project, as GitHub says now."""
        if project not in self.hubs:
            raise NotFound(project)
        if self.ai_keys is None or self.ai_keys.given:
            raise decide.Refused(NO_KEYS)
        if not self._decides():
            raise decide.Refused(WRITE_OFF)
        said, me, rights = self._for_keys(project)
        if rights.get("admin") is not True or type(said.get("id")) is not int:
            raise decide.Refused("Only an admin of this project can change its AI key.")
        change_key(self.ai_keys, "project", said["id"], asked, me)
        return self.keys(project)

    PICTURES_AT_ONCE = threading.BoundedSemaphore(2)      # picture fetches at once, for the whole of this copy of the floor
    PICTURES_KEPT_SECONDS = 120                              # a fetched answer is held this long, by run and artifact
    PICTURES_KEPT_MOST = 4                                   # and no more than this many are held
    pictures_kept: dict = {}
    pictures_fetching: set = set()                           # who has a fetch going now: one place each
    pictures_lock = threading.Lock()

    def request_pictures(self, project: str, number: int) -> dict:
        """The pictures its own check took of the change built for the person's own request `number` (0.135.0), read
        with their own GitHub access: so on a private project only people GitHub lets read it see them."""
        from . import intake
        page, gh, cfg, me = self._asking(project)
        try:
            issue = gh.get(f"issues/{number}")
            if not isinstance(issue, dict) or "pull_request" in issue or (issue.get("user") or {}).get("id") != me["id"]:
                raise decide.Refused("That is not one of your requests.")
            built = [p for p in page._built(gh, number) if isinstance(p, dict)]
            newest = max(built, key=lambda p: (p.get("state") == "open", p.get("number") or 0), default=None)
            return self._pictures(project, gh, cfg, me, newest or {})
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise CannotAnswer("GitHub could not be read just now. Try again in a moment.") from e

    def change_pictures(self, project: str, number: int, head: str) -> dict:
        """The pictures of change `number` at exactly the version `head`, for the window it is decided in. Anybody GitHub
        lets read the project may look; the change is read with their own access first, every time."""
        from . import intake
        if project not in self.hubs:
            raise NotFound(project)
        gh = self.hubs[project]
        try:
            pr = gh.get(f"pulls/{number}")
            if not isinstance(pr, dict) or str((pr.get("head") or {}).get("sha") or "").lower() != head or hoppers.built_for(pr, gh.repo) is None:
                return {"why": intake.NO_PICTURES}
            return self._pictures(project, gh, self._config(project), self.login() or {}, pr)
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise CannotAnswer("GitHub could not be read just now. Try again in a moment.") from e

    def _pictures(self, project: str, gh, cfg: dict, me: dict, pr: dict) -> dict:
        """The pictures of a built change at exactly the version it stands at now. Whose they are is asked of GitHub every
        time, for this change and with this person's access (intake.pictures_from); only an artifact's opened bytes are
        held a while, by its run and name. Their fingerprints are then written down for this person (`_pictures_seen`),
        and no picture is."""
        from . import intake
        who, head, now = int(me.get("id") or 0), str((pr.get("head") or {}).get("sha") or "").lower(), time.monotonic()
        with Projects.pictures_lock:
            # What has outlived its time is let go at every ask, whoever asks, so large answers do not linger.
            Projects.pictures_kept = {k: v for k, v in Projects.pictures_kept.items() if now - v[0] < Projects.PICTURES_KEPT_SECONDS}
        try:
            of = intake.pictures_from(gh, pr, head) if head else None
        except urllib.error.HTTPError as e:
            if e.code not in (401, 403, 404, 410):
                raise
            return {"why": intake.UNSHOWN}
        if of is None:
            return {"why": intake.NO_PICTURES}
        key = (project, *of)
        with Projects.pictures_lock:
            held = Projects.pictures_kept.get(key)
            if not held:
                if who in Projects.pictures_fetching:
                    raise decide.Refused("Your other pictures are still being fetched. Try again when they have come.")
                if not Projects.PICTURES_AT_ONCE.acquire(blocking=False):
                    raise decide.Refused("Pictures are being fetched for other people just now. Try again in a moment.")
                Projects.pictures_fetching.add(who)
        if held:
            opened = held[1]                             # the same artifact, asked for again soon: not fetched again
        else:
            try:
                opened = intake.fetch_pictures(gh, *of)
            finally:
                with Projects.pictures_lock:
                    Projects.pictures_fetching.discard(who)
                Projects.PICTURES_AT_ONCE.release()
            if isinstance(opened, str):
                return {"why": opened}
            with Projects.pictures_lock:
                if len(Projects.pictures_kept) >= Projects.PICTURES_KEPT_MOST:
                    Projects.pictures_kept.pop(min(Projects.pictures_kept, key=lambda k: Projects.pictures_kept[k][0]))
                Projects.pictures_kept[key] = (now, opened)
        answer = {**intake.pictures_said(cfg, opened), "head": head}
        try:
            self._shared_store().put(self._pictures_name(project, me, pr["number"], head),
                                     {"run": of[0], "marks": [[p["file"], p["sha256"]] for p in answer["pictures"]]}, time.time() + PICTURES_NOTED_SECONDS)
        except Exception:  # noqa: BLE001  the pictures are shown all the same: a decision's note then says nothing of them
            pass
        return answer

    def talk_read(self, project: str, number: int, turn: int, at: int) -> dict:
        page, gh, cfg, me, talks, value = self._talking(project, number)
        return talks.view(value, turn, at)

    def talk_say(self, project: str, number: int, text) -> dict:
        from . import intake
        page, gh, cfg, me, talks, value = self._talking(project, number)
        try:
            page.writable(gh)                            # each message asks for a reply: only while one may write now
            issue = gh.get(f"issues/{number}")
            if not isinstance(issue, dict) or issue.get("state") != "open":
                raise intake.PageRefused("That request is closed: its conversation takes no more messages.")
            value = talks.say(number, me, text)
        except intake.PageRefused as e:
            raise decide.Refused(str(e)) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise decide.Refused("GitHub could not be read just now. Try again in a moment.") from e
        except intake.TalkError as e:
            raise decide.Refused(str(e)) from None
        self._hand_over(project, number, value)
        return talks.view(value, len(value["turns"]) - 2, 0)

    by_agent = False                 # True on an agent's floors (agents.Looking): the person's words on their request are the person's to send
    sender = None                    # ...but for one asking, where its person and the floor let it (agents.Sender): who brings the words, which GitHub is told

    def work_read(self, project: str, number: int, answer: bool) -> dict:
        """What was said of one of the person's requests once it was sent: {"said": [...]}, oldest first (intake.Page.story, with the factory's
        answers). `answer`: the newest answer alone, which asks GitHub nothing."""
        from . import intake
        if project not in self.hubs:
            raise NotFound(project)
        page, gh, me = self._asker(project)
        answers = intake.Answers(self._talks(project).store, project)
        try:
            value = answers.read(number)
        except intake.TalkError:
            value = None                                 # (the rest still shows)
        if value is not None and (value.get("by") or {}).get("id") != me["id"]:
            value = None
        if answer:
            return {"said": answers.told(value, last=True)}
        try:
            said = page.story(gh, lambda: self._config(project), me, number)
        except intake.PageRefused as e:
            raise decide.Refused(str(e)) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise CannotAnswer("GitHub could not be read just now. Try again in a moment.") from e
        finally:
            self._let_go(gh)
        return {"said": sorted([*said, *answers.told(value)], key=lambda one: one["at"])}

    def work_say(self, project: str, number: int, text) -> dict:
        """The person's words on their own request, as them; and, where an AI key works for them here, an answer begun. {"said", "answering"}."""
        from . import intake
        if self.by_agent and self.sender is None:        # (an agent that may only look)
            raise decide.Refused(WORDS_ARE_THEIRS)
        page, gh, me = self._asker(project)
        try:
            return self._work_said(page, gh, me, project, number, text)
        finally:
            self._let_go(gh)

    @staticmethod
    def _let_go(gh) -> None:
        """No connection outlives what it was opened for (as `my_requests`)."""
        way = kept.way_of(gh)
        if way is not None:
            way.close()

    def _work_said(self, page, gh, me: dict, project: str, number: int, text) -> dict:
        from . import intake
        try:
            if self.sender is not None and (self._talks(project).read(number) or {}).get("state") == "open":
                raise intake.PageRefused("That request is still being talked over on the page. Only the person can answer there.")
            issue = page.add_words(gh, me, number, text, self.sender)
        except (intake.PageRefused, intake.TalkError) as e:
            raise decide.Refused(str(e)) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise decide.Refused("GitHub could not be read just now, so nothing was sent. Try again in a moment.") from e
        answering = False                                # (an agent's words are never answered: that would spend an AI key)
        if self.sender is None and self._talks_here() and (self.talk_engine is not None or self._may_talk_over(gh).get("talk")):
            answers = intake.Answers(self._talks(project).store, project)
            try:                                         # (sent already: whatever goes wrong from here, there is only no answer)
                about = "\n\n".join([f"The request: {issue.get('title')}", intake.carried_words(issue.get("body")), "What was said of it since:",
                                      *(f"{one.get('by') or one['who']}{' (' + one['verdict'] + ')' if one.get('verdict') else ''}: {one['text']}" for one in page.story(gh, lambda: self._config(project), me, number)[-20:])])
                value = answers.ask(number, me, text, about)
                self._hand_over(project, number, value, answers)
                answering = True
            except (intake.TalkError, intake.PageRefused, CannotAnswer, urllib.error.URLError, OSError, ValueError):
                pass
        return {"said": "Sent. The builder reads it before its next version.", "answering": answering}

    def talk_go(self, project: str, number: int, version, digest) -> dict:
        from . import intake
        page, gh, cfg, me, talks, value = self._talking(project, number)
        try:
            return page.go_ahead(gh, self, cfg, me, talks, number, version, digest)
        except (intake.TalkError, intake.PageRefused) as e:
            raise decide.Refused(str(e)) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise decide.Refused("GitHub could not be read just now, so nothing was done. Try again in a moment.") from e

    def _fresh(self, project: str, number: int, head, merging: bool) -> tuple:
        """(the page's way, its client, the factory file, the change read afresh there and then, at the head shown)."""
        from . import intake
        page, gh, cfg, me = self._asking(project)
        try:
            change = page.fresh_change(gh, self, cfg, me, number, head, merging)
        except intake.PageRefused as e:
            raise decide.Refused(str(e)) from None
        except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
            raise decide.Refused("GitHub could not be read just now, so nothing was done. Try again in a moment.") from e
        return page, gh, cfg, change

    def _decide_now(self, project: str, what: str, number: int, head, merging: bool, asked: dict) -> tuple:
        """One decision of the floor's own (`_decide`, with every check it makes: asked once, the kind of merge, the
        person's name in the history), judged on the one change read afresh just now, in its turn with every other.
        As `act` does: the reading is made before the one-at-a-time lock, and made again inside it if anybody's
        decision had its turn in between. (page, its client, the change, what was done)."""
        turn = self.turns[0]
        page, gh, cfg, change = self._fresh(project, number, head, merging)
        with self.acting:
            try:
                if self.turns[0] != turn:
                    page, gh, cfg, change = self._fresh(project, number, head, merging)
                done = self._decide(project, what, {**asked, "change": change["number"]}, {"open": [change], "read_now": True}, cfg, gh)
            finally:
                self.turns[0] += 1
        return page, gh, change, self._noted(project, gh, done, asked)

    def accept_request(self, project: str, number: int, head, pictures=None) -> dict:
        """Merge one of the person's requests' built change, at exactly the head the page showed them: read afresh
        there and then, so the person presses once and is never sent to read the project again."""
        *_, done = self._decide_now(project, "merge", number, head, True, {"pictures": pictures})
        return {**done, "said": "Merged. It is done."}

    def send_back_request(self, project: str, number: int, reason, head=None, pictures=None) -> dict:
        """Send one of the person's requests' built change back with their words, at the head the page showed, and
        start the builder for it by name: the floor's own send-back, in the person's name, on the change read afresh."""
        page, gh, change, done = self._decide_now(project, "send-back", number, head, False, {"reason": reason, "pictures": pictures})
        try:
            branch = str((gh.get("") or {}).get("default_branch") or "main")
        except Exception:  # noqa: BLE001
            branch = "main"
        return {**done, "said": page.start_revision(gh, number, branch)}

    def cancel_request(self, project: str, number: int) -> dict:
        from . import intake
        page, gh, cfg, me = self._asking(project)
        try:
            said = page.cancel(gh, cfg, me, number)
        except intake.PageRefused as e:
            raise decide.Refused(str(e)) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise decide.Refused("GitHub could not be read just now, so nothing was cancelled. Try again in a moment.") from e
        self.prompt.add(project)
        return said

    @staticmethod
    def _hold(now: dict) -> str:
        """(0.160.26) Which hold a press was of: when the gate held it, and the run that has failed since, if one has."""
        return "|".join(x for x in (now.get("when"), (now.get("tried") or {}).get("when")) if x)

    def _pressed(self, project: str, report: dict, what: str, of, head: str | None = None) -> tuple:
        """(how many seconds ago this was pressed from here, or None; whether the reading was made a minute after that or
        later: by then GitHub shows what came of it, and what GitHub says is what is shown)."""
        now = datetime.datetime.now(datetime.timezone.utc)
        ago = self.histories[project].asked_ago(what, of, now, head=head)
        try:
            made = (now - datetime.datetime.strptime(report["as_of"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)).total_seconds()
        except (KeyError, TypeError, ValueError):
            return None, False
        return ago, ago is not None and made <= ago - 60

    def _going(self, project: str, report: dict) -> dict:
        """What was pressed here and is not in the reading yet, shown as going at once: a release (0.160.26), and a merge
        (0.160.27: `merging`; or `merge_failed` when GitHub, read since, still has the change open). (0.160.43) And a change
        rejected here, in the bin: GitHub has the label, which is all there is to come. `in_bin`: a person put it there.
        (0.160.48) `bin_unsure`: GitHub's answer to that was lost, and nobody has read it since."""
        now, lines, opened = datetime.datetime.now(datetime.timezone.utc), [], []
        for line in report.get("lines") or []:
            at = line.get("now") or {}
            ago, read = self._pressed(project, report, "release", line.get("line"), self._hold(at)) if at.get("what") in ("held", "failed") and at.get("when") else (None, False)
            if ago is not None and not read:
                line = {**line, "now": status.releasing(at, (now - datetime.timedelta(seconds=ago)).strftime("%Y-%m-%dT%H:%M:%SZ"), now)}
            lines.append(line)
        found = report.get("hoppers") or {}
        binned = [*((found.get("bin") or {}).get("items") or [])]
        for change in report.get("open") or []:
            ago, read = self._pressed(project, report, "bin", change.get("number"))
            if found.get("bin") and ago is not None and not read and self.histories[project].unsure_of_bin(change.get("number")) and change.get("number") not in by_hand(report):
                opened.append({**change, "bin_unsure": True})
                continue
            if found.get("bin") and ago is not None and not read and not any(i.get("number") == change.get("number") for i in binned):
                when = now - datetime.timedelta(seconds=ago)
                binned.append({**{k: change.get(k) for k in ("number", "title", "url")}, "since": when.strftime("%Y-%m-%dT%H:%M:%SZ"), "waited": status.age(when.strftime("%Y-%m-%dT%H:%M:%SZ"), now),
                               "kind": "by_hand", "why": "given the bin's label", "change": True, "rule": "label"})
            if change.get("number") in by_hand({"hoppers": {"bin": {"items": binned}}}):
                opened.append({**change, "in_bin": True})
                continue
            ago, read = self._pressed(project, report, "merge", change.get("number")) if change.get("stands") == "ready" else (None, False)
            opened.append({**change, "merge_failed" if read else "merging": True} if ago is not None and ago < ASKED_SECONDS else change)
        if found.get("bin"):
            report = {**report, "hoppers": {**found, "bin": {**found["bin"], "items": binned}}}
        return {**report, "open": opened, **({"lines": lines} if isinstance(report.get("lines"), list) else {})}

    def state(self, project: str) -> dict:
        report = self._going(project, self._report(project))
        word = self._word(project, report)              # (0.145.0) what "has it changed?" says of this reading (`version`)
        strip = lambda changes: [{k: v for k, v in c.items() if k != "events"} for c in changes]      # noqa: E731
        # The words for where an open change stands are the report's own; the page shows them, it does not coin them.
        if self.room is not None and self.standing not in ("admin", "write"):
            report = for_a_reader(report)                # the reading may be a writer's: see for_a_reader
        return {**report, "open": strip(report["open"]), "accepted": strip(report["accepted"]), "closed": strip(report["closed"]),
                "stands": [{"id": key, "label": label} for key, label in status.STANDS], "version": word}

    def history(self, project: str) -> dict:
        report = self._report(project)
        return {**self.histories[project].answer(report), "reading": bool(report.get("reading"))}


def change_key(keys, level: str, owner: int, asked: dict, me: dict) -> None:
    """Put an AI key in place ({"key"}), or take it away ({"remove": true}). Who may has been asked already."""
    from . import ai_keys
    try:
        if asked.get("remove") is True and "key" not in asked:
            keys.remove(level, owner)
        else:
            keys.put(level, owner, asked.get("key"), me)
    except ai_keys.KeyRefused as e:
        raise decide.Refused(str(e)) from None


def membership(token: str, login: str, opener) -> dict:
    """What GitHub says now of this person's own place in an organisation (GET /user/memberships/orgs/ORG)."""
    req = urllib.request.Request(f"{review_gate.API}/user/memberships/orgs/{urllib.parse.quote(login, safe='')}",
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "factory"})
    with opener(req, timeout=20) as came:
        said = json.loads(came.read(1024 * 1024))
    return said if isinstance(said, dict) else {}


class Renewing:
    """How one signed-in person's readings reach GitHub: the ordinary way, and when GitHub answers that the token
    is no longer good (401), once more with a renewed one. `person.renewer(the token that was refused)` gives the
    token to try again with, or None when there is none to be had; the answer to the first try is then the answer."""

    def __init__(self, inner, person):
        self.inner, self.person = inner, person

    def __call__(self, req, timeout: float = 60):
        try:
            return self.inner(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            renewer = getattr(self.person, "renewer", None)
            sent = req.get_header("Authorization") or ""
            if e.code != 401 or renewer is None or not sent.startswith("Bearer "):
                raise
            token = renewer(sent[len("Bearer "):])
            if not token or "Bearer " + token == sent:
                raise
            req.add_header("Authorization", "Bearer " + token)
        return self.inner(req, timeout=timeout)


class Floors:
    """One signed-in person's floors: a `Projects` for each project this server answers for, every one of them read
    and decided with the one token that is theirs.

    Behind a door (a hosted server) a person is let in project by project. Each project asks GitHub what THIS
    person may do there, with their own access, at sign-in and again as the session goes on, exactly as a server
    with one project does. So:

      - `listing()` names only the projects GitHub lets them in to now;
      - every other question about a project they are not let in to is answered as if this server had no such
        project (NotFound: the same answer as for a name it has never heard of), so nobody learns which projects a
        server hosts by asking;
      - when GitHub cannot say, the project is not shown. Somebody GitHub said yes to a short while ago goes on
        being shown it for a while (`Projects._still_let_in`), project by project;
      - when GitHub says no on EVERY project (an answer on each, none of them old), the sign-in is ended
        (`_all_no`, SignedOut). When it lets them in to none and would not say about some, nobody is signed out
        and nothing is listed on a guess: the listing says GitHub could not be asked (CannotAnswer);
      - when GitHub refuses the token itself and the renewal that would mend it could not be asked, that is no
        answer about any project: a project they have been let in to says GitHub could not be asked, and is
        asked about again as soon as the renewal may be tried again (RENEW_AGAIN), not a minute later.

    A project this session has never been let in to is not asked about when it is named in a question: only the
    door and the listing ask. So how long an answer takes says nothing either.

    Nothing is shared between projects: each has its own `Room`. Without a door (signing in on your own machine)
    there is nothing to ask: the one project is the person's to look at with whatever access they have.

    EACH FLOOR IS MADE WHEN FIRST WANTED, by `maker(project)` (handed over by SignIns): the door and the listing make
    one for each project they ask about, and a question makes one only for a project served and, behind a door,
    one this session has been let in to (`floor`). Making one asks nothing of GitHub or the store. `floors` holds
    those made so far. Floors given whole, with no `maker` (a maker of the caller's own, as in the tests), are
    looked up as they were given."""

    def __init__(self, token: str, clock=time.monotonic, whoami=None, serving=None, maker=None, door: bool = False, deciding: bool = False, listed: bool = False):
        self.token, self.clock, self.floors = token, clock, {}
        # A LISTED FLOOR (`listed`: its projects are records in the store, served.Listed). There is no list to walk,
        # so the door and the listing ask GitHub, with this person's own access, which repositories they can reach
        # where the floor's GitHub App is installed (`reaching`: factory.reach, handed over by SignIns), and walk
        # them a page at a time: each held to the store's list, and each served one asked about exactly as the fixed
        # list's door does (`_let_in`). `reached`: what GitHub said (a Hint), kept KEPT_SECONDS; `user_hub`: the
        # person's one hub for asking that, kept as long as these floors are, so that asking again is "not
        # modified". `nos`: (the Hint's digest, how many candidates from the first are each a definite no, since
        # when): the walk towards a definite "none here" (`_walk`). `walking`: one walk at a time for a person.
        # `yeses`: how many times GitHub has let this person in to a project in this session (`_let_in`): any yes
        # ends a walk towards "none" (`_walk`).
        self.listed = bool(listed)
        if self.listed and type(serving) is not served.Listed:
            raise ValueError("A listed floor serves the projects kept as records in its store (served.Listed).")
        self.reaching, self.user_hub, self.reached, self.reach_lock = None, None, None, threading.Lock()
        self.nos, self.walking, self.yeses = None, threading.Lock(), 0
        # Asks of `reaching` begun, and whether one is under way (under `reach_count`); the number of the last if it
        # could not tell (None: it could), and why.
        self.reach_count, self.reach_asks, self.reach_going, self.reach_failed, self.reach_failed_why = threading.Lock(), 0, False, None, ""
        # (0.144.0) THE REPOSITORIES LISTING (`available`): `listing_reach` is factory.reach, handed over by SignIns on any
        # floor that signs people in, for the listing alone. `listing_held`: (when it was worked out here, when its data was asked of GitHub, the answer), kept LISTING_SECONDS from the first
        # in this memory only; `listing_hub`: the fixed list's own hub for it (a listed floor uses the door's, `_reach`,
        # but at a return from GitHub this one: `listing_back`, when that was last asked and what GitHub said, or None).
        self.listing_reach, self.listing_held, self.listing_hub, self.listing_lock, self.listing_back = None, None, None, threading.Lock(), None
        # ROLES (`role`): factory.roles' Roles, handed over by SignIns on a floor given FACTORY_ROLES; None on every other.
        # `listing_numbers`: each account's GitHub number, from the listing's own answer. `roles_held`: {number: (when, the
        # answer)}, this session's alone and in this memory alone, so gone with it at sign-out.
        self.roles, self.listing_numbers, self.roles_held, self.roles_lock = None, {}, {}, threading.Lock()
        self.ai_keys = None                              # people's own AI keys (ai_keys.py), handed over by SignIns
        # What this server serves (served.Fixed: the projects given at start), handed over by SignIns. Floors made
        # without it (a maker of the caller's own, as in the tests) serve exactly the floors they were given.
        self._serving, self._given = serving, None
        # `maker`: the one maker of this person's floor for a project. `door`: whether each floor it makes is behind
        # a door (has a Room). `deciding`: whether each floor it makes may decide (the server's --decide). Both are
        # what every floor `maker` makes would say, known without making one.
        self.maker, self.door_shut, self.decides = maker, bool(door), bool(deciding)
        self.making = threading.Lock()                   # one floor made at a time for a person (the door asks from several threads), and never across a renewal
        self.asking, self.me = threading.Lock(), None
        self._whoami = whoami or (lambda: github_login(self.token))
        self.refused = {}            # project: (when, False for GitHub's no or None for no answer, how long it is not asked again,
                                     # whether it is no answer because the token's renewal could not be asked)
        self.known = set()           # the projects GitHub has let this person in to at some time in this session
        self.renewer = None          # set by SignIns: the way to a renewed token when GitHub refuses this one (Renewing)
        self.unrenewed = None        # set by SignIns: says whether the token's renewal could not be asked of GitHub when last tried
        self.closer = None           # set by SignIns: ends the session, when GitHub says no to this person on every project

    @property
    def serving(self):
        if self._serving is not None:
            return self._serving
        # Floors given whole (no list handed over): the floors given are the list, made once for them and made
        # again only if other floors are given in their place.
        names = tuple(self.floors)
        if self._given is None or self._given[0] != names:
            self._given = (names, served.Fixed(names))
        return self._given[1]

    def _floor(self, project: str):
        """The person's floor for a project this server serves: the one made already, or made now (`maker`), once.
        (Listed: FLOORS_KEPT at most, the least recently used let go first. One let go is only made again when it is
        next wanted, and GitHub asked about it afresh: what GitHub has let the person in to, `known`, is kept.)"""
        if self.listed and self.maker is not None:
            with self.making:
                floor = self.floors.pop(project, None)
                if floor is None:
                    floor = self.maker(project)
                self.floors[project] = floor             # (the last used, last in the order kept)
                while len(self.floors) > FLOORS_KEPT:
                    del self.floors[next(iter(self.floors))]
            return floor
        floor = self.floors.get(project)
        if floor is not None or self.maker is None:
            return floor if floor is not None else self.floors[project]      # (floors given whole: looked up, as they were given)
        with self.making:
            floor = self.floors.get(project)
            if floor is None:
                floor = self.floors[project] = self.maker(project)
        return floor

    def whoami(self) -> dict | None:
        """Who the token is, asked of GitHub once for all the person's floors."""
        with self.asking:
            if self.me is None:
                self.me = self._whoami()
            return self.me

    def way(self):
        """How this person's own questions reach GitHub (their list of repositories). An agent's floors have another (agents.py)."""
        return Renewing(kept.Keepalive(), self)

    def office_token(self) -> str:
        """The token the role office is shown. (An agent's floors hold none: theirs is had for each question.)"""
        return self.token

    def login(self) -> dict | None:
        try:
            return self.whoami()
        except Exception:  # noqa: BLE001  not knowing who is asking must not stop anybody looking
            return None

    # `deciding` and `renew` never walk the list. `deciding` (/me's read_only) is what any floor made for this
    # person says, or what every floor the maker makes will say (`decides`, the server's own --decide): on the
    # fixed list every floor used to be made at sign-in, each saying exactly that, so the answer is the one it
    # always was, whether or not a floor has been made yet. `renew` hands the new token to the floors made so far,
    # under the lock floors are made under: a floor made after takes the token held then (`maker`), the new one.
    @property
    def deciding(self) -> bool:
        return self.decides or any(getattr(floor, "deciding", False) for floor in self.floors.values())

    def renew(self, token: str) -> None:
        with self.making:
            self.token = token
            for floor in list(self.floors.values()):
                floor.renew(token)
            if self.user_hub is not None:                # (listed: the hub that asks which projects the person can reach)
                self.user_hub.token = token
            if self.listing_hub is not None:             # (the fixed list's hub for the repositories listing)
                self.listing_hub.token = token

    def _let_in(self, project: str) -> bool | None:
        """Does GitHub let this person in to this project now? True, False, or None when it cannot be known."""
        if self.listed:
            try:
                project = self._same_repository(project)
                floor = self._floor(project)             # (its Room is made now if it is not yet: that reads the list, and may find it cannot)
            except (served.Unavailable, CannotAnswer):
                return None                              # cannot tell: and not remembered
        else:
            floor = self._floor(project)
        if floor.room is None:
            return True
        held = self.refused.get(project)
        if held and 0 <= self.clock() - held[0] < held[2]:
            return held[1]
        verdict, wait, unasked = None, REFUSED_SECONDS, False
        try:
            floor._still_let_in(project)
            self.refused.pop(project, None)
            self.known.add(project)
            self.yeses += 1                              # (a walk towards "none" begun before this is over: `_walk`)
            return True
        except CannotAnswer as e:
            # GitHub's no is a standing that is not let in, or "no such project" for them. Anything else is no answer.
            cause = e.__cause__
            verdict = False if cause is None or (isinstance(cause, urllib.error.HTTPError) and cause.code == 404) else None
            # GitHub refused the token itself, and the renewal that would have mended it could not be asked: that
            # says nothing about the project. Not a yes; asked again as soon as the renewal may be tried again.
            if isinstance(cause, urllib.error.HTTPError) and cause.code == 401 and self._unrenewed():
                wait, unasked = RENEW_AGAIN, True
            if isinstance(cause, served.Unavailable):    # (listed) the list could not be read: cannot tell, and never remembered
                return None
            if getattr(e, "not_served", False):          # (listed) the record says no: a no, but not kept REFUSED_SECONDS. The list
                return False                             # keeps its own answers for seconds, so a record put back counts that soon
        except Exception:  # noqa: BLE001  whatever went wrong, it is not a yes
            verdict = None
        self.refused[project] = (self.clock(), verdict, wait, unasked)
        return verdict

    def _same_repository(self, project: str) -> str:
        """(Listed.) The project's name as its record gives it NOW (the name given, when there is no record), with
        everything held for it here brought under that name. served.Unavailable passes.

          - Another repository: when the floor this person has for a project was made for another repository than
            the record is for now (put again at the name with another number), it is let go, and what was said of
            it: the next one is made afresh, for this repository, and GitHub is asked about it afresh.
          - Another spelling: when the record was put again for the SAME name in other capitals (`Example/SHOP`
            for `example/shop`), the record's spelling is the project's name from now on. What this session holds
            under an earlier spelling is moved to it: that GitHub has let them in (`known`), so they keep the
            project without signing in again; the floor made under the old spelling is let go (its questions are
            asked under its name), and the next is made under the new one, with the same Room (kept_name is in
            small letters); and what GitHub said of it, which is asked afresh."""
        entry = self._serving.has(project)
        name = entry.id if entry is not None else project
        with self.making:
            for old in [one for one in {*self.floors, *self.known, *self.refused} if one != name and one.lower() == name.lower()]:
                if old in self.known:
                    self.known.discard(old)
                    self.known.add(name)
                self.floors.pop(old, None)
                self.refused.pop(old, None)
        floor = self.floors.get(name)
        kept_as = getattr(getattr(floor, "room", None), "kept_as", None)
        if entry is None or kept_as is None or kept_as == kept_name(entry):
            return name
        with self.making:
            if self.floors.get(name) is floor:
                del self.floors[name]
        self.refused.pop(name, None)
        return name

    def _unrenewed(self) -> bool:
        try:
            return bool(self.unrenewed and self.unrenewed())
        except Exception:  # noqa: BLE001
            return False

    def _unasked(self, project: str) -> bool:
        """Was the last answer about this project no answer at all, because the token's renewal could not be asked?"""
        held = self.refused.get(project)
        return bool(held and held[1] is None and held[3] and 0 <= self.clock() - held[0] < held[2])

    def _all_no(self) -> None:
        """When GitHub's last word on EVERY project here is a no (an answer, each of them, and none of them old),
        this person is no longer anybody this server is for: the session is ended (`closer`), and SignedOut says
        so. One project GitHub would not answer about is enough to leave them be: nobody is signed out on a blip."""
        now = self.clock()
        said = [self.refused.get(name) for name in every_one(self.serving)]      # A WALK (a listed floor's own: `page`, `_none_here`)
        if self.closer is None or not said or not all(one and one[1] is False and 0 <= now - one[0] < one[2] for one in said):
            return
        self.closer()
        raise SignedOut(NO_ACCESS)

    def _ask_all(self) -> dict:
        if self.listed:                                  # (no walk: a listed floor's door and listing walk a page at a time, `page`)
            raise TypeError("A listed floor has no list of projects to ask about all at once.")
        names = list(every_one(self.serving))            # A WALK (the door, the listing; a listed floor's own: `_walk`, below)
        return self._ask_each(names)

    def _ask_each(self, names: list) -> dict:
        """{name: does GitHub let this person in to it now (`_let_in`)}, for each of these projects."""
        if len(names) < 2:
            return {name: self._let_in(name) for name in names}
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(names))) as pool:      # each project has a GitHub of its own to ask
            return dict(zip(names, pool.map(self._let_in, names)))

    # THE LISTED FLOOR'S DOOR. In place of the walk, three steps, each of which can only take projects away:
    #
    #   1. GitHub, asked with this person's own access, names the repositories they can reach where the floor's
    #      GitHub App is installed (reach.reachable): the CANDIDATES, in GitHub's order. Only a hint: it lets nobody
    #      in to anything. Kept for KEPT_SECONDS (`reached`, a Hint) and asked again after that.
    #   2. A page at a time, from where the last page stopped, each candidate is held to the store's list: a record
    #      for the name, GitHub's number the record's, a visibility it lets be shown (reach.served_entry).
    #   3. Each one served is asked about exactly as the fixed list's door asks (`_let_in`: the person's standing,
    #      with their own access, at the floor's let-in level), and there the record's rules are applied once more to
    #      what GitHub says of the repository itself (Projects._still_let_in).
    #
    # A page stops at PAGE_PROJECTS projects let in, PAGE_EXAMINED candidates looked at, or PAGE_ASKED asked about (`_walk`),
    # and says where the next begins (`next`). A project asked for by name that the walk has not reached is checked
    # there and then by steps 2 and 3, for that one project, but only when it is among the candidates
    # (`_on_demand`). Whatever cannot be told (GitHub would not say which repositories, the list could not be read)
    # is CannotAnswer, never a yes and never a no, and is not kept.

    def _reach(self, fresh: bool = False) -> tuple[Hint, bool]:
        """(the candidates, as a Hint; whether they count as asked just now: asked in this call, or with `fresh`
        kept from an ask made afresh). CannotAnswer when they cannot be known. One at a time for a person: a request
        that arrives while one is being worked out waits for it, and takes what it found if it found anything; if it
        could not tell, that is this request's answer as well (it does not ask again itself: the next request does).
        So GitHub is asked about this at most once in KEPT_SECONDS for a person while it answers (and once more in
        that time with `fresh`), and a request waits for at most one ask, reach.MOST_SECONDS at most. `fresh`: not
        what was kept, unless that was asked afresh."""
        if self.reaching is None:
            raise TypeError("A floor whose projects are records in its store has not been given the way to ask GitHub which projects a person can reach.")
        with self.reach_count:                           # the first ask this request takes as its own: the one under way when it came, or the next
            mine = self.reach_asks + (0 if self.reach_going else 1)
        with self.reach_lock:
            held = self.reached
            if held is not None and 0 <= self.clock() - held.when < KEPT_SECONDS and (not fresh or held.fresh):
                # Kept. `fresh` (asked only before somebody may be signed out) asks again, but only once in
                # KEPT_SECONDS: an answer asked afresh is itself the fresh one until then (held.fresh), so a person
                # never has GitHub asked on every request, whatever they ask.
                return held, bool(fresh and held.fresh)
            if self.reach_failed is not None and self.reach_failed >= mine:
                # This request waited while another asked, and that ask could not tell: it is not asked again by
                # each request that waited (each would wait a whole budget more, reach.MOST_SECONDS), only by the next.
                raise CannotAnswer(self.reach_failed_why)
            reach = self.reaching
            with self.reach_count:
                self.reach_asks, self.reach_going = self.reach_asks + 1, True
            with self.making:                            # (made once, under the lock a renewal takes, so it has the token held now)
                if self.user_hub is None:
                    self.user_hub = reach.UserHub(self.token, opener=self.way())
                hub = self.user_hub
            try:
                found = reach.reachable(hub)
            except (reach.Unknown, served.Unavailable) as e:
                self.reach_failed, self.reach_failed_why = self.reach_asks, str(e)
                raise CannotAnswer(str(e)) from e
            finally:
                with self.reach_count:
                    self.reach_going = False
            candidates = tuple(found.candidates)
            said = "\n".join(f"{one.name}\t{one.repo}\t{int(one.public)}" for one in candidates) + ("\n+" if found.more else "")
            index = {one.name.lower(): n for n, one in enumerate(candidates)}      # (reach.reachable gives each name once, whatever its capitals)
            self.reached = Hint(self.clock(), candidates, bool(found.more), bool(fresh), hashlib.sha256(said.encode()).hexdigest()[:12], index, tuple(found.accounts),
                               tuple(found.installations))
            self.reach_failed = None
            # What is held for projects no longer among them is let go: such a project is answered as one never let
            # in (`floor`) until it is a candidate again. (Whatever its capitals: a record put again in other capitals
            # is the same project, `_same_repository`.)
            with self.making:
                self.floors = {name: floor for name, floor in self.floors.items() if name.lower() in index}
                self.known = {name for name in self.known if name.lower() in index}
                self.refused = {name: held for name, held in self.refused.items() if name.lower() in index}
            return self.reached, True

    def _walk(self, held: Hint, start: int) -> tuple[list, int, bool, bool]:
        """One page of the listed door, from candidate `start` of `held`: (the projects GitHub lets this person in
        to, in GitHub's order, each under its record's name; where the next page begins; whether EVERY candidate
        is now known to be a definite no (`nos`, below); whether any could not be told). It stops at
        PAGE_PROJECTS let in, PAGE_EXAMINED looked at or PAGE_ASKED asked about, whichever comes first, and at the end of the
        candidates. Each served one is asked about in the order found, up to eight at once but never more than could
        still be wanted, so a page never asks beyond its bounds. CannotAnswer when the list cannot be read."""
        candidates, yes, waiting = held.candidates, [], []
        examined = asked = 0
        every_no, unsure, at = True, False, start
        with self.walking:                               # one walk at a time for a person: a second waits, and finds what the first asked kept
            began, yeses = self.clock(), self.yeses
            def ask():
                nonlocal asked, every_no, unsure
                said = self._ask_each(list(waiting))
                asked += len(waiting)
                for name in waiting:
                    if said[name] is True:
                        yes.append(name)
                    elif said[name] is None:
                        unsure = True
                    if said[name] is not False:
                        every_no = False
                waiting.clear()
            while at < len(candidates) and examined < PAGE_EXAMINED and asked < PAGE_ASKED and len(yes) < PAGE_PROJECTS:
                examined, at = examined + 1, at + 1
                try:
                    entry = self.reaching.served_entry(candidates[at - 1], self._serving)
                    if entry is not None:
                        entry = self._same_repository(entry.id)      # (the name its record gives now)
                except served.Unavailable as e:
                    raise CannotAnswer(str(e)) from e
                if entry is not None:
                    waiting.append(entry)
                    if len(waiting) >= min(8, PAGE_PROJECTS - len(yes), PAGE_ASKED - asked):
                        ask()
            if waiting:
                ask()
            # The walk towards a definite "none" (`nos`): the stretches of candidates each found a definite no, for
            # this list (its digest), by walks the first of which began at most NONE_SECONDS ago, with no yes for this
            # person since it began (`yeses`). Only a page that is all no adds its stretch; any yes, a list that
            # changed, or a walk begun too long ago, and the walk towards "none" begins again from nothing. So a
            # sign-out rests on the store's answers for every candidate read within the list's own memory (a record
            # put since was not there to be read), never on a yes it has not seen.
            now, nos = self.clock(), self.nos
            if nos is not None and (nos[0] != held.digest or nos[1] != yeses or not 0 <= now - nos[2] < NONE_SECONDS):
                nos = None
            if every_no and not unsure and self.yeses == yeses:
                nos = (held.digest, yeses, nos[2] if nos is not None else began, sorted([*(nos[3] if nos is not None else []), (start, at)]))
            self.nos = nos
            covered = 0
            for first, last in (nos[3] if nos is not None else []):
                if first > covered:
                    break
                covered = max(covered, last)
            none = every_no and nos is not None and covered >= len(candidates) and 0 <= now - nos[2] < NONE_SECONDS
            return yes, at, none, unsure

    def _holds_nothing(self, held: Hint) -> bool:
        """(Listed, just before a sign-out on "none".) Does this person hold no project here: is every project GitHub
        has let them in to in this session (`known`) now a definite no? A fresh no from GitHub (kept REFUSED_SECONDS)
        is one; so is no longer being served by its record as GitHub's list describes it (one read of the store each,
        the read a walk has just made being kept). Anything else, a yes kept or a list that cannot be read, holds."""
        now = self.clock()
        for name in list(self.known):
            said = self.refused.get(name)
            if said and said[1] is False and 0 <= now - said[0] < said[2]:
                continue
            at = held.index.get(name.lower())
            try:
                if at is None or self.reaching.served_entry(held.candidates[at], self._serving) is None:
                    continue
            except served.Unavailable:
                return False
            return False
        return True

    def _position(self, held: Hint, after) -> int:
        """Where a page asked for with `after` (a `next` this person was given) begins. BadCursor for anything that
        is not one: not of its form, a place past the end, or (`stale`) a place in another list than the one held
        now (GitHub's list changed, or it was never this person's)."""
        if after is None:
            return 0
        found = CURSOR.fullmatch(after) if isinstance(after, str) else None
        if found is None:
            raise BadCursor(BAD_CURSOR)
        if not hmac.compare_digest(found[2], held.digest):
            raise BadCursor(STALE_CURSOR, stale=True)
        if int(found[1]) >= len(held.candidates):
            raise BadCursor(BAD_CURSOR)
        return int(found[1])

    def page(self, after: str | None = None) -> dict:
        """(Listed.) One page of the listing: {"projects": as `listing`, "more": whether there is a next page, and
        "next" where it begins when there is}. `after`: a `next` given before (BadCursor when it is not one).

        With nothing let in on this page: while candidates are left, an empty page with `more` (the page asks for
        the next); NotServed (the session ended) only on a DEFINITE none, every candidate from the first a definite
        no, GitHub's list not cut, and GitHub asked afresh first if what was held is older; CannotAnswer when
        anything could not be told, or GitHub's list was cut and none of it is open. Never an empty list on a guess,
        and nobody signed out on one."""
        held, now = self._reach()
        start = self._position(held, after)
        yes, at, none, unsure = self._walk(held, start)
        if not yes and none and not held.cut and not now:
            # A sign-out rests on what GitHub says now, not on what it said minutes ago. When that has changed, the
            # walk towards "none" begins again from the first, at the next request (one walk to a request).
            fresh, now = self._reach(fresh=True)
            if fresh.digest != held.digest:
                if start:
                    raise BadCursor(STALE_CURSOR, stale=True)
                raise CannotAnswer("The repositories you can reach on GitHub changed while this floor was looking through them. Try again.")
        if not yes:
            if none and not held.cut and now and self._holds_nothing(held):
                self._none_here()
                return {"projects": [], "more": False}   # (nobody to sign out: floors of the caller's own)
            if unsure:
                raise CannotAnswer("GitHub could not be asked which projects here are open to you. Try again shortly.")
            if none and held.cut:
                raise CannotAnswer("None of the repositories this floor looked at is a project open to you here, and GitHub named more than it looks at. "
                                   "Nobody has been signed out.")
        shown = self._listing_of(yes) if yes else []
        more = at < len(held.candidates)
        return {"projects": shown, "more": more, **({"next": f"{at}.{held.digest}"} if more else {})}

    def _door_listed(self) -> str:
        """`door`, on a listed floor, at sign-in: "" let in to at least one; "not_allowed" only on a definite answer
        of none (every candidate a definite no, GitHub's list not cut); "unchecked" whenever anything could not be
        told; "not_yet" when none was found in SIGN_IN_ROUNDS pages and candidates are left (or GitHub's list was
        cut): nobody comes in on a guess, nobody is refused on one, and nobody holds a place with nothing to see."""
        try:
            held, now = self._reach()
            at = 0
            for _ in range(SIGN_IN_ROUNDS):
                yes, at, none, unsure = self._walk(held, at)
                if yes:
                    return ""
                if unsure:
                    return "unchecked"
                if none and held.cut:
                    return "not_yet"
                if none:
                    if not now:                          # (a door is asked with floors made for it: what it found was asked just now)
                        fresh, now = self._reach(fresh=True)
                        if fresh.digest != held.digest:
                            return "unchecked"
                    return "not_allowed"
                if at >= len(held.candidates):
                    return "not_yet"                     # (all no, but not one walk within NONE_SECONDS: not a definite none)
            return "not_yet"
        except CannotAnswer:
            return "unchecked"

    def door_one(self, project: str) -> str:
        """On a listed floor, for a job left for one project (shared.SignIns._run_job), the door for THAT project
        alone: nothing else is asked about, and GitHub is not asked which repositories the person can reach. ""
        let in to it, "not_allowed" not served or not let in, "unchecked" when it cannot be told."""
        try:
            entry = self._serving.has(project)
        except served.Unavailable:
            return "unchecked"
        if entry is None:
            return "not_allowed"
        verdict = self._let_in(entry.id)
        return "" if verdict is True else "not_allowed" if verdict is False else "unchecked"

    # THE REPOSITORIES LISTING (0.144.0, on Edd's word of 30 Dec 2026: "all the other repositories available ... even if
    # they haven't had the Factory installed yet"). What this person can reach where the floor's GitHub App is
    # installed, set up here or not, for the pickers and "All projects": GitHub's own answer to the two /user
    # questions (factory.reach), asked with THIS person's token, kept LISTING_SECONDS in this memory for this person
    # alone, never on disk, never shared. FOR SHOWING ONLY: every action on a listed repository asks GitHub afresh,
    # as it always did; a repository that left their reach inside the ten minutes may still be named to them.
    #   - On a floor given a fixed list the door is exactly as it was: the listing asks with a hub of its own
    #     (`listing_hub`), keeps its own answer, and never calls `_reach` (which lets go of floors, `known` and
    #     `refused`). Whether a repository is on the list is the list itself (no I/O).
    #   - On a listed floor the door's own ask may also be started by the listing (`_reach`, kept KEPT_SECONDS: the
    #     same ask the projects page starts, no second ask of GitHub, and it can only narrow what the door holds).
    #     It reads the store's list for at most LISTING_CHECKED repositories (one read each; the rest "unchecked").
    #   - (0.153.0) Just back from GitHub's page for the app (`back`), a listed floor's listing asks with its own hub too,
    #     since the door's kept ask may be minutes older than what was just given there. The door never sees that answer;
    #     the listing uses it until the door's own ask is the newer.
    #   - The listing's own client, kept answer and lock are named here, where they are made, and in `renew` alone
    #     (tests/test_reach.py, ListingIsApart).
    def available(self, again: bool = False, back: bool = False) -> dict:
        """{"you": the person's login, "accounts": the accounts the app is installed on that GitHub lists for them,
        "repositories": [{"id": OWNER/REPO as GitHub gives it, "public", "pushed" (when GitHub says it was last pushed to, where it says), "factory": "here" (served here; "project" is
        then its name here), "none" (not served here), "not_listed" (a fixed list's: not on this floor's list) or
        "unchecked" (past LISTING_CHECKED)}], "more": GitHub's list was cut, "kind": "list" or "records",
        "installations": [{"account", "selected": given selected repositories only, "count": how many came from it,
        "settings": its own settings page on GitHub, where GitHub gave one of the right form}], "as_of": how many seconds old}.
        `again` (0.145.1, "Look again"): the kept answer is let go if it is a minute old or more (LISTING_AGAIN_SECONDS),
        so GitHub is asked by this at most once a minute for a person. On a listed floor the door's own ask is reused as
        it always is (kept KEPT_SECONDS): the listing never asks it afresh.
        `back` (0.153.0): the person is just back from choosing repositories on GitHub, so GitHub is asked now, however
        new the kept answer is; once in LISTING_AGAIN_SECONDS for a person, and otherwise it is `again`.
        NotFound when this floor does not list (no `listing_reach`); CannotAnswer when GitHub or the list cannot say."""
        if self.listing_reach is None:
            raise NotFound("repositories")
        with self.listing_lock:
            held, asked = self.listing_held, self.listing_back
            again, back = again or back, back and not (asked is not None and 0 <= self.clock() - asked[0] < LISTING_AGAIN_SECONDS)
            # Both limits are held to when the answer was worked out HERE (held[0]), never to its data's age: on a listed
            # floor the data is the door's own ask, up to KEPT_SECONDS old, and "Look again" must not read the store's
            # list again on every press while it is (scan of #230). The data's age (held[1]) is only what is said.
            if held is not None and not back and 0 <= self.clock() - held[0] < (LISTING_AGAIN_SECONDS if again else LISTING_SECONDS):
                return {**held[2], "as_of": max(0, int(self.clock() - held[1]))}
            reach = self.listing_reach
            if self.listed and not back:
                hint, _ = self._reach()                  # (CannotAnswer passes)
                candidates, more, accounts, seats = hint.candidates, hint.cut, hint.accounts, hint.installations
                made = hint.when                         # (as old as the door's own ask it was made from)
                if asked is not None and asked[1] is not None and asked[0] > made:      # the listing's own ask, at a return from GitHub, is newer
                    made, found = asked
                    candidates, more, accounts, seats = found.candidates, found.more, found.accounts, found.installations
            else:
                if back:
                    self.listing_back = (self.clock(), None)      # counted whether GitHub answers or not
                with self.making:                        # (made once, under the lock a renewal takes, so it has the token held now)
                    if self.listing_hub is None:
                        self.listing_hub = reach.UserHub(self.token, opener=self.way())
                    hub = self.listing_hub
                try:
                    found = reach.reachable(hub)
                except reach.Unknown as e:
                    raise CannotAnswer(str(e)) from e
                candidates, more, accounts, seats = found.candidates, found.more, found.accounts, found.installations
                made = self.clock()
                if back:
                    self.listing_back = (made, found)
            rows = []
            if self.listed:
                for n, one in enumerate(candidates):
                    if n >= LISTING_CHECKED:
                        rows.append({"id": one.name, "public": one.public, "factory": "unchecked", **({"pushed": one.pushed} if one.pushed else {})})
                        continue
                    try:
                        entry = reach.served_entry(one, self._serving)      # one read of the store's list
                    except served.Unavailable as e:
                        raise CannotAnswer(str(e)) from e
                    rows.append({"id": one.name, "public": one.public, "factory": "here", "project": entry.id} if entry is not None
                                else {"id": one.name, "public": one.public, "factory": "none"})
                    if one.pushed:
                        rows[-1]["pushed"] = one.pushed
            else:
                given = {name.lower(): name for name in every_one(self.serving)}      # A WALK (the fixed list itself: no I/O)
                for one in candidates:
                    name = given.get(one.name.lower())
                    rows.append({"id": one.name, "public": one.public, "factory": "here", "project": name} if name
                                else {"id": one.name, "public": one.public, "factory": "not_listed"})
                    if one.pushed:
                        rows[-1]["pushed"] = one.pushed
            body = {"you": (self.login() or {}).get("login"), "accounts": list(accounts), "repositories": rows, "more": bool(more),
                    "kind": "records" if self.listed else "list",
                    "installations": [{"account": one.account, "selected": bool(one.selected), "count": one.count, **({"settings": one.settings} if one.settings else {})}
                                      for one in seats]}
            self.listing_held = (self.clock(), made, body)
            self.listing_numbers = {one.account.lower(): (one.account, one.number) for one in seats if one.account and one.number}
            return {**body, "as_of": max(0, int(self.clock() - made))}

    def role(self, login: str) -> dict:
        """{"account": its name, "role": roles.py's word for this person there}, on a floor with roles, for an account the
        app is installed on that GitHub lists for them. NotFound otherwise; CannotAnswer when GitHub cannot say.
        FOR SHOWING ONLY: a kept answer never decides anything, and nothing obeys a role yet (factory/roles.py)."""
        if self.roles is None:
            raise NotFound("roles")
        from . import roles                              # noqa: PLC0415  (loaded already: `self.roles` is one of its)
        self.available()                                 # GitHub's own list, kept as ever: the names and numbers of the accounts
        name, number = self.listing_numbers.get(login.lower()) or (None, None)
        if number is None:
            raise NotFound(login)
        with self.roles_lock:                            # (one at a time for a session: a page that asks twice asks the office once)
            held = self.roles_held.get(number)
            if held is None or not 0 <= self.clock() - held[0] < (roles.UNKNOWN_SECONDS if held[1] == roles.UNKNOWN else roles.KEPT_SECONDS):
                found = self.roles.ask(number, name, self.office_token())
                held = self.roles_held[number] = (self.clock(), found)
        return {"account": name, "role": held[1]}

    def _key_owner(self, login: str | None) -> tuple:
        """(level, number, who is asking, may they) for an organisation's AI key, or with no name (or their own) the person's. Whether they run
        the organisation is asked of GitHub now, with their own access, every time."""
        me = self.login() or {}
        if type(me.get("id")) is not int or not isinstance(me.get("login"), str):
            raise CannotAnswer("Who you are on GitHub could not be told just now. Try again in a moment.")
        if not login or login.lower() == me["login"].lower():
            return "person", me["id"], me, True
        if not hoppers.LOGIN.fullmatch(login):
            raise NotFound(login)
        try:
            said = membership(self.token, login, self.way())
        except urllib.error.HTTPError as e:
            e.close()                                    # (a refusal is an answer, and holds its connection until it is closed)
            if e.code in (403, 404):                     # not theirs, or an organisation the floor's GitHub App is not on
                return "organisation", None, me, False
            raise CannotAnswer("GitHub could not be read just now. Try again in a moment.") from e
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise CannotAnswer("GitHub could not be read just now. Try again in a moment.") from e
        of = said.get("organization") if isinstance(said, dict) and isinstance(said.get("organization"), dict) else {}
        runs = said.get("state") == "active" and said.get("role") == "admin" and str(of.get("login") or "").lower() == login.lower() and type(of.get("id")) is int if of else False
        return "organisation", of.get("id") if runs else None, me, runs

    def keys(self, login: str | None = None) -> dict:
        """An organisation's AI key, for somebody who runs it; or the person's own: {"here", "level", "key": ai_keys.shown or None, "may"}."""
        if self.ai_keys is None or not self.deciding:
            return {"here": False}
        if self.ai_keys.given:
            return {"here": False, "given": True}
        from . import ai_keys
        level, number, _, may = self._key_owner(login)
        try:
            return {"here": True, "level": level, "may": may, "key": self.ai_keys.look(level, number) if may else None}
        except ai_keys.KeyRefused as e:
            raise CannotAnswer(str(e)) from None

    def set_key(self, asked: dict) -> dict:
        if self.ai_keys is None or self.ai_keys.given:
            raise decide.Refused(NO_KEYS)
        if not self.deciding:
            raise decide.Refused(WRITE_OFF)
        of = asked.get("of")
        if of is not None and not isinstance(of, str):
            raise decide.Refused("Whose key is not known.")
        level, number, me, may = self._key_owner(of)
        if not may:
            raise decide.Refused("Only an owner of this organisation can change its AI key.")
        change_key(self.ai_keys, level, number, asked, me)
        return self.keys(of)

    def _none_here(self) -> None:
        """(Listed.) A definite answer that nothing here is open to this person: the session is ended (`closer`), and
        NotServed says so, in words that do not say GitHub took their access away: the cause may as well be that
        none of their projects is served here."""
        if self.closer is None:
            return
        self.closer()
        raise NotServed(NOT_SERVED)

    def door(self) -> str:
        """At sign-in: "" when GitHub lets this person in to at least one project, "not_allowed" when it says no
        to every one, "unchecked" when it let them in to none and would not say about some. (Listed: and
        "not_yet", `_door_listed`.)"""
        if self.listed:
            return self._door_listed()
        found = self._ask_all()
        if any(verdict is True for verdict in found.values()):
            return ""
        return "unchecked" if any(verdict is None for verdict in found.values()) else "not_allowed"

    def names(self) -> list[str]:
        """The projects GitHub lets this person in to now. With none: SignedOut when GitHub said no to every one
        (the session is ended), CannotAnswer when it would not say about some. Never an empty list on a guess.
        (Listed: those on the first page, `page`.)"""
        if self.listed:
            return [one["id"] for one in self.page()["projects"]]
        found = self._ask_all()
        yes = [name for name, verdict in found.items() if verdict is True]
        if not yes and found:
            self._all_no()
            if any(verdict is None for verdict in found.values()):
                raise CannotAnswer("GitHub could not be asked which projects here are open to you. Try again shortly.")
        return yes

    def shown(self) -> tuple[list[dict], bool]:
        """(`listing`, whether there is a next page: only ever True on a listed floor, whose first page it is)."""
        if not self.listed:
            return self.listing(), False
        first = self.page()
        return first["projects"], first["more"]

    def listing(self) -> list[dict]:
        """The projects this person is let in to, each with what they may do there. One GitHub will not answer
        about just now, having said yes a short while ago, is listed by that yes for as long as it is still
        shown (`Projects._still_let_in`), to look at only. (Listed: the first page, `page`.)"""
        if self.listed:
            return self.page()["projects"]
        return self._listing_of(self.names())

    def _listing_of(self, names: list) -> list[dict]:
        def ask(name):
            floor = self._floor(name)
            try:
                return name, floor, floor.access(name)
            except CannotAnswer:
                return name, floor, None
        # (0.160.23: side by side, each with a GitHub of its own to ask. One after another they added up.)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            asked = list(pool.map(ask, names)) if len(names) > 1 else [ask(name) for name in names]
        found = []
        for name, floor, allowed in asked:
            if allowed is None:
                if floor.room is None:                   # no door (your own machine): the project is the one there is, whatever can be said of it
                    found.append({"id": name})
                    continue
                if getattr(floor, "standing", None) is None:
                    continue
                allowed = {"standing": floor.standing, "archived": None, "may": [LOOK]}
            found.append({"id": name, "standing": allowed["standing"], "archived": allowed["archived"], "may": allowed["may"]})
            if hasattr(floor, "begin"):                  # (a project never read yet is read now, before it is opened: shared.Projects.begin)
                floor.begin(name)
        return found

    def opened(self, project: str) -> tuple[Projects, str]:
        """(`floor(project)`, the project's own name: what every question about it is then asked under). On the
        fixed list that is the name asked for; on a listed floor, the name its record gives, whatever capitals the
        project was asked for in. Every route for a project comes through here first (`answer`, `act`)."""
        if self.listed:
            return self._floor_listed(project)
        return self.floor(project), project

    def _on_demand(self, project: str) -> tuple[Projects, str]:
        """(Listed.) A project asked for by name that GitHub has not let this person in to in this session (`known`):
        asked about now, on its own, but ONLY when it is among the candidates, the repositories GitHub has already
        said this person can reach. Then it is held to the store's list (one read) and, if served, asked about
        exactly as the walk asks (`_let_in`: one question to GitHub with their own access, unless an answer is kept,
        a no for REFUSED_SECONDS). Any other name is NotFound with nothing asked of the store or GitHub."""
        held, _ = self._reach()
        at = held.index.get(project.lower())
        if at is None:                                   # not among the repositories GitHub says they can reach: nothing is asked
            raise NotFound(project)
        try:
            entry = self.reaching.served_entry(held.candidates[at], self._serving)
            if entry is None:                            # not served: the same answer as a name nobody has heard of
                raise NotFound(project)
            name = self._same_repository(entry.id)
        except served.Unavailable as e:
            raise CannotAnswer(str(e)) from e
        verdict = self._let_in(name)
        if verdict is None:
            raise CannotAnswer("GitHub could not be asked whether this project is open to you. Try again shortly.")
        if verdict is False:
            raise NotFound(project)
        try:
            return self._floor(name), name
        except served.Unavailable as e:
            raise CannotAnswer(str(e)) from e

    def _floor_listed(self, project: str) -> tuple[Projects, str]:
        """`floor`, on a listed floor. The record is read on every question (served.Listed keeps an answer five
        seconds), so a record removed or lapsed shuts the project to everybody within about that long."""
        if not any(name.lower() == project.lower() for name in list(self.known)):
            return self._on_demand(project)              # never let in, as far as this session knows: only a candidate is asked about
        try:
            entry = self._serving.has(project)
        except served.Unavailable as e:
            raise CannotAnswer(str(e)) from e
        if entry is None:                                # not served: the same answer as a name nobody has heard of
            raise NotFound(project)
        try:
            project = self._same_repository(entry.id)    # (its record's spelling now: what was held under an earlier one is moved to it)
        except served.Unavailable as e:
            raise CannotAnswer(str(e)) from e
        if project not in self.known:                    # (known under another repository's record: asked about as any other name)
            return self._on_demand(project)
        try:
            floor = self._floor(project)
        except served.Unavailable as e:
            raise CannotAnswer(str(e)) from e
        verdict = self._let_in(project)
        if verdict is True:
            return floor, project
        if verdict is None:
            # GitHub said yes before and now does not answer, or the list could not be read: as on the fixed list,
            # never a no. (A project GitHub never said yes to is not in `known`, above.)
            raise CannotAnswer("GitHub could not be asked whether this project is still open to you. Try again shortly.")
        # A no. Perhaps the last project that was theirs: when every project they have been let in to says no, the
        # first page is walked with what GitHub says afresh, and when that is a definite none (every candidate a
        # definite no, within that one page) the sign-in ends here (`_none_here`). Whatever cannot be told, and a
        # person with more candidates than one page looks at, is left be: the listing walks the rest.
        now = self.clock()
        if all((one := self.refused.get(name)) and one[1] is False and 0 <= now - one[0] < one[2] for name in self.known):
            try:
                held, _ = self._reach(fresh=True)
                yes, _, none, _ = self._walk(held, 0)
            except CannotAnswer:
                yes, none, held = [], False, None
            if not yes and none and not held.cut and self._holds_nothing(held):
                self._none_here()
        raise NotFound(project)

    def floor(self, project: str) -> Projects:
        """The one project's `Projects`, for a question about it: only when this person is let in to it now.
        Every route for a project comes through here first (`answer`, `act`)."""
        if self.listed:
            return self._floor_listed(project)[0]
        # THE ONE QUESTION, for a signed-in person's floors: does this server serve that project? Asked before
        # anything else, and of nobody (the fixed list). A list kept in the store may raise served.Unavailable
        # here: that is to be answered as CannotAnswer, at this line. (Floors given whole, with no list handed
        # over, are looked up as they were given, whatever their names.)
        if (project not in self.floors) if self._serving is None else (self._serving.has(project) is None):
            raise NotFound(project)
        floor = self.floors.get(project)
        if floor is None:
            # Not made yet. Behind a door, a project this session has never been let in to is answered here, as
            # below: nothing is asked of anybody, and nothing is made for it. Otherwise it is made now (`maker`),
            # asking nothing either.
            if self.door_shut and project not in self.known:
                raise NotFound(project)
            floor = self._floor(project)
        if floor.room is None:
            return floor
        if project not in self.known:                    # never let in, as far as this session knows: nothing is asked
            raise NotFound(project)
        verdict = self._let_in(project)
        if verdict is True:
            return floor
        # GitHub said yes before, and now does not answer; or it refused the token and could not be asked to renew it.
        if verdict is None and (getattr(floor, "let_in_at", None) is not None or self._unasked(project)):
            raise CannotAnswer("GitHub could not be asked whether this project is still open to you. Try again shortly.")
        if verdict is False:
            # Perhaps the last floor that was theirs. When GitHub's last word on every floor they have been let in
            # to is a no, it is asked about the rest as well (as the listing asks), and if every answer is a no
            # the sign-in ends here.
            now = self.clock()
            if all((one := self.refused.get(name)) and one[1] is False and 0 <= now - one[0] < one[2] for name in self.known):
                self._ask_all()
                self._all_no()
        raise NotFound(project)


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
                              else person(actor.get("id")) if actor.get("kind") == "person" else None,
                              # passed by the automatic review alone, because unattended mode is on (docs/UNATTENDED.md)
                              **({"alone": True} if step == "review_passed" and (e.get("reason") or {}).get("code") == "review.pass_unattended" else {})})
        if change.get("ended") and not any(s["change"] == change["number"] and s["step"] in ("merged", "closed") for s in steps):
            steps.append({"when": change["ended"], "change": change["number"], "step": "merged" if change in report["accepted"] else "closed", "by": None})
    for line in report.get("lines") or []:
        for item in line.get("recent") or []:
            steps.append({"when": item["when"], "line": line["line"], "step": item["what"], "carries": item.get("carries") or [],
                          "by": person(item.get("by")) if item.get("by_hand") else None, "why": item.get("why"), "station": item.get("station"),
                          **({"alone": True} if item.get("unattended") else {}), **({"batch": True} if item.get("batch") else {})})
    steps.sort(key=lambda s: s["when"])
    return {"from": steps[0]["when"] if steps else report["as_of"], "to": report["as_of"], "days": report["days"], "steps": steps, "changes": changes,
            "kept": False}


def with_intake(projects, shape: dict) -> dict:
    """The factory's shape, with whether this server takes requests through the door (docs/REQUESTS.md); nothing about keys."""
    return {**shape, "intake": "on" if getattr(projects, "intake", False) else "off"}


def opening(projects: Projects, name: str) -> dict:
    """(0.160.23) All a page needs to show a project, in one answer, each part exactly as its own address gives it. Asked one after
    another they were five trips, and on AWS Lambda perhaps five copies to start. `state` and `history` are None where there is no reading yet."""
    said = {"describe": with_intake(projects, projects.describe(name)), "access": projects.access(name), "state": None, "history": None}
    try:
        state = projects.state(name)
        said.update(history=projects.history(name), state=state)
    except CannotAnswer:                                 # (one is being made, or cannot be: the page asks by its own address, and is told there)
        pass
    kept = projects.last_requests(name) if hasattr(projects, "last_requests") else None
    return {**said, "requests": kept} if kept else said


def answer(projects: Projects, path: str, headers, guide: str = SETUP_GUIDE, offers: dict | None = None) -> tuple[int, dict]:
    """(status, body) for a GET of an API path. Every route asks who is asking first. `guide`: the setup guide's
    address, handed to the page when a project is not set up yet (NotSetUp). `offers`: what the repositories listing
    is sent with, from the floor's own settings (`connect`: GitHub's page to install the app on another account;
    `set_up`: the account service's setup page), each only where set."""
    asker = who(headers)
    if LOOK not in asker["may"]:
        return 403, {"error": "You may not look at this."}
    path, _, query = path.partition("?")
    path = path.rstrip("/")
    if path == "/api/v1/me":
        me = (projects.login() or {}) if asker["where"] == "local" else {}      # on your own machine, you are whoever the GitHub access is
        return 200, {**asker, "login": asker["login"] or me.get("login"), "name": me.get("name"), "factory_version": __version__,
                     "read_only": not getattr(projects, "deciding", False), **({"ai_keys": True} if getattr(projects, "ai_keys", None) is not None else {})}
    if path == "/api/v1/repositories":
        # (0.144.0) What this person can reach where the floor's GitHub App is installed, set up here or not: only on
        # a floor that signs people in (Floors.available). Anywhere else there is no such thing here.
        if not isinstance(projects, Floors) or projects.listing_reach is None:
            return 404, {"error": "This floor does not list repositories: it signs nobody in."}
        try:
            asked = urllib.parse.parse_qs(query or "")
            again, back = asked.get("again") == ["1"], asked.get("back") == ["1"]      # (0.145.1) "Look again"; (0.153.0) just back from GitHub: each at most once a minute
            return 200, {**projects.available(again, back), "guide": guide, **(offers or {})}
        except SignedOut as e:
            return 401, {"error": str(e), "sign_in": True, "ended": e.ended}
        except CannotAnswer as e:
            return 503, {"error": str(e)}
    if path == "/api/v1/role":
        # What this person is in one organisation, on a floor with roles (Floors.role). Anywhere else, nothing here.
        of = urllib.parse.parse_qs(query or "").get("of") or [""]
        try:
            if not isinstance(projects, Floors) or len(of) != 1:
                raise NotFound("roles")
            return 200, projects.role(of[0])
        except NotFound:
            return 404, {"error": "There is nothing at that address."}
        except SignedOut as e:
            return 401, {"error": str(e), "sign_in": True, "ended": e.ended}
        except CannotAnswer as e:
            return 503, {"error": str(e)}
    if path == "/api/v1/keys":
        # An organisation's AI key (`of`), or the person's own (ai_keys.py): never the key itself.
        of = urllib.parse.parse_qs(query or "").get("of") or [None]
        try:
            return 200, projects.keys(of[0]) if isinstance(projects, Floors) else {"here": False, **({"given": True} if getattr(projects, "ai_keys", None) else {})}
        except NotFound:
            return 404, {"error": "There is nothing at that address."}
        except CannotAnswer as e:
            return 503, {"error": str(e)}
    if path == "/api/v1/projects":
        # Behind a sign-in: only the projects this person is let in to, each with what they may do there (Floors).
        try:
            if listed(projects):                           # a listed floor answers a page at a time: `more`, and `next` to ask with as `after`
                after = urllib.parse.parse_qs(query, keep_blank_values=True).get("after") if query else None
                if after is not None and len(after) != 1:
                    return 400, {"error": BAD_CURSOR}
                return 200, with_summaries(projects, projects.page(after[0] if after else None))
            return 200, with_summaries(projects, {"projects": projects.listing() if isinstance(projects, Floors) else [{"id": name} for name in projects.names()]})
        except BadCursor as e:
            return (409, {"error": str(e), "restart": True}) if e.stale else (400, {"error": str(e)})
        except SignedOut as e:
            return 401, {"error": str(e), "sign_in": True, "ended": e.ended}
        except CannotAnswer as e:
            return 503, {"error": str(e)}
    shown = PICTURES.fullmatch(path) or CHANGE_PICTURES.fullmatch(path)
    if shown and PROJECT.fullmatch(shown["project"]):
        of = urllib.parse.parse_qs(query or "").get("head") or []
        if shown.re is CHANGE_PICTURES and not (len(of) == 1 and decide.release_gate.SHA.fullmatch(of[0])):
            return 400, {"error": "Which version of that change is not known."}
        try:
            name = shown["project"]
            if isinstance(projects, Floors):
                projects, name = projects.opened(name)
            return 200, projects.request_pictures(name, int(shown["number"])) if shown.re is PICTURES else projects.change_pictures(name, int(shown["number"]), of[0])
        except NotFound:
            return 404, {"error": "This server does not answer for that project."}
        except SignedOut as e:
            return 401, {"error": str(e), "sign_in": True, "ended": e.ended}
        except (decide.Refused, CannotAnswer) as e:
            return 409, {"error": str(e)}
    talk = TALK_READ.fullmatch(path)
    if talk and PROJECT.fullmatch(talk["project"]):
        asked = urllib.parse.parse_qs(query or "")
        try:
            turn, at = (int((asked.get(k) or ["0"])[0]) for k in ("turn", "at"))
        except ValueError:
            return 400, {"error": "Which part of the conversation is not known."}
        try:
            name = talk["project"]
            if isinstance(projects, Floors):
                projects, name = projects.opened(name)
            if asked.get("work"):                        # what was said of the work, whole; or ("answer") the newest answer alone
                return 200, projects.work_read(name, int(talk["number"]), asked["work"][0] == "answer")
            return 200, projects.talk_read(name, int(talk["number"]), max(0, turn), max(0, at))
        except NotFound:
            return 404, {"error": "This server does not answer for that project."}
        except SignedOut as e:
            return 401, {"error": str(e), "sign_in": True, "ended": e.ended}
        except (decide.Refused, CannotAnswer) as e:
            return 409, {"error": str(e)}
    route = ROUTE.fullmatch(path)
    if not route or not PROJECT.fullmatch(route["project"]):
        return 404, {"error": "There is nothing at that address."}
    name = route["project"]
    try:
        if isinstance(projects, Floors):                   # a signed-in person's floors: this one, if they are let in to it (and its own name)
            projects, name = projects.opened(name)
        if query == "fresh=1" and route["what"] == "state":     # the page's "Read again": the person asked for it
            projects.forget(name)
        if query == "watch=1" and route["what"] == "state":     # after a decision: read again behind, and hand out what there is
            projects.watch(name)
        if route["what"] == "open":
            return 200, opening(projects, name)
        # The cost is asked for by its own request alone (the page's "Cost"): nothing else works it out.
        body = getattr(projects, {"cost": "what_it_cost", "my-requests": "my_requests"}.get(route["what"], route["what"]))(name)
        if route["what"] == "describe":
            body = with_intake(projects, body)
    except NotFound:
        return 404, {"error": "This server does not answer for that project."}
    except SignedOut as e:
        return 401, {"error": str(e), "sign_in": True, "ended": e.ended}
    except CannotAnswer as e:
        # (`progress`: how far the reading that is being made has got, where the server says: shared.Progress.)
        # (`not_set_up`: the project has no factory file yet, and `guide` is where to read how to set it up.)
        return 503, {"error": str(e), **({"reading": True, **({"progress": e.progress} if getattr(e, "progress", None) else {})} if isinstance(e, NotYet) else {}),
                     **({"not_set_up": True, **({"guide": guide} if guide else {})} if isinstance(e, NotSetUp) else {})}
    return 200, body


def act(projects: Projects, path: str, headers, body: bytes) -> tuple[int, dict]:
    """(status, body) for a POST: one of the two things a person may decide. Every route asks who is asking first."""
    asker = who(headers)
    if LOOK not in asker["may"]:
        return 403, {"error": "You may not do this."}
    own = path.rstrip("/") == "/api/v1/keys"             # an organisation's AI key, or the person's own (Floors.set_key)
    route = ACT.fullmatch(path.rstrip("/"))
    if not own and (not route or not PROJECT.fullmatch(route["project"])):
        return 404, {"error": "There is nothing at that address."}
    try:
        asked = json.loads(body.decode("utf-8")) if body else {}
        if not isinstance(asked, dict):
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        return 400, {"error": "The request could not be read."}
    try:
        if own:
            if not isinstance(projects, Floors):
                raise decide.Refused(NO_KEYS)
            return 200, projects.set_key(asked)
        name = route["project"]
        if isinstance(projects, Floors):
            projects, name = projects.opened(name)
        if route["what"] == "keys":
            return 200, projects.set_key(name, asked)
        if route["what"] == "requests-most":
            return 200, projects.set_requests_most(name, asked)
        return 200, projects.act(name, route["what"], asked)
    except NotFound:
        return 404, {"error": "This server does not answer for that project."}
    except SignedOut as e:
        return 401, {"error": str(e), "sign_in": True, "ended": e.ended}
    except decide.NotKnown as e:
        return 409, {"error": str(e), "not_known": True}
    except (decide.Refused, CannotAnswer) as e:
        return 409, {"error": str(e)}


def ask(projects: Projects, path: str, headers, body: bytes) -> tuple[int, dict]:
    """(status, body) for a POST of the Request page (ASKS): send a request, or cancel one of the person's own."""
    asker = who(headers)
    if LOOK not in asker["may"]:
        return 403, {"error": "You may not do this."}
    route = ASKS.fullmatch(path)
    if not route or not PROJECT.fullmatch(route["project"]):
        return 404, {"error": "There is nothing at that address."}
    try:
        asked = json.loads(body.decode("utf-8")) if body else {}
        if not isinstance(asked, dict):
            raise ValueError
    except (ValueError, UnicodeDecodeError, RecursionError):
        return 400, {"error": "The request could not be read."}
    name = route["project"]
    try:
        if isinstance(projects, Floors):
            projects, name = projects.opened(name)
        if route["number"] and route["what"] == "send-back":
            return 200, projects.send_back_request(name, int(route["number"]), asked.get("reason"), asked.get("head"), asked.get("pictures"))
        if route["number"] and route["what"] == "accept":
            return 200, projects.accept_request(name, int(route["number"]), asked.get("head"), asked.get("pictures"))
        if route["number"] and route["what"] == "talk":
            return 200, (projects.work_say if asked.get("work") is True else projects.talk_say)(name, int(route["number"]), asked.get("text"))
        if route["number"] and route["what"] == "go":
            return 200, projects.talk_go(name, int(route["number"]), asked.get("version"), asked.get("digest"))
        if route["number"]:
            return 200, projects.cancel_request(name, int(route["number"]))
        return 200, projects.send_request(name, asked)
    except NotFound:
        return 404, {"error": "This server does not answer for that project."}
    except SignedOut as e:
        return 401, {"error": str(e), "sign_in": True, "ended": e.ended}
    except (decide.Refused, CannotAnswer) as e:
        return 409, {"error": str(e)}


WORDS_ARE_THEIRS = "Only the person can add words to their request while it is built."
_LOCAL_TALKS = None                 # a floor with no shared store keeps its conversations in this process (intake.Talks)
_LOCAL_TALKS_LOCK = threading.Lock()

COOKIE = "factory_session"
ATTEMPT_COOKIE = "factory_signin"   # ties a browser to the one-click sign-in it began, for the few minutes that takes
SESSION_SECONDS = 12 * 3600      # how long a sign-in lasts at most when its token cannot be renewed; the token's own life ends it sooner
RENEWED_SECONDS = 7 * 24 * 3600  # how long a sign-in lasts at most when its token can be renewed: then the person signs in again
RENEW_BEFORE = 600               # a token is renewed this long before it lapses (a reading can take a minute or more)
RENEW_AGAIN = 30                 # when GitHub could not be asked to renew, it is not asked again sooner than this
ATTEMPT_SECONDS = 600            # how long a one-click sign-in has to come back from GitHub: as long as GitHub's own code lasts
WRONG_STATES = 5                 # how many times a browser may come back without the attempt's own state before the attempt is spent
MAX_SESSIONS = 200               # people signed in or signing in at once. When that is reached, a sign-in begun and never
                                 # finished gives up its place to a new one, the oldest first: codes nobody typed in cannot
                                 # keep people out for long.
SAFE_SECONDS = 120               # ...but not in its first two minutes, which are enough to finish in: a crowd that keeps
                                 # beginning sign-ins cannot put out somebody who is typing their code. When the house is
                                 # full and every unfinished sign-in is that young, or everybody is signed in, a newcomer
                                 # is turned away.

# SIGNING IN BY ITSELF (`--sign-in-auto on`, FACTORY_SIGN_IN_AUTO=on: docs/APP.md, "Signing in by itself"). Off unless
# an operator asks for it, and only on a hosted floor that signs people in with one click. With it on, a person's own
# visit to the floor's page, from a browser with no sign-in here and nothing that says to wait, begins the one-click
# sign-in by itself (`handler`: its answer to "/", and `_by_itself`). Everything else is as it always was.
AUTO_COOKIE = "factory_auto"     # as `__Host-factory_auto`: whether this browser may be taken to GitHub by itself now. Its value is one of the
                                 # fixed words below, never anything of anybody's; Secure, HttpOnly, SameSite=Lax, Path=/
AUTO_TRY = 60                    # "try": given by the page's address, for the one step to /signin/auto that follows at once. Only it lets that step begin
AUTO_REST = 12 * 3600            # "rest": a sign-in was begun by itself, or one came back refused or failed: the button, not another one by itself, for this long
AUTO_OUT = RENEWED_SECONDS       # "out": signed out here: for as long as a sign-in may last
                                 # ("in": signed in: for as long as that session has left)
AUTO_MOST = 2                    # sign-ins begun by themselves for one caller in ten minutes; each counts within the caller's Callers allowance too
AUTO_HOUSE = 150                 # one is begun only while fewer than this many of the MAX_SESSIONS places are taken, and it never puts anybody out
AUTO_BUSY = "This floor begins no sign-in by itself while it is this busy."      # (never shown: the person is given the page with its button)
AUTO_SAID = "To sign in now, press “Try again”."
NOT_A_VISIT = ("Sec-Purpose", "Purpose", "X-Purpose", "X-Moz")      # a browser fetching ahead (prefetch, prerender) says so in one of these


class SignIns:
    """The people signed in to a server that has no access of its own (`--sign-in`), and those part-way through.

    Each person who signs in gets floors of their own (`Floors`: a `Projects` for each project), reading and
    deciding with THEIR token, and keeping what it reads in memory only: one person's reading is never handed to
    another except through a project's `Room`. Sessions are named by a long random id in a cookie the page's
    script cannot read. Tokens live in memory, never on disk or in a log (but see KEPT BEYOND A RESTART, below).

    TWO WAYS IN, and one door. With a code (`begin`, `check`: GitHub's device flow, which needs no secret), or,
    when the server was given the GitHub App's client secret, with one click (`start`, `came_back`: GitHub's web
    flow). Either way the token is the person's, the door then asks GitHub what they may do on each project, and
    the same places and limits apply.

    ONE WAY OR THE OTHER, never both. A code can be begun by one person and typed in by another who was talked
    into it, and the one who began it is then signed in as the one who typed. One click cannot be turned that
    way. So a server that has the secret refuses the code way altogether (`begin`), and asks GitHub nothing.

    WHEN THE DOOR SAYS NO TO EVERYTHING. Somebody GitHub no longer lets in to any project here (an answered no on
    each, never "could not say") is signed out: the session and both tokens are forgotten (`_close`).

    A SIGN-IN THAT GOES ON. A GitHub App's token lasts eight hours and comes with a refresh token, good once, for
    the next pair. Both are kept here, in memory, with the session. The token is renewed shortly before it lapses,
    when the person next asks for something (`projects_for`), or when GitHub refuses it (`Renewing`): one renewal
    at a time for a session. If GitHub refuses the renewal the session ends, and the person signs in again.

    KEPT BEYOND A RESTART, only on a server told to (`staying`: stay.py, `--keep-sign-ins`). Then each session's
    REFRESH token is also kept outside this run, locked by AWS KMS, under a hash of the session's id; the token
    itself never is. After a restart nobody is signed in until their cookie arrives (`_wake`): its record is
    unlocked, GitHub is asked to renew, the new refresh token is put in the old one's place, and the door is
    asked afresh, exactly as at sign-in. Any no along the way and they sign in again, as they always did. The
    session ends when it would have ended: a restart never moves that. Without `staying` nothing of a sign-in
    is kept anywhere but here, in memory."""

    def __init__(self, client_id: str, project, deciding: bool = False, opener=signin.straight, clock=time.time, make=None, let_in: str = "", standing=None, history=None,
                 secret: str = "", address: str = "", staying=None, serving=None, listed: bool = False, reaching=None, listing=None):
        # The clock is the wall's: a session's hours pass while the machine sleeps too.
        self.client_id, self.deciding, self.opener, self.clock = client_id, deciding, opener, clock
        # A LISTED FLOOR (`listed`): its projects are records in the store (`serving`, a served.Listed), added and
        # removed while it runs, and none is given at start. It has no first project: `project` is None, `projects`
        # is empty, `room` is None, and the door is each person's own (Floors.door, with `reaching`: factory.reach).
        self.listed, self.reaching = bool(listed), reaching
        # (0.144.0) `listing`: factory.reach for the repositories listing alone (Floors.available), on any floor that
        # signs people in. Never the door's: on the fixed list `reaching` stays None and the door is as it was.
        self.listing = listing
        self.roles = None                                # (factory.roles' Roles, on a floor given FACTORY_ROLES: `build`)
        self.ai_keys = None                              # (people's own AI keys, ai_keys.py: `build`)
        if self.listed:
            if type(serving) is not served.Listed or reaching is None or standing is not None or (project if isinstance(project, str) else list(project)):
                raise ValueError("A listed floor is given its list (served.Listed) and the way to ask GitHub what a person can reach, and no projects, and asks the door itself.")
            self.projects, self.project, self.serving = [], None, serving
            project = None
        else:
            # One project (a name) or several (a list of names). `project` is the first: where there is one, the only one.
            # (THE FIRST PROJECT: `self.project`; a listed floor, above, has none, nor `room` nor `asked`.)
            self.projects = [project] if isinstance(project, str) else list(project)
            project = self.project = self.projects[0]
            # What this server serves: the same projects, as the one list every question is asked of (served.Fixed,
            # made once at start by `build`, or here). Whether one project is served: `serving.has` (Floors.floor).
            self.serving = serving if serving is not None else served.Fixed(self.projects)
            if every_one(self.serving) != tuple(self.projects):
                raise ValueError("The list of projects served is not the projects given.")
        # Whom to let in once GitHub says who they are: "" anybody who signs in (your own machine), "write" those
        # GitHub lets write to the project, "read" those it lets read it. Asked of GitHub with the person's own access.
        # (`asked` is the door for a maker of the caller's own that makes ONE project's floor, and asks about the
        # first project given: THE FIRST PROJECT, which a listed floor has not, and refuses. Floors ask project by
        # project, `Floors.door`.)
        def asked(mine):
            if project is None:                          # (a listed floor: there is no first project to ask about; its door is Floors.door)
                raise TypeError("A listed floor has no first project to ask the door about.")
            try:
                return mine.access(project)["standing"]
            except CannotAnswer as e:                    # GitHub says there is no such project for them: that is an answer
                if isinstance(e.__cause__, urllib.error.HTTPError) and e.__cause__.code == 404:
                    return "none"
                raise
        self.let_in, self.standing, self.own_door = let_in, standing or asked, standing is None
        # Behind a door, everybody let in to a project may read it: they share its history and its newest reading
        # (Room). One Room for each project, and nothing shared between two projects: made the first time anybody's
        # floor for the project is made (`OnDemand`, `room_for`), for everybody let in to it after.
        # `history`: kept beyond this run (--keep). One project's (THE FIRST PROJECT's: where there is one, the only
        # one), or each project's own: {project: its own}, or build's OnDemand, which makes it when first wanted.
        kept_ones = history if isinstance(history, (dict, OnDemand)) else {project: history}

        def room_for(name):
            """THE MAKER of a project's Room, here: everybody's in this copy who is let in to it. (On a listed floor
            it is handed the record's entry, and the Room is for that one repository: `kept_as`, OnDemand.)"""
            if not self.listed:
                return Room(LET_IN[let_in], kept_ones.get(name))
            room = Room(LET_IN[let_in], kept_ones.get(name.id))
            room.kept_as = kept_name(name)
            return room
        self.rooms = OnDemand(room_for, self.serving, kept=self.listed) if let_in else {}

        def person(token):
            """A signed-in person's floors: each project's made when first wanted (`Floors.maker`), with the token
            the person holds then, behind the project's Room."""
            mine = self.floors_for(token, door=bool(let_in), deciding=deciding)
            hub = lambda name, tok: kept.KeptHub(name, tok, kept.Store(), opener=Renewing(kept.Keepalive(), mine))      # noqa: E731
            def make(name):
                floor = Projects({name: mine.token}, deciding=deciding, whoami=mine.whoami, hub=hub, histories=lambda name: kept_history.History(), room=self.rooms.get(name),
                                 **self.entry_for(name))
                floor.ai_keys = self.ai_keys
                return floor
            mine.maker = make
            return self.up_front(mine)
        self.make = make or person
        # One click: only for a server at an https address of its own, given the app's secret. The secret is held
        # where nothing prints it, and goes to GitHub's token address alone (signin.exchange, signin.renew).
        self.one_click = bool(secret and address)
        self._secret = (lambda: secret) if self.one_click else (lambda: None)
        self.redirect = address.rstrip("/") + "/signin/callback" if self.one_click else ""
        self.lock, self.pending, self.signed = threading.Lock(), {}, {}
        # Sign-ins kept beyond this run (stay.Stay), or None: then nothing of a sign-in outlives it.
        self.staying, self.waking = staying, {}          # waking: {a session's hash: whose turn it is to bring it back, and when that last failed}
        self.usual = None            # (how many seconds the last session made here was to last, whether its token can be renewed): what a newcomer may expect
        self.up_front()

    # MADE UP FRONT, STILL, on the fixed list: each project's Room as the server starts, and each person's floor for
    # every project as their floors are made. Both are made through the one maker of their kind (the Room's
    # `OnDemand`, `Floors.maker`), which would make each of them when it is first wanted all the same: these two
    # walks only make them sooner, as this server always did, because tests of this version still look at rooms
    # and floors as made up front (tests/test_on_lambda.py and test_readings_forward.py move each Room's clock
    # before anybody has wanted it; test_several_projects.py lists a person's floors as soon as they are made).
    # Taken away, nothing a person sees changes (tests/test_lazy_floors.py measures it). Each is A WALK, and a
    # listed floor makes nothing up front: each of its Rooms and floors is made when first wanted.
    def up_front(self, mine=None):
        if listed(self):                                 # a listed floor makes nothing up front: there is nothing to walk, and
            return mine                                  # each Room and floor is made when first wanted, by the same makers
        if mine is None:
            if isinstance(self.rooms, OnDemand):
                for name in every_one(self.serving):     # A WALK: each project's Room made as the server starts
                    self.rooms.get(name)
            return None
        for name in every_one(self.serving):             # A WALK: each of a person's floors made as their floors are
            mine._floor(name)
        return mine

    def floors_for(self, token: str, **more):
        """A signed-in person's Floors, empty, as this server makes them (`more`: what Floors is told besides; the
        maker is set by whoever calls). A listed floor's are told so, and handed the way to ask GitHub what the
        person can reach."""
        mine = Floors(token, serving=self.serving, listed=self.listed, **more)
        mine.reaching = self.reaching
        mine.listing_reach = self.listing                # (for the repositories listing alone)
        mine.roles = self.roles
        mine.ai_keys = self.ai_keys
        return mine

    def entry_for(self, name: str) -> dict:
        """What a person's floor for a project is told of the project's record (Projects' `entry_of`): on a listed
        floor, the way to read it afresh; on the fixed list, nothing (it is made exactly as it always was)."""
        return {"entry_of": lambda: self.serving.has(name)} if self.listed else {}

    @property
    def room(self):
        """THE FIRST PROJECT's Room (where there is one project, its only one), made when first asked for; None
        without a door, and None on a listed floor, which has no first project."""
        if listed(self):
            return None
        return self.rooms.get(self.project)

    def _sweep(self) -> None:
        now = self.clock()
        self.pending = {k: v for k, v in self.pending.items() if v["until"] > now}
        self.signed = {k: v for k, v in self.signed.items() if v["until"] > now}
        if self.staying is not None:                     # what is kept of a session ends when the session does
            self.staying.sweep()
            if self.waking:                              # and nobody's turn is held for a record that is gone
                self.waking = {name: mark for name, mark in self.waking.items() if self.staying.find(name) is not None}

    # A sign-in begun and not finished may be put out for a newcomer only once it is stale: SAFE_SECONDS old.
    def _stale(self) -> list:
        return [held for held, wait in self.pending.items() if self.clock() - wait["began"] >= SAFE_SECONDS]

    # A session whose token lapsed and was never renewed is one nobody has used since: it may give up its place
    # too, when every place is a signed-in person's. Somebody whose token is good is never put out.
    def _lapsed(self) -> list:
        return [sid for sid, held in self.signed.items() if held.get("token_until") is not None and self.clock() >= held["token_until"]]

    def _room_for_one(self, auto: bool = False) -> None:
        """Is there a place, or one that may be taken? Looked at before GitHub is asked for anything. `auto`: for a
        sign-in begun by itself, which takes a place only while fewer than AUTO_HOUSE are taken, and none from anybody."""
        with self.lock:
            self._sweep()
            if auto and len(self.pending) + len(self.signed) >= AUTO_HOUSE:
                raise signin.SignInError(AUTO_BUSY)
            if len(self.signed) >= MAX_SESSIONS and not self._lapsed():
                raise signin.SignInError("Too many people are signed in to this server at once. Try again later.")
            if len(self.pending) + len(self.signed) >= MAX_SESSIONS and not self._stale() and not self._lapsed():
                raise signin.SignInError("Too many people are signing in to this server at once. Try again in a couple of minutes.")

    def _take(self, held: str, wait: dict, auto: bool = False) -> None:
        """Take a place for a sign-in that has begun, or raise: the house is full. `auto`: a sign-in begun by
        itself, which never makes room by putting anybody out, and takes a place only below AUTO_HOUSE."""
        with self.lock:
            if auto:
                self._sweep()
                if len(self.pending) + len(self.signed) >= AUTO_HOUSE:
                    raise signin.SignInError(AUTO_BUSY)
                self.pending[held] = wait
                return
            # Full: the oldest stale sign-in is let go, and this one has its place. Whoever was part-way through it
            # is told it has lapsed, and begins again. Nobody signed in with a good token is ever put out, and
            # nobody in the first SAFE_SECONDS of signing in: if no place can be had (the house filled while GitHub
            # was asked), the newcomer is turned away.
            self._make_room()
            if len(self.signed) >= MAX_SESSIONS:
                raise signin.SignInError("Too many people are signed in to this server at once. Try again later.")
            if len(self.pending) + len(self.signed) >= MAX_SESSIONS:
                raise signin.SignInError("Too many people are signing in to this server at once. Try again in a couple of minutes.")
            self.pending[held] = wait

    def _make_room(self) -> bool:
        """(With the lock held.) When every place is taken, the oldest stale sign-in that was never finished gives
        up its place; failing that, a session nobody has used since its token lapsed does, and what was kept of
        it goes too. Is there a place now?"""
        while len(self.pending) + len(self.signed) >= MAX_SESSIONS and (old := self._stale()):
            del self.pending[min(old, key=lambda one: self.pending[one]["began"])]
        while len(self.pending) + len(self.signed) >= MAX_SESSIONS and (old := self._lapsed()):
            self._kept({**self.signed.pop(min(old, key=lambda one: self.signed[one]["token_until"])), "over": True})
        return len(self.pending) + len(self.signed) < MAX_SESSIONS

    def begin(self) -> tuple[str, dict]:
        """With a code: (a new session id, what the page shows: the code to type and where). Refused, with nothing
        asked of GitHub, on a server that signs people in with one click."""
        if self.one_click:
            raise signin.SignInError(NO_CODE)
        self._room_for_one()
        found = signin.begin(self.client_id, self.opener)
        sid = secrets.token_urlsafe(32)
        self._take(sid, {"device_code": found["device_code"], "interval": found["interval"], "asked": self.clock(), "began": self.clock(),
                         "until": self.clock() + found["expires_in"]})
        return sid, {k: found[k] for k in ("user_code", "verification_uri", "interval", "expires_in")}

    def start(self, auto: bool = False) -> tuple[str, str]:
        """With one click: (what the browser is given to hold, to tie it to this sign-in; where to send it on GitHub).
        The `state` GitHub will send back and the verifier of the puzzle (PKCE) stay here, for ATTEMPT_SECONDS.
        `auto`: begun by itself (AUTO_HOUSE); the attempt is otherwise the very same, and so is its way back."""
        if not self.one_click:
            raise signin.SignInError("This server signs people in with a code.")
        self._room_for_one(auto=auto)
        state, (verifier, puzzle), held = secrets.token_urlsafe(32), signin.challenge(), secrets.token_urlsafe(32)
        self._take(held, {"web": True, "state": state, "verifier": verifier, "began": self.clock(), "until": self.clock() + ATTEMPT_SECONDS}, auto=auto)
        return held, signin.authorize_url(self.client_id, self.redirect, state, puzzle)

    def _door(self, token: str) -> tuple[object, str]:
        """(the person's floors, why they do not come in: "" when they do, "not_allowed", "unchecked", or on a listed
        floor "not_yet")."""
        mine = self.make(token)
        if not self.let_in:
            return mine, ""
        try:
            if self.own_door and hasattr(mine, "door"):
                return mine, mine.door()                 # project by project (Floors)
            return mine, "" if self.standing(mine) in LET_IN[self.let_in] else "not_allowed"
        except Exception:  # noqa: BLE001  GitHub would not say: nobody comes in on a guess
            return mine, "unchecked"

    def _session(self, mine, pair: dict, web: bool) -> dict:
        """What is held for somebody signed in. In memory only (`_keep` is what keeps any of it beyond the run)."""
        now, lasts = self.clock(), pair.get("lasts")
        refresh = pair.get("refresh") if lasts else None      # a token that does not lapse needs none
        held = {"projects": mine, "web": web, "token": pair["token"], "refresh": refresh, "token_until": now + lasts if lasts else None, "began": now, "kept": None,
                "early": min(RENEW_BEFORE, lasts / 2) if lasts else 0, "renewing": threading.Lock(), "tried": None, "over": False,
                "until": now + (min(RENEWED_SECONDS, pair.get("refresh_lasts") or RENEWED_SECONDS) if refresh else min(SESSION_SECONDS, lasts or SESSION_SECONDS))}
        self.usual = (held["until"] - now, bool(refresh))
        if hasattr(mine, "renewer"):
            mine.renewer = lambda sent: self._renew(held, sent)
        if hasattr(mine, "unrenewed"):                   # the last try to renew could not be asked, and none has worked since
            mine.unrenewed = lambda: held["tried"] is not None and not held["over"]
        if hasattr(mine, "closer"):
            mine.closer = lambda: self._close(held)
        return held

    def _close(self, held: dict) -> None:
        """End a session from the inside: GitHub says no to this person on every project (Floors). Nothing of
        theirs is kept: the session, the token and the refresh token are let go, and no renewal is made after."""
        held["over"] = True
        with self.lock:
            self.signed = {sid: one for sid, one in self.signed.items() if one is not held}
        self._kept(held)                                 # and nothing of theirs stays kept beyond this run either
        held.update(token=None, refresh=None, token_until=None)
        if hasattr(held["projects"], "renew"):
            held["projects"].renew("")                   # the floors hold no token either

    def _renew(self, held: dict, sent: str | None = None) -> str | None:
        """The session's token, renewed first when it is time. `sent` is a token GitHub has just refused: renewed
        if it is still the one held, whatever the clock says. None when there is no good token to be had; when
        GitHub refused the renewal the session is over as well. One renewal at a time for a session: a refresh
        token works once, so whoever comes second waits and is given what the first one got."""
        with held["renewing"]:
            now = self.clock()
            if held["over"]:
                return None
            if sent is not None:
                if held["token"] != sent:
                    return held["token"]                 # renewed while this one waited
            elif held["token_until"] is None or now < held["token_until"] - held["early"]:
                return held["token"]
            if not held["refresh"]:                      # nothing to renew it with: it lasts as long as it lasts
                return held["token"] if sent is None and now < held["token_until"] else None
            if held["tried"] is not None and 0 <= now - held["tried"] < RENEW_AGAIN:
                return held["token"] if sent is None else None
            try:
                pair = signin.renew(self.client_id, held["refresh"], self._secret() if held["web"] else None, self.opener)
            except Exception:  # noqa: BLE001  GitHub could not be asked, which says nothing either way: the token held may still be good
                # Marked when the try ENDS. It may have hung for its whole timeout with others queued behind it:
                # marked from before the wait, each of them would find the mark already old and hang in turn.
                held["tried"] = self.clock()
                return None if held["over"] else held["token"] if sent is None else None
            if held["over"]:                             # signed out while GitHub was being asked (`_close`): nothing is kept
                return None
            if pair is None:                             # GitHub says no: the sign-in is over
                held["over"] = True
                with self.lock:
                    self.signed = {sid: one for sid, one in self.signed.items() if one is not held}
                self._kept(held)
                return None
            lasts = pair.get("lasts")
            held.update(token=pair["token"], refresh=pair.get("refresh") if lasts else None, token_until=now + lasts if lasts else None,
                        early=min(RENEW_BEFORE, lasts / 2) if lasts else 0, tried=None)
            self._kept(held)                             # the old refresh token is spent: the new one takes its place in what is kept, at once
            if hasattr(held["projects"], "renew"):
                held["projects"].renew(pair["token"])
            return pair["token"]

    def check(self, sid: str | None) -> str:
        """Has this session's person approved yet? "signed_in", "waiting", "refused" or "expired". GitHub is asked no
        more often than it said to be."""
        with self.lock:
            self._sweep()
            if sid in self.signed:
                return "signed_in"
            wait = self.pending.get(sid)
            if wait is None or wait.get("web"):          # (a one-click sign-in is not finished from here)
                return "expired"
            if wait.get("asking") or self.clock() - wait["asked"] < wait["interval"]:
                return "waiting"
            wait["asked"], wait["asking"] = self.clock(), True      # one asking of GitHub at a time for a session
        try:
            how, token, lasts, pair = signin.finish(self.client_id, wait["device_code"], self.opener)
            mine, verdict = None, ""
            if how == signin.OK and self.let_in:             # who they are is known: may they come in?
                with self.lock:
                    still = self.pending.get(sid) is wait
                if still:
                    mine, verdict = self._door(token)
        finally:
            wait["asking"] = False
        with self.lock:
            if self.pending.get(sid) is not wait:        # signed out, or begun afresh, while GitHub was being asked: the token is let go
                return "expired"
            if how == signin.OK:
                self.pending.pop(sid, None)
                if verdict:                              # the token goes with `mine`: nothing of theirs is kept
                    return verdict
                made = self.signed[sid] = self._session(mine if mine is not None else self.make(token), pair, web=False)
            elif how == signin.SLOW:
                wait["interval"] = min(60, wait["interval"] + 5)
            elif how in (signin.EXPIRED, signin.REFUSED):
                self.pending.pop(sid, None)
                return how
        if how == signin.OK:
            self._keep(sid, made)
            return "signed_in"
        return "waiting"

    def came_back(self, held: str | None, state, code, refused: bool = False) -> tuple[str, str | None, str | None]:
        """The browser has come back from GitHub. `held` is what this browser was given at the start, `state` and
        `code` are what GitHub sent back with it, `refused` says GitHub sent word of a refusal instead of a code.

        (how it went, the new session's id when signed in, the person's GitHub name when they are known and not
        let in). How it went: "" signed in; "expired" this browser began no sign-in that is still waiting (or it
        was used already: an attempt is good once, whatever comes of it); "mismatch" the state is not this
        sign-in's (nothing is asked of GitHub, and the attempt is not spent by it until WRONG_STATES such
        visits); "refused_there" GitHub said the person did not approve; "refused" GitHub would not swap the
        code; "unreachable" GitHub could not be asked; "not_allowed", "unchecked" and "not_yet" as the door says."""
        with self.lock:
            self._sweep()
            wait = self.pending.get(held) if isinstance(held, str) else None
            if wait is None or not wait.get("web") or wait.get("used"):
                return "expired", None, None
            # The attempt is spent only by a visit that carries its own state: that is what GitHub sends back, and
            # no other website can know it. A visit without it (any site can send a browser here, and the browser
            # brings the attempt's cookie along) is refused and the attempt stays good for the real way back. The
            # state is 43 random characters, compared in constant time, and after WRONG_STATES wrong ones the
            # attempt is spent anyway: nothing is to be had by guessing.
            if not isinstance(state, str) or not hmac.compare_digest(state.encode("utf-8", "replace"), wait["state"].encode()):
                wait["wrong"] = wait.get("wrong", 0) + 1
                if wait["wrong"] >= WRONG_STATES:
                    del self.pending[held]
                return "mismatch", None, None
            wait["used"] = True                          # once only, whatever comes of it. It keeps its place until this is done.
        how, mine, pair, name = "refused", None, None, None
        try:
            if refused:
                how = "refused_there"
            elif isinstance(code, str) and signin.CODE.fullmatch(code):
                pair = signin.exchange(self.client_id, self._secret(), code, self.redirect, wait["verifier"], self.opener)
                if pair is not None:
                    mine, how = self._door(pair["token"])
                    if how == "not_allowed" and hasattr(mine, "login"):
                        name = (mine.login() or {}).get("login")
        except Exception:  # noqa: BLE001  whatever went wrong, nobody is signed in, and nothing of it is repeated
            how, mine = "unreachable", None
        with self.lock:
            still = self.pending.get(held) is wait       # (it may have lost its place while GitHub was being asked)
            if still:
                del self.pending[held]
            if how or not still:                         # the token goes with `mine`: nothing of theirs is kept
                return how or "expired", None, name if still else None
            sid = secrets.token_urlsafe(32)              # a new name for the session: never the one the attempt went by
            made = self.signed[sid] = self._session(mine, pair, web=True)
        self._keep(sid, made)
        return "", sid, None

    # Sign-ins kept beyond this run (stay.py). Everything below does nothing on a server that was not told to keep
    # them. None of it may fail a request: whatever goes wrong, the person is at worst asked to sign in again.

    def _keep(self, sid: str, held: dict) -> None:
        """A session has just been made: its refresh token is kept, locked, so that a restart does not end it.
        The token itself is not kept, and a session whose token does not lapse (it has no refresh token) is not
        kept at all."""
        if self.staying is None or not held.get("refresh"):
            return
        try:
            who = (held["projects"].login() or {}).get("login") if hasattr(held["projects"], "login") else None
        except Exception:  # noqa: BLE001  not knowing their name stops nothing: it is kept without
            who = None
        try:
            with held["renewing"]:                       # not across a renewal: the refresh token kept is the newest
                with self.lock:
                    if self.signed.get(sid) is held and not held["over"] and held.get("refresh"):      # (not signed out again meanwhile)
                        held["kept"] = stay.name_of(sid)
                        self.staying.put(held["kept"], who, "click" if held["web"] else "code", held["began"], held["until"], held["refresh"], new=True)
        except Exception:  # noqa: BLE001
            pass

    def _kept(self, held: dict) -> None:
        """A session's refresh token has changed, or the session is over: what is kept of it follows. The new
        token only ever takes the place of a record that is still there, so a renewal that was under way when
        somebody signed out brings nothing back."""
        if self.staying is None or not held.get("kept"):
            return
        try:
            if held["over"] or not held.get("refresh"):
                self.staying.drop(held["kept"])
            else:
                self.staying.put(held["kept"], None, "click" if held["web"] else "code", held["began"], held["until"], held["refresh"], new=False)
        except Exception:  # noqa: BLE001
            pass

    def _wake(self, sid) -> dict | None:
        """A cookie this run does not know, on a server that keeps sign-ins: the session it names, brought back,
        or None. A cookie that matches nothing kept costs a hash and a look, and nothing is asked of anybody.

        One at a time for a session: two requests that arrive together make one unlocking and one renewal, and
        the second is given what the first one got. Different people do not wait for each other."""
        if self.staying is None or not isinstance(sid, str) or not 16 <= len(sid) <= 256:
            return None
        name = stay.name_of(sid)
        if self.staying.find(name) is None:
            return None
        with self.lock:
            mark = self.waking.setdefault(name, {"lock": threading.Lock(), "tried": None, "out": False})
        with mark["lock"]:
            try:
                held = self._woken(sid, name, mark)
            except Exception:  # noqa: BLE001  whatever went wrong, nobody comes in by it
                held = None
        with self.lock:
            if self.waking.get(name) is mark and (held is not None or self.staying.find(name) is None):
                del self.waking[name]
        return held

    def _woken(self, sid: str, name: str, mark: dict) -> dict | None:
        with self.lock:
            if sid in self.signed:
                return self.signed[sid]                  # brought back while this request waited its turn
            if not self._make_room():
                return None                              # every place is somebody's: not now. The record stays
        kept, now = self.staying.find(name), self.clock()
        if kept is None or mark["out"]:
            return None
        if mark["tried"] is not None and 0 <= now - mark["tried"] < RENEW_AGAIN:
            return None                                  # KMS or GitHub could not be asked a moment ago: not asked again at once
        web = kept["how"] == "click"
        if web != self.one_click:                        # this server signs people in the other way now: they sign in again, that way
            self.staying.drop(name)
            return None
        try:
            refresh = self.staying.open(name)            # unlocked by KMS, for this server and this session and no other
        except stay.Gone:
            return None
        except Exception:  # noqa: BLE001  KMS could not be asked, which says nothing either way
            mark["tried"] = self.clock()
            return None
        try:
            pair = signin.renew(self.client_id, refresh, self._secret() if web else None, self.opener)
        except Exception:  # noqa: BLE001  GitHub could not be asked. (If it did renew and its answer was lost, the token kept is spent: the next try is refused, and they sign in again.)
            mark["tried"] = self.clock()
            return None
        if pair is None:                                 # GitHub says no: the sign-in is over
            self.staying.drop(name)
            return None
        # GitHub has spent the old refresh token. The new one takes its place in what is kept before anything else
        # is done; if this run dies before it is written, the next finds the spent one, GitHub refuses it, and
        # the person signs in again. A record dropped while GitHub was asked (signed out) is not brought back.
        fresh = pair.get("refresh") if pair.get("lasts") else None
        if not (self.staying.put(name, None, kept["how"], kept["began"], kept["until"], fresh, new=False) if fresh else self.staying.find(name)):
            return None
        # The door, exactly as at sign-in: nothing is shown on the strength of what was kept.
        mine, verdict = self._door(pair["token"])
        if verdict == "not_allowed":
            self.staying.drop(name)
            return None
        if verdict:                                      # GitHub would not say: nobody comes in on a guess. Tried again shortly
            mark["tried"] = self.clock()
            return None
        if kept["login"] and hasattr(mine, "login"):     # the name kept is not what lets anybody in; but a token that is somebody else's lets nobody in
            who = (mine.login() or {}).get("login")
            if isinstance(who, str) and who.lower() != kept["login"].lower():
                self.staying.drop(name)
                return None
        held = self._session(mine, pair, web)
        # It began when it began, and ends when it was always going to: a restart never makes a sign-in longer.
        held.update(began=kept["began"], until=min(held["until"], kept["until"]), kept=name if fresh else None)
        with self.lock:
            if mark["out"] or self.staying.find(name) is None or not self._make_room():
                return None
            self.signed[sid] = held
        if not fresh:                                    # GitHub's tokens for this app no longer lapse: there is no refresh token to keep
            self.staying.drop(name)
        return held

    def projects_for(self, sid: str | None):
        with self.lock:
            self._sweep()
            held = self.signed.get(sid)
        if self.staying is not None:
            self.staying.nudge()                         # what could not be kept a while ago is tried again
            if held is None:
                held = self._wake(sid)
        if held is None:
            return None
        if held.get("token_until") is not None and self._renew(held) is None:
            return None                                  # the token lapsed and could not be renewed: signed out
        return held["projects"]

    def lasting(self, sid: str | None = None) -> tuple[int, bool]:
        """What the page may truthfully tell somebody about a sign-in here: (how many seconds one lasts at most,
        whether a restart of this server leaves it signed in). For the session `sid` names; for anybody else, as
        the last session made here was (GitHub decides whether an app's tokens can be renewed, and it is known
        only once somebody has signed in: until then, the week a renewable sign-in lasts). A sign-in outlives a
        restart only when the server keeps sign-ins AND its token can be renewed: it is the refresh token that is
        kept. Nothing secret is in either."""
        with self.lock:
            held = self.signed.get(sid) if isinstance(sid, str) else None
            seconds, renewed = (held["until"] - held["began"], bool(held.get("refresh"))) if held is not None else self.usual or (RENEWED_SECONDS, True)
        return max(1, int(seconds)), bool(renewed and self.staying is not None)

    def left(self, sid: str | None) -> int | None:
        """How many whole seconds this session has before it must end, rounded down; None when nobody is signed in
        by it. It only looks: nothing is renewed, brought back or asked of anybody. A hosted server gives the
        session's cookie this lifetime, so the browser lets go of it when the server would."""
        with self.lock:
            held = self.signed.get(sid) if isinstance(sid, str) else None
            left = int(held["until"] - self.clock()) if held is not None else 0
        return left if left > 0 else None

    def gone(self, sid) -> bool:
        """Is there certainly no session by this name, here or kept? False when it cannot be told (what is kept
        could not be looked at), and for no name at all. Only looks: nothing is brought back or asked of GitHub."""
        if not isinstance(sid, str):
            return False
        with self.lock:
            self._sweep()
            if sid in self.signed or sid in self.pending:
                return False
        if self.staying is None:
            return True
        try:
            return self.staying.find(stay.name_of(sid)) is None
        except Exception:  # noqa: BLE001
            return False

    def out(self, sid: str | None) -> None:
        with self.lock:
            self.pending.pop(sid, None)
            self.signed.pop(sid, None)
            if self.staying is not None and isinstance(sid, str):
                mark = self.waking.pop(stay.name_of(sid), None)
                if mark is not None:
                    mark["out"] = True                   # being brought back at this moment: it is not
        if self.staying is not None and isinstance(sid, str):
            try:
                self.staying.drop(stay.name_of(sid))     # signed out is signed out after a restart too, whether or not this run had seen the cookie
            except Exception:  # noqa: BLE001
                pass

    def drop(self, held: str | None) -> None:
        """Let go of a one-click sign-in that was begun and not finished. It never signs anybody out."""
        with self.lock:
            if isinstance(held, str) and (self.pending.get(held) or {}).get("web"):
                del self.pending[held]


# The few small pages of the one-click sign-in. They are this server's own words from top to bottom: nothing the
# browser sent is ever put into one. The one thing that is not this server's own (a GitHub name) is escaped.
# The sign-in's small pages: their style is a file of this server's (SAID_CSS), and so is the one script that sends
# the browser on (SAID_JS, which reads where to from the page itself: `data-go`, always this server's own path).
SAID_CSS = """  :root { --floor: #efece3; --card: #fffdf8; --ink: #23211d; --soft: #6a655a; --rule: #d6d0c0; --accent: #1f4e79; color-scheme: light; }
  @media (prefers-color-scheme: dark) { :root { --floor: #17181c; --card: #1f2127; --ink: #ecebe6; --soft: #a19f97; --rule: #353842; --accent: #8fbce6; color-scheme: dark; } }
  body { margin: 0; background: var(--floor); color: var(--ink); font: 15px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
  main { max-width: 560px; margin: 64px auto; padding: 24px 28px; background: var(--card); border: 1px solid var(--rule); border-radius: 12px; }
  h1 { font-size: 19px; margin: 0 0 10px; } p { margin: 0 0 12px; } a { color: var(--accent); }
  a.go { display: inline-block; margin-right: 14px; padding: 8px 16px; border: 1px solid var(--rule); border-radius: 6px; color: var(--ink); text-decoration: none; }
  a.go:hover { border-color: var(--soft); }
"""
SAID_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">{go}
<title>{title}</title>
<link rel="stylesheet" href="{css}"></head>
<body><main{data}><h1>{title}</h1>
{words}
<p>{ways}</p>
</main>{script}</body></html>
"""
AGAIN = (("/signin/start", "Try again"), ("/", "Back to the factory"))
NO_CODE = "This server signs people in with one click, not with a code. Use the \"Sign in with GitHub\" button on its page."
SIGN_IN_SAID = {
    "expired": (400, "That sign-in cannot be finished", ["This browser did not begin it, or it was used already, or it took longer than ten minutes.", "Nothing was signed in."]),
    "mismatch": (400, "That sign-in cannot be finished", ["What came back from GitHub does not match the sign-in this browser began.", "Nothing was signed in."]),
    "refused_there": (403, "GitHub did not sign you in", ["The sign-in was cancelled or refused on GitHub.", "Nothing was signed in."]),
    "refused": (403, "GitHub would not finish the sign-in", ["Its code was used already or had run out.", "Nothing was signed in."]),
    "unreachable": (503, "GitHub could not be asked", ["GitHub could not be reached to finish the sign-in, or its answer could not be read.", "Nothing was signed in. Try again in a moment."]),
    "unchecked": (503, "GitHub would not say", ["GitHub would not say whether this factory is open to you, so nothing was signed in.", "Try again in a minute."]),
    "not_yet": (403, "This factory is not open to you yet", [NOT_YET]),      # (a listed floor alone: Floors._door_listed)
}


# The same visit back from GitHub, when it was to connect an agent (agents.back). Nobody is signed in or out by it.
AGENT_SAID = {
    "": (200, "Done on GitHub", ["Going back to your factory…"]),
    "expired": (400, "No agent was connected", ["It was used already, or took longer than ten minutes. Begin again."]),
    "mismatch": (400, "No agent was connected", ["What came back from GitHub does not match what this browser began."]),
    "refused_there": (403, "No agent was connected", ["It was cancelled on GitHub."]),
    "refused": (403, "No agent was connected", ["GitHub would not finish it. Begin again."]),
    "somebody_else": (403, "No agent was connected", ["github.com is signed in as somebody else. Switch account there, then begin again."]),
    "unreachable": (503, "No agent was connected", ["GitHub could not be asked. Try again in a moment."]),
}


# THE PROJECT ASKED FOR, on a floor that signs people in by itself. A link to one floor (`/#OWNER/REPO`) that begins
# a sign-in by itself carries its fragment through the redirects (a browser keeps it when a redirect's Location has
# none), to the page GitHub sends the browser back to, when GitHub sends it back at once; that page then goes to
# "/", which has none. So the page that says "Signed in" keeps the name, if it is a project's name by the very rule
# the floor's page has (its FLOOR, and PROJECT here: tests/test_sign_in_auto.py keeps the three in step), where the
# floor's page keeps the floor last chosen in this browser (`factory.floor`). The floor's page then opens it as it
# opens the one remembered, only if it is open to the person. It is the browser's alone: nothing from the address
# reaches the server, and where the browser goes next is "/", whatever it held.
KEEP_FLOOR = ('try { var asked = decodeURIComponent(location.hash.slice(1)); '
              'if (/^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}\\/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}$/.test(asked)) localStorage.setItem("factory.floor", asked); } '
              'catch (e) { /* kept or not, the floor opens */ } ')


# The script of the pages that send the browser on: where to is the page's own `data-go`, which the server wrote,
# and only ever one of its own paths; `data-keep` asks it first to keep the project the address names (KEEP_FLOOR).
SAID_JS = ('(function () { var m = document.querySelector("main"), go = m && m.getAttribute("data-go"); '
           'if (!go || go.charAt(0) !== "/" || go.charAt(1) === "/" || go.indexOf("\\\\") !== -1) return; '
           'if (m.getAttribute("data-keep") === "1") { ' + KEEP_FLOOR + '} '
           'location.replace(go); })();\n')
SAID_FILES = {f"/page/said-{hashlib.sha256(body.encode()).hexdigest()[:16]}.{kind}": (body.encode(), KINDS[kind]) for body, kind in ((SAID_CSS, "css"), (SAID_JS, "js"))}
SAID_CSS_AT, SAID_JS_AT = (next(name for name in SAID_FILES if name.endswith(end)) for end in (".css", ".js"))


def said_page(title: str, words: list[str], ways=AGAIN, go: str = "", keep_floor: bool = False) -> bytes:
    """One of the sign-in's small pages: what happened, in words, and where to go next. `go` sends the browser on
    by itself (to this server's own page, never anywhere a request named), by its refresh and by SAID_JS.
    `keep_floor`: first keep the project the address's fragment names, in this browser only (KEEP_FLOOR)."""
    text = lambda t: html.escape(str(t), quote=True)      # noqa: E731
    return SAID_PAGE.format(title=text(title), words="\n".join(f"<p>{text(w)}</p>" for w in words), css=SAID_CSS_AT,
                            ways=" ".join(f'<a class="go" href="{text(to)}">{text(label)}</a>' for to, label in ways),
                            go=f'\n<meta http-equiv="refresh" content="0;url={text(go)}">' if go else "",
                            data=f' data-go="{text(go)}"' + (' data-keep="1"' if keep_floor else "") if go else "",
                            script=f'<script src="{SAID_JS_AT}"></script>' if go else "").encode("utf-8")


def by_hand(report: dict) -> set:
    """The open changes a person put in the bin: they wait for nobody's review or merge, whatever their standing."""
    return {i.get("number") for i in ((report.get("hoppers") or {}).get("bin") or {}).get("items") or [] if i.get("change") and i.get("kind") == "by_hand"}


# ALL PROJECTS (v0.140.0): beside each project in a person's own listing, what its newest reading this server already
# holds says is waiting, with no question to GitHub. Only the listing's own projects get one: what GitHub lets this
# person in to now, or the projects of a floor run for its owner. A project nobody has read yet has none.
def summary_of(report: dict | None) -> dict | None:
    """What one reading says is waiting: changes that passed review and wait to be merged, changes needing a person's
    review, releases held for a person, changes the builder is building, and when anything last happened."""
    if not isinstance(report, dict):
        return None
    opened = [c for c in report.get("open") or [] if isinstance(c, dict) and c.get("number") not in by_hand(report)]
    ready = sum(1 for c in opened if c.get("stands") == "ready" and not c.get("draft") and not c.get("clashes") and c.get("merges_by_itself") is not True
                and c.get("tests") != "failed")
    person = sum(1 for c in opened if c.get("stands") == "person" and not c.get("draft"))
    held = sum(1 for line in report.get("lines") or [] if isinstance(line, dict) and (line.get("now") or {}).get("what") == "held")
    building = sum(1 for c in opened if c.get("item") and c.get("stands") not in ("ready", "person"))
    times = [str(c.get("last") or "") for c in opened] + [str(c.get("ended") or "") for c in report.get("accepted") or [] if isinstance(c, dict)]
    return {"as_of": report.get("as_of"), "merge": ready, "review": person, "held": held, "building": building, "last": max([x for x in times if x] or [None], key=lambda x: x or "")}


def kept_reading(floor) -> dict | None:
    """The newest reading a project's floor holds already, without asking anything: its own, or its room's."""
    if floor is None:
        return None
    for key, held in list(getattr(floor, "kept", {}).items()):
        if key[1] == "report" and isinstance(held, tuple) and len(held) == 2:
            return held[1]
    room = getattr(floor, "room", None)
    return room.newest[1] if room is not None and room.newest else None


def with_summaries(projects, listed: dict) -> dict:
    """The listing, each project in it that there is a reading of with `summary` (summary_of it). GitHub is asked nothing for it."""
    items = [item for item in listed.get("projects") or [] if isinstance(item, dict) and isinstance(item.get("id"), str)]

    def summary(item):
        name = item["id"]
        if isinstance(projects, Floors):
            floor = projects.floors.get(name)
            report = kept_reading(floor) if getattr(floor, "room", None) is None else floor.last_reading(name)
        else:
            held = getattr(projects, "kept", {}).get((name, "report"))
            report = held[1] if isinstance(held, tuple) and len(held) == 2 else None
        return summary_of(report)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:      # (side by side: on a hosted floor each may be a read of the store)
        said_of = list(pool.map(summary, items))
    for item, said in zip(items, said_of):
        if said is not None:
            item["summary"] = said                   # (none held: the listing is exactly as it was)
    return listed


def handler(projects: Projects | None, page: bytes, signins: SignIns | None = None, site: Site | None = None, callers: Callers | None = None, proxied: bool = True,
            guide: str = SETUP_GUIDE, not_served: str = "", auto: bool = False, auto_callers=None, door=None, offers: dict | None = None):
    """The request handler. `proxied`: there may be a proxy of ours in front, whose X-Forwarded-For says who is
    calling when the connection comes from where such a proxy is (`caller`). False where whoever hands the request
    over states the caller's address itself (AWS Lambda, on_lambda.py): then no header is ever believed about it.
    `guide`: the setup guide the page points to for a project that is not set up yet (`setup_guide`).
    `not_served`: on a listed floor, where to read how to have a project served there (`not_served_link`), or "".
    `auto`: sign people in by itself (`--sign-in-auto on`), only on a hosted floor that signs people in with one
    click; `auto_callers`, how often each caller may have that done (AUTO_MOST; shared.Callers where copies share a store).
    `offers`: what the repositories listing is sent with (`answer`), from FACTORY_APP_SLUG and FACTORY_ACCOUNT."""
    site = site or Site()
    page, page_files = as_files(page)                    # its scripts and styles as files of their own: STRICT_POLICY
    page_files = {**page_files, **SAID_FILES}
    callers = callers or (Callers() if site.hosted else None)
    one_click = bool(signins is not None and signins.one_click and site.hosted)
    if auto and not one_click:
        raise ValueError("A floor signs people in by itself only when it is hosted and signs people in with one click.")
    auto_on = bool(auto)
    auto_callers = auto_callers or (Callers(most=AUTO_MOST) if auto_on else None)
    auto_cookie = "__Host-" + AUTO_COOKIE
    # A listed floor says so in /me, with the link it was given, so that the page uses its own words for somebody
    # none of whose projects is served here. Nothing is added on the fixed list.
    by_records = {"listed": True, **({"not_served_link": not_served} if not_served else {})} if signins is not None and listed(signins) else {}
    if getattr(signins, "roles", None) is not None:      # the page asks for a person's role only where the server says it has them
        by_records["roles"] = True
    # Does a restart leave people signed in? Said in /me, and nowhere else. (`shared`: sessions are in a store all copies share: shared.py.)
    kept_in = bool(signins is not None and (getattr(signins, "staying", None) is not None or getattr(signins, "shared", False)))
    attempt_cookie = "__Host-" + ATTEMPT_COOKIE
    # A person's own agents, let in to look (agents.py): None on every floor but one started with `--agents on`, and then
    # nothing below that asks for them does anything.
    agents = getattr(signins, "agents", None) if one_click else None
    if agents is not None:
        by_records["agents"] = True

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version, sys_version = "factory", ""      # it does not say what it is built with
        timeout = 30 if site.hosted else None            # a hosted server does not wait for ever on a caller who says nothing

        def _caller(self) -> str:
            """Who this request is counted as coming from (`caller`)."""
            return caller(self.headers.get("X-Forwarded-For") if proxied else None, self.client_address[0])

        def _held(self, name: str) -> str | None:
            """The value of the one cookie of this name the request sent, read strictly (`cookies_sent`), or None."""
            return cookies_sent(self.headers.get_all("Cookie")).get(name)

        def _sid(self) -> str | None:
            return self._held(site.cookie)

        def _mine(self) -> Projects | None:
            """Whose `Projects` this request is answered from: the server's own, or the signed-in person's."""
            return projects if signins is None else signins.projects_for(self._sid())

        def _lasting(self, sid) -> dict:
            """For /me on a hosted server, where the cookie outlives the browser being closed: how long a sign-in
            lasts at most, and whether an update of the server leaves it signed in. The page says both in words."""
            if not site.hosted:
                return {}
            seconds, survives = signins.lasting(sid)
            return {"sign_in_lasts": seconds, "sign_in_survives_restart": survives}

        def _json(self, code: int, body: dict, cookie: str | None = None, lasts: int | None = None, more: tuple = ()) -> None:
            self._cookie, self._lasts = cookie, lasts
            self._send(code, "application/json; charset=utf-8", json.dumps(body).encode(), more)

        def _send(self, code: int, kind: str, body: bytes, more: tuple = (), cache: str = "no-store") -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            if getattr(self, "_cookie", None) is not None:      # a session's name: not for the page's script, and only for this site
                # Hosted, a signed-in session's cookie lasts as long as the session has left and no longer (`lasts`,
                # from SignIns.left): closing the browser does not sign anybody out, and the browser lets go of the
                # cookie when the server would. It is given once, when the session is made. Nothing gives it again
                # later (not a renewal, not a restart), so nothing can make it last longer.
                lasts = getattr(self, "_lasts", None)
                self.send_header("Set-Cookie", f"{site.cookie}={self._cookie}; Path=/; HttpOnly; SameSite=Strict" + ("; Secure" if site.hosted else "")
                                 + (f"; Max-Age={int(lasts)}" if self._cookie and site.hosted and lasts and lasts > 0 else "" if self._cookie else "; Max-Age=0"))
                self._cookie = self._lasts = None
            for name, value in more:
                self.send_header(name, value)
            if site.hosted:                              # this address is only ever https
                self.send_header("Strict-Transport-Security", "max-age=31536000")
            # Every page runs only this server's own script files and uses only its own style files, and fetches only from it.
            self.send_header("Content-Security-Policy", STRICT_POLICY)
            self.end_headers()
            self.wfile.write(body)

        def _attempt(self, held: str = "") -> tuple[str, str]:
            """The cookie that ties this browser to a one-click sign-in it began, or (with nothing to hold) takes it
            away. `SameSite=Lax`, unlike the session's: the way back from GitHub is a visit that github.com began,
            and a `Strict` cookie is not sent on one. It opens nothing: it only names an attempt, for ten minutes."""
            return "Set-Cookie", f"{attempt_cookie}={held}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age={ATTEMPT_SECONDS if held else 0}"

        def _said(self, code: int, title: str, words: list[str], ways=AGAIN, go: str = "", cookie: str | None = None, more: tuple = (), lasts: int | None = None) -> None:
            self._cookie, self._lasts = cookie, lasts
            # (No address is passed on from these pages: the one GitHub sent the browser back to carries its code.)
            self._send(code, "text/html; charset=utf-8", said_page(title, words, ways, go, keep_floor=auto_on and bool(go)), (("Referrer-Policy", "no-referrer"), *more))

        # SIGNING IN BY ITSELF (`auto_on`). One cookie says whether this browser may be taken to GitHub by itself
        # now, `__Host-factory_auto`, holding one fixed word: "try" for the one step from the page's address to
        # /signin/auto; "rest" once a sign-in was begun that way, or one came back refused or failed, or could not
        # be begun (AUTO_REST); "in" while signed in (as long as the session has left: a visit from another website
        # brings no SameSite=Strict session cookie, and this one, Lax, says not to begin another); "out" after
        # signing out (AUTO_OUT). Whatever it holds, a page visit that brings it is shown the page.

        def _mark(self, word: str, seconds) -> tuple[str, str]:
            return "Set-Cookie", f"{auto_cookie}={word}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age={max(0, int(seconds))}"

        def _rest(self) -> tuple:
            """What a refusal or a failure of a one-click sign-in adds, on a floor that signs people in by itself."""
            return (self._mark("rest", AUTO_REST),) if auto_on else ()

        def _a_visit(self) -> bool:
            """Is this a person's own visit to a page: a top-level navigation (Sec-Fetch-Dest: document and
            Sec-Fetch-Mode: navigate, each sent once), not one a browser makes ahead of time (NOT_A_VISIT)? A
            browser that sends no Sec-Fetch headers, a frame and a script's fetch are not."""
            once = lambda name, word: [v.strip().lower() for v in self.headers.get_all(name) or []] == [word]      # noqa: E731
            return once("Sec-Fetch-Dest", "document") and once("Sec-Fetch-Mode", "navigate") and not any(self.headers.get(name) is not None for name in NOT_A_VISIT)

        def _ended(self) -> tuple:
            """A sign-in this browser held has ended (its session is certainly gone, or this request ended it), on a
            floor that signs people in by itself: "in" becomes "rest". Not cleared: a sign-in that ends as soon as
            it is made would otherwise be begun again at the next visit, and again. So the floor begins one by itself
            again only after AUTO_REST, and until then shows the button. Any other word is left as it is."""
            return (self._mark("rest", AUTO_REST),) if auto_on and self._held(auto_cookie) in (None, "in") else ()

        def _carries(self, *names) -> bool:
            """Does the request carry any of these cookies? Read as every cookie is (`cookies_sent`)."""
            sent = cookies_sent(self.headers.get_all("Cookie"))
            return any(name in sent for name in names)

        def _by_itself(self) -> None:
            """/signin/auto: the one step after the page's address gave this browser "try". It begins the one-click
            sign-in exactly as /signin/start does, except that it signs nobody out, lets go of no attempt, and does
            nothing at all for a browser that holds a session or an attempt. Every other ending is the floor's page,
            as anybody is given it; a browser that brought "try" is given "rest" with it, so its next visit is too."""
            if self._held(auto_cookie) != "try":         # not the floor's own step, or a browser that keeps no cookies: the page, and nothing written
                return self._send(200, "text/html; charset=utf-8", page)
            rest = self._rest()
            if not self._a_visit() or self._carries(site.cookie, attempt_cookie):
                return self._send(200, "text/html; charset=utf-8", page, rest)
            # Its own allowance first, so that a sign-in it may not begin costs the caller nothing of theirs; then
            # the caller's allowance for every sign-in begun, which it counts within.
            if not auto_callers.allow(self._caller()) or (callers is not None and not callers.allow(self._caller())):
                return self._send(200, "text/html; charset=utf-8", page, rest)
            try:
                held, there = signins.start(auto=True)
            except signin.SignInError:                   # busy, or the house is full: the page, with its button
                return self._send(200, "text/html; charset=utf-8", page, rest)
            return self._send(302, "text/plain; charset=utf-8", b"", (("Location", there), ("Referrer-Policy", "no-referrer"), self._attempt(held), *rest))

        def _one_click(self, where: str, query: str) -> None:
            """The one-click sign-in's two visits: off to GitHub (`/signin/start`) and back (`/signin/callback`).
            Nothing from the address asked for is ever shown, or used to say where the browser goes next."""
            if where == "/signin/start":
                # Begun from this server's own page, or typed in: not by a page on another website.
                if (self.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site":
                    return self._said(403, "Begin from the factory's own page", ["A sign-in is begun from this factory's own page, not from another website."], (("/", "Go to the factory"),))
                if callers is not None and not callers.allow(self._caller()):
                    return self._said(429, "Too many sign-ins", ["Too many sign-ins were begun from where you are.", "Try again in ten minutes."], (("/", "Back to the factory"),), more=self._rest())
                was = self._sid()
                signins.out(was)                             # whoever was signed in from this browser is not any more,
                signins.drop(self._held(attempt_cookie))     # and a sign-in it began and left gives way to this one
                try:
                    held, there = signins.start()
                except signin.SignInError as e:              # the house is full: its own words, which are safe to show
                    return self._said(503, "Nobody can be signed in just now", [str(e)], (("/", "Back to the factory"),), cookie="" if was else None, more=(self._attempt(), *self._rest()))
                self._cookie = "" if was else None
                return self._send(302, "text/plain; charset=utf-8", b"", (("Location", there), ("Referrer-Policy", "no-referrer"), self._attempt(held)))
            if where == "/signin/agent":
                # The one trip that shows it is the person who connects an agent. Pressed for on this server's own page
                # a moment ago (agents.py), or nothing happens: the page is shown.
                going = None if (self.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site" else agents.go(self._sid())
                more = (("Location", going[1]), self._attempt(going[0])) if going else (("Location", "/"),)
                return self._send(302, "text/plain; charset=utf-8", b"", (("Referrer-Policy", "no-referrer"), *more))
            try:
                sent = urllib.parse.parse_qs(query, keep_blank_values=True, max_num_fields=12)
            except ValueError:
                sent = {}
            one = lambda name: sent[name][0] if len(sent.get(name) or []) == 1 else None      # noqa: E731
            held = self._held(attempt_cookie)
            if agents is not None and (held or "").startswith("a."):      # (a sign-in's own never has a dot in it: agents.ATTEMPT)
                how = agents.back(held, one("state"), one("code"), "error" in sent)
                code, title, words = AGENT_SAID.get(how, AGENT_SAID["expired"])
                return self._said(code, title, words, (("/", "Back to the factory"),), go="" if how else "/#/agents", more=() if how == "mismatch" else (self._attempt(),))
            how, sid, name = signins.came_back(self._held(attempt_cookie), one("state"), one("code"), refused="error" in sent)
            # The attempt is over, however it went: except when the visit did not carry the attempt's own state.
            # Then it may not be GitHub's way back at all, and the browser keeps what ties it to its attempt.
            gone = () if how == "mismatch" else (self._attempt(),)
            if not how:
                # Signed in. The session's cookie is `SameSite=Strict`, and this visit was begun by github.com, so
                # the browser is not simply sent on: it is shown this page, which goes to the floor itself. That
                # next visit is one this server's own page began. (On a floor that signs people in by itself, the
                # browser is told "in" for as long as the session has left.)
                left = signins.left(sid)
                return self._said(200, "Signed in", ["Opening the factory floor…"], (("/", "Open the factory floor"),), go="/", cookie=sid,
                                  more=gone + ((self._mark("in", left),) if auto_on and left else ()), lasts=left)
            gone += self._rest()
            paused = [AUTO_SAID] if auto_on else []
            if how == "not_allowed" and listed(signins):
                # A listed floor: GitHub knows them, and none of the projects they can reach is served here (or GitHub
                # lets them in to none of those that are). Its words never say GitHub refused them: it may not have.
                return self._said(403, "This factory is not open to you",
                                  [f"{'You are @' + name + ' on GitHub. ' if name else ''}{NOT_SERVED_HERE}",
                                   "Nothing was signed in. To switch account, do it on github.com first.", *paused],
                                  (((not_served, NOT_SERVED_LINK),) if not_served else ()) + AGAIN, more=gone)
            if how == "not_allowed":
                several = len(every_one(signins.serving)) > 1      # A WALK (how many): a listed floor says this another way, above
                return self._said(403, "This factory is not open to you",
                                  [f"{'You are @' + name + ' on GitHub. ' if name else ''}You need access to {'a project here' if several else 'this project'} on GitHub.",
                                   "Nothing was signed in. To switch account, do it on github.com first.", *paused], more=gone)
            code, title, words = SIGN_IN_SAID.get(how, SIGN_IN_SAID["expired"])
            return self._said(code, title, [*words, *paused], more=gone)

        def send_error(self, code, message=None, explain=None):
            """(v0.141.0) The language's own small error page (a method other than GET or POST, a request it could not
            read) is sent as every other answer is: with the strict policy, nosniff and no-store (`_send`)."""
            self.close_connection = True
            words = self.responses.get(code, ("Something went wrong",))[0]      # (v0.142.0) its fixed words only: nothing of the request itself
            try:
                self._send(code, "text/plain; charset=utf-8", f"{code} {words}\n".encode("utf-8", "replace") if self.command != "HEAD" else b"")
            except Exception:                            # noqa: BLE001  nothing more can be said on this connection
                pass

        def do_GET(self):                                # noqa: N802
            # A program asking where a request it filed stands: the request door's rules, before anything else (as a
            # filing is: through a tunnel or a proxy, under another address).
            job = JOB.fullmatch(self.path.split("?", 1)[0])
            if job and not job.group("cancel"):
                return self._request_job(job.group("project"), int(job.group("number")), False)
            # This server is for the machine it runs on, or hosted for its one address. A page on another site that
            # names it by another address is turned away.
            if site.hosted and self.path == "/healthz":      # the proxy in front asks by number whether it is up: told that, and nothing else
                return self._send(200, "text/plain; charset=utf-8", b"ok\n")
            if not site.named(self.headers.get("Host")):
                return self._send(403, "text/plain; charset=utf-8", b"This server answers at its own address only.\n" if site.hosted else b"This server answers on this machine only.\n")
            where, _, query = self.path.partition("?")
            if agents is not None and (where == "/mcp" or where.startswith("/agent/")):
                return self._agent("GET", where, query)
            if self._two():
                return self._json(400, {"error": "Show a key or a sign-in, not both."})
            if where in ("/", "/index.html"):
                # On a floor that signs people in by itself: a person's own visit to "/" (not /index.html), from a
                # browser that brings no cookie of the sign-in's at all (no session, no attempt, nothing that says to
                # wait), is sent on to begin it. Only "/signin/auto", always: nothing from the address is used.
                if auto_on and where == "/" and self._a_visit() and not self._carries(site.cookie, attempt_cookie, auto_cookie):
                    return self._send(302, "text/plain; charset=utf-8", b"", (("Location", "/signin/auto"), ("Referrer-Policy", "no-referrer"), self._mark("try", AUTO_TRY)))
                return self._send(200, "text/html; charset=utf-8", page)
            if where.startswith("/page/"):
                # One of the pages' own scripts or styles, by its exact name (a digest of what it holds): the same for
                # everybody, and never changing under its name.
                found = page_files.get(where)
                if found is None:
                    return self._send(404, "text/plain; charset=utf-8", b"No such file here.\n")
                return self._send(200, found[1], found[0], cache="public, max-age=31536000, immutable")
            if where.startswith("/fonts/"):
                # One of the app's own fonts, by its exact name: they are public, and the same for everybody.
                name = where[len("/fonts/"):]
                try:
                    body = (FONTS / name).read_bytes() if name in FONT_FILES else None
                except OSError:
                    body = None
                if body is None:
                    return self._send(404, "text/plain; charset=utf-8", b"No such font here.\n")
                return self._send(200, "font/woff2", body, cache="public, max-age=86400")
            if auto_on and where == "/signin/auto":
                try:
                    return self._by_itself()
                except Exception:  # noqa: BLE001  whatever went wrong (the store could not be asked, say): the page, with its button
                    return self._send(200, "text/html; charset=utf-8", page, self._rest())
            if one_click and where in ("/signin/start", "/signin/callback") or agents is not None and where == "/signin/agent":
                try:
                    return self._one_click(where, query)
                except Exception:  # noqa: BLE001  whatever went wrong, it is said in words, and nothing of it is repeated
                    return self._said(503, "The sign-in could not be done", ["Something went wrong here, so nothing was signed in."], more=(self._attempt(), *self._rest()))
            mine = self._mine()
            if mine is None:
                # A server people sign in to, and this person has not: it says so, and nothing else.
                if where.rstrip("/") == "/api/v1/me":
                    # On a floor that signs people in by itself, a session cookie that certainly names no session is
                    # taken away (so that it does not stand in the way of the next sign-in), with "rest" (`_ended`).
                    sid = self._sid() if auto_on else None
                    done = {"cookie": "", "more": self._ended()} if sid is not None and signins.gone(sid) else {}
                    return self._json(200, {"login": None, "where": "sign-in", "may": [], "sign_in": True, "signed_in": False, "let_in": signins.let_in or None,
                                            "one_click": one_click, "sign_ins_kept": kept_in, **self._lasting(None), "factory_version": __version__, "read_only": True, **by_records}, **done)
                return self._json(401, {"error": "Sign in with GitHub to see this.", "sign_in": True})
            if agents is not None and where == "/api/v1/agents":
                return self._json(*agents.press(self._sid(), mine, "", {}))
            extra, opens = (), (found := ROUTE.fullmatch(where)) is not None and found["what"] == "open"
            try:
                code, body = answer(mine, self.path, self.headers, guide, offers)
                opened = body if opens and code == 200 else None      # (a project opened: who is looking goes with it, as /me says it)
                if opened is not None:
                    body = answer(mine, "/api/v1/me", self.headers)[1]
                if signins is not None and (opened is not None or where.rstrip("/") == "/api/v1/me"):
                    body = {**body, "where": "sign-in", "sign_in": True, "signed_in": True, "one_click": one_click, "sign_ins_kept": kept_in, **self._lasting(self._sid()), **by_records}
                    # Signed in, on a floor that signs people in by itself, from a browser not yet told so (a sign-in
                    # made before the setting was on): told "in" now, for as long as the session has left.
                    if auto_on and self._held(auto_cookie) != "in" and (left := signins.left(self._sid())):
                        extra = (self._mark("in", left),)
                if opened is not None:
                    body = {**opened, "me": body}
            except Exception as e:  # noqa: BLE001  whatever went wrong, the page is told in words
                code, body = 503, {"error": f"The factory could not work that out ({type(e).__name__}). Try reading again."}
            if code == 401 and signins is not None:      # the sign-in was ended (GitHub says no to every project): the cookie names nothing now
                return self._json(code, body, cookie="", more=self._ended())
            self._send(code, "application/json; charset=utf-8", json.dumps(body).encode(), extra)

        def _two(self) -> bool:
            """A request that shows an agent's key and a person's sign-in at once is nobody's: refused, whichever is good."""
            return agents is not None and self._sid() is not None and any("off_agent_" in one for one in self.headers.get_all("Authorization") or [])

        def _agent(self, method: str, where: str, query: str) -> None:
            """An agent's own way in, by its key and nothing else (agents.py). It opens the looks on factory/actions.py's list."""
            def read(n: int) -> bytes:
                if self.connection is None:              # (handed over whole, as on AWS Lambda: there is nothing to wait for)
                    return self.rfile.read(n)
                try:
                    return self._read_by(BODY_SECONDS)(n)
                finally:
                    self.connection.settimeout(self.timeout)
            self.close_connection = True                 # (what is not read of a body is never read as another request)
            try:
                code, body, more = agents.serve(method, where, query, self.headers, self._caller(), read, self._carries(site.cookie, attempt_cookie))
            except Exception:  # noqa: BLE001  in fixed words: nothing of it is repeated
                code, body, more = 503, {"error": "Your factory could not work that out. Try again shortly."}, ()
            self._send(code, "application/json; charset=utf-8", b"" if body is None else json.dumps(body).encode(), tuple(more))

        def _read_by(self, seconds: float):
            """A reader for a body that must all arrive within `seconds` in all, however slowly it trickles: each
            wait is given only the time left, and TimeoutError says it ran out."""
            def read(n: int) -> bytes:
                end, parts, left = time.monotonic() + seconds, [], n
                while left > 0:
                    remaining = end - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("the body did not arrive in time")
                    self.connection.settimeout(remaining)
                    chunk = self.rfile.read1(min(left, 65536))
                    if not chunk:
                        break
                    parts.append(chunk)
                    left -= len(chunk)
                return b"".join(parts)
            return read

        def _request_door(self, project: str) -> None:
            """The request door (intake.py): another program's request, with its own key and nothing else. Before
            the deciding routes' checks, which it does not use: no cookie is read, no Host or Origin is asked
            about, and nothing permits another website's page. Nothing of the key or the body is ever logged."""
            from . import intake                         # loaded only when a request comes to the door
            if door is None:
                code, body, more = (*intake.OFF, ())
            else:
                try:
                    # A finite time for the body to arrive (intake.Door.answer reads it before its lock): a slow sender
                    # is refused, not waited for, on every server, not only a hosted one.
                    try:
                        code, body, more = door.answer(project, self.headers, self._read_by(BODY_SECONDS), projects)
                    finally:
                        self.connection.settimeout(self.timeout)
                    if code == 408:
                        self.close_connection = True         # what is left of its body is not read as another request
                except Exception:  # noqa: BLE001  whatever went wrong, in fixed words
                    code, body, more = 500, {"error": "Something went wrong here, so it is not known whether the issue was opened. Look on GitHub before asking again."}, ()
            self._send(code, "application/json; charset=utf-8", json.dumps(body).encode(), tuple(more))

        def _request_job(self, project: str, number: int, cancel: bool) -> None:
            """Where a request stands, or cancel it (intake.Door.job): for the key that filed it, by the door's rules."""
            from . import intake
            if door is None:
                code, body, more = (*intake.OFF, ())
            else:
                try:
                    code, body, more = door.job(project, number, self.headers, projects, cancel)
                except Exception:  # noqa: BLE001  whatever went wrong, in fixed words
                    code, body, more = 500, {"error": "Something went wrong here. Look on GitHub before asking again."}, ()
            self._send(code, "application/json; charset=utf-8", json.dumps(body).encode(), tuple(more))

        def _ask(self, where: str, length: int) -> None:
            """The Request page (`ask`): reached only past the deciding checks above. The sign-in is asked before
            anything is read; then a body up to the door's own size (a brief), in the door's own time."""
            from . import intake
            if not 0 <= length <= intake.LARGEST:
                self.close_connection = True             # its body is not read: nothing of it is read as another request
                return self._send(413, "application/json; charset=utf-8", json.dumps({"error": intake.TOO_LARGE[1]["error"]}).encode())
            mine = self._mine()
            if mine is None:
                self.close_connection = True
                return self._json(401, {"error": "Sign in with GitHub first.", "sign_in": True})
            try:
                if self.connection is None:              # (handed over whole, as on AWS Lambda: there is nothing to wait for)
                    sent = self.rfile.read(length)
                else:
                    try:
                        sent = self._read_by(BODY_SECONDS)(length)
                    finally:
                        self.connection.settimeout(self.timeout)
            except TimeoutError:
                self.close_connection = True             # what is left of its body is not read as another request
                return self._send(408, "application/json; charset=utf-8", json.dumps({"error": intake.SLOW[1]["error"]}).encode())
            try:
                code, body = ask(mine, where, self.headers, sent)
            except Exception as e:  # noqa: BLE001  it may or may not have been sent: say so, never just hang up
                code, body = 409, {"error": f"Something went wrong here ({type(e).__name__}), so it is not known whether this was done. Look under Your requests before trying again.", "not_known": True}
            if code == 401 and signins is not None:
                return self._json(code, body, cookie="", more=self._ended())
            self._send(code, "application/json; charset=utf-8", json.dumps(body).encode())

        def do_POST(self):                               # noqa: N802
            requested = REQUESTS.fullmatch(self.path.split("?", 1)[0])
            if requested:
                return self._request_door(requested.group("project"))
            job = JOB.fullmatch(self.path.split("?", 1)[0])
            if job and job.group("cancel"):
                return self._request_job(job.group("project"), int(job.group("number")), True)
            where = self.path.split("?", 1)[0].rstrip("/")
            if agents is not None and where == "/mcp" and site.named(self.headers.get("Host")):
                return self._agent("POST", self.path.partition("?")[0], self.path.partition("?")[2])
            if self._two():
                self.close_connection = True
                return self._json(400, {"error": "Show a key or a sign-in, not both."})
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
            if ASKS.fullmatch(where):
                return self._ask(where, length)
            if not 0 <= length <= 4096:
                return self._send(400, "application/json; charset=utf-8", b'{"error": "The request could not be read."}')
            sent = self.rfile.read(length)
            if signins is not None and signins.one_click and where in ("/api/v1/sign-in", "/api/v1/sign-in/check"):
                # A server that signs people in with one click refuses the code way, whole: nothing is begun,
                # nothing is asked of GitHub, nobody is signed out, and no cookie is set.
                return self._json(403, {"error": NO_CODE})
            if signins is not None and where in ("/api/v1/sign-in", "/api/v1/sign-in/check", "/api/v1/sign-out"):
                try:
                    if where == "/api/v1/sign-in":
                        if callers is not None and not callers.allow(self._caller()):
                            return self._json(429, {"error": "Too many sign-ins were begun from where you are. Try again in ten minutes."})
                        signins.out(self._sid())
                        sid, show = signins.begin()
                        return self._json(200, show, cookie=sid)
                    if where == "/api/v1/sign-out":
                        signins.out(self._sid())
                        # Signed out is out: on a floor that signs people in by itself, not again by itself from this
                        # browser for AUTO_OUT (the button still signs anybody in at once).
                        return self._json(200, {"signed_in": False}, cookie="", more=(self._mark("out", AUTO_OUT),) if auto_on else ())
                    sid = self._sid()
                    state = signins.check(sid)
                    # Signed in by a code: the cookie given at the start, which named only an attempt, is given
                    # again with the lifetime the session has left. (Asked again later it says the time left
                    # then, never more.)
                    left = signins.left(sid) if state == "signed_in" and site.hosted else None
                    return self._json(200, {"state": state}, cookie=sid if left else None, lasts=left)
                except signin.SignInError as e:
                    return self._json(503, {"error": str(e)})
                except Exception as e:  # noqa: BLE001
                    return self._json(503, {"error": f"The {'sign-out' if where == '/api/v1/sign-out' else 'sign-in'} could not be done ({type(e).__name__}). Try again."})
            mine = self._mine()
            if mine is None:
                return self._json(401, {"error": "Sign in with GitHub first.", "sign_in": True})
            if agents is not None and where in ("/api/v1/agents/start", "/api/v1/agents/finish", "/api/v1/agents/off", "/api/v1/agents/limit"):
                return self._json(*agents.press(self._sid(), mine, where.rpartition("/")[2], sent))
            try:
                code, body = act(mine, self.path, self.headers, sent)
            except Exception as e:  # noqa: BLE001  it may or may not have been sent: say so, never just hang up
                code, body = 409, {"error": f"Something went wrong here ({type(e).__name__}), so it is not known whether this was done. Look on GitHub before trying again.", "not_known": True}
            if code == 401 and signins is not None:
                return self._json(code, body, cookie="", more=self._ended())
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


def find_projects(named: list[str], environ, run=subprocess.run) -> tuple[list[str], str]:
    """(the projects to answer for, why not). `--repo` given once or more, else GITHUB_REPOSITORIES (several, with
    commas between), else what there always was: GITHUB_REPOSITORY, or the checkout's `origin`. Several are each
    OWNER/REPO, no project twice (GitHub takes capitals and small letters as the same name), MAX_PROJECTS at most."""
    several = [name.strip() for name in named] if len(named) > 1 else [name.strip() for name in (environ.get("GITHUB_REPOSITORIES") or "").split(",") if name.strip()] if not named else []
    if not several:
        one = named[0] if named and PROJECT.fullmatch(named[0]) else find_project(environ, run)
        return ([one], "") if one else ([], "Which project? Give --repo OWNER/REPO, or run this inside a checkout of it.")
    bad = [name for name in several if not PROJECT.fullmatch(name)]
    if bad:
        return [], f"Each project is given as OWNER/REPO. This is not one: {bad[0][:120]!r}."
    twice = sorted({name for name in several if [other.lower() for other in several].count(name.lower()) > 1}, key=str.lower)
    if twice:
        return [], f"{twice[0]} is given twice. Each project is given once."
    if len(several) > MAX_PROJECTS:
        return [], f"One server answers for {MAX_PROJECTS} projects at most; {len(several)} were given."
    return several, ""


def main(argv: list[str] | None = None) -> int:
    made = build(argv)
    if not isinstance(made, Built):
        return made
    args, site, secret = made.args, made.site, made.one_click
    # What the start says it serves: the projects given (A WALK), or on a listed floor the records in its store.
    projects = None if listed(made) else every_one(made.serving)
    project = projects[0] if projects else ""
    try:
        server = http.server.ThreadingHTTPServer((args.bind or ("0.0.0.0" if site.hosted else "127.0.0.1"), args.port), made.handler())
    except OSError:
        print(f"Port {args.port} cannot be listened on here: give another with --port.", file=sys.stderr)
        return 2
    address = f"http://127.0.0.1:{args.port}/"
    if site.hosted and projects is None:
        print(f"The Open Factory Floor app for the projects kept as records in its store is hosted at https://{site.host}/ (listening on port {args.port}). It has no access of its "
              f"own: each person signs in with GitHub ({'one click' if secret else 'a code to type'}) and it reads{' and decides' if args.decide else ''} as them. "
              f"Let in: those GitHub lets {args.let_in} to a project that has a record, to that project.", flush=True)
    elif site.hosted:
        print(f"The Open Factory Floor app for {project if len(projects) == 1 else ', '.join(projects)} is hosted at https://{site.host}/ (listening on port {args.port}). It has no access of its "
              f"own: each person signs in with GitHub ({'one click' if secret else 'a code to type'}) and it reads{' and decides' if args.decide else ''} as them. "
              f"Let in: those GitHub lets {args.let_in} to {'the project' if len(projects) == 1 else 'a project, to that project'}.", flush=True)
    else:
        print(f"The Open Factory Floor app for {project} is at {address}  (this machine only; Ctrl-C stops it)")
    if getattr(args, "intake", False):
        print("The request door is open (--intake): a program with one of this project's keys may file a request, opened with your access, that waits for a person's go-ahead "
              "(a request filed with an owner's key is given it)."
              if not site.hosted and not args.sign_in else "The request door (--intake) is not available on a hosted floor yet: it answers that it is not.", flush=True)
    if site.hosted and made.auto:
        print("Somebody who arrives with no sign-in here is taken to GitHub to sign in by itself (--sign-in-auto on); after a refusal or a sign-out, the button.", flush=True)
    elif site.hosted:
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



class Built:
    """A server made ready and not yet answering anybody: everything `build` settled. `handler()` makes the
    request handler (and, where people sign in, their sign-ins: `signins`). `main` listens with it; on AWS Lambda
    nothing listens, and on_lambda.py hands it one request at a time."""

    def __init__(self, args, site: Site, projects: list, one_click: bool, shared: bool, make, later=(), serving=None, listed: bool = False, auto: bool = False):
        self.args, self.site, self.projects, self.one_click, self.shared, self._make, self.signins = args, site, projects, one_click, shared, make, None
        self.auto = bool(auto)       # it begins the one-click sign-in by itself (--sign-in-auto on)
        self.serving = serving if serving is not None else served.Fixed(projects)      # what this server serves (build)
        self.listed = bool(listed)   # its projects are records in its store (FACTORY_PROJECTS=store): `serving` is a served.Listed, `projects` empty
        self.later = list(later)     # tidying that need not be done before anybody is answered: for whoever runs this to do once, when it has the time

    def handler(self):
        made, self.signins = self._make()
        return made


def build(argv: list[str] | None = None, sharing: dict | None = None, proxied: bool = True):
    """Read what the server was told (the command line, and the environment beside it), refuse in words whatever
    cannot be, and make everything ready: a `Built`, or the code to stop with when nothing may be started (why
    has then been said). `sharing`: more for the sign-ins of a server whose copies share a store (shared.SignIns),
    from whoever runs this in another way than `main` does. `proxied`: as `handler`."""
    parser = argparse.ArgumentParser(description="See your factory: its lines, and what is on them now. Runs on this machine only.")
    parser.add_argument("--repo", action="append", default=[], help="OWNER/REPO (default: GITHUB_REPOSITORY, or this checkout's origin). With --hosted it may be given more "
                        "than once (or GITHUB_REPOSITORIES may hold several, with commas between): one server, several projects, one sign-in.")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--no-open", action="store_true", help="do not open the browser")
    parser.add_argument("--intake", action="store_true", help="open the request door: another program may file a request into a hopper with a key made by "
                        "`python -m factory.intake key new`. Each opens one issue, with your access, that waits for a person's go-ahead, unless filed with an owner's key. "
                             "On this machine only (docs/REQUESTS.md).")
    parser.add_argument("--decide", action="store_true", help="allow deciding from the page: merging a change that has passed, releasing what a gate holds, giving a request the go-ahead. "
                        "Each is done on GitHub as you, after you confirm it. Without this the app only looks.")
    parser.add_argument("--sign-in", metavar="CLIENT_ID", default="", help="have each person sign in with GitHub (its device flow) and use THEIR access, in place of "
                        "this machine's own. CLIENT_ID is the public client id of a GitHub App with device flow enabled, installed on the repository. No secret is needed. "
                        "(With --hosted, the environment variable FACTORY_SIGN_IN_SECRET may hold the app's client secret: people then sign in with one click. "
                        "It is read from the environment only; there is no flag for it.)")
    parser.add_argument("--hosted", metavar="ADDRESS", default=os.environ.get("FACTORY_HOSTED", ""), help="host it for a team at https://NAME, behind a proxy that holds the certificate "
                        "and sets X-Forwarded-For. Needs --sign-in. Only people GitHub lets write to the project are let in (see --let-in).")
    parser.add_argument("--let-in", choices=sorted(LET_IN), default=os.environ.get("FACTORY_LET_IN") or "write", help="with --hosted: whom to let in, by what GitHub lets them do on "
                        "the project (default: write). `read` on a public project lets in anybody with a GitHub account.")
    parser.add_argument("--keep", metavar="WHERE", default=os.environ.get("FACTORY_KEEP", ""), help="with --hosted: where to keep the project's history so that a restart does not "
                        "begin from nothing: a directory on a disk that stays, or s3://BUCKET/PREFIX (docs/HOSTING.md)")
    parser.add_argument("--keep-sign-ins", metavar="KEY", default=os.environ.get("FACTORY_SESSIONS_KEY", ""), help="with --hosted and --keep: keep people signed in across a "
                        "restart. KEY is an AWS KMS key (its id, an alias, or its ARN). Each session's refresh token is then kept in the kept place, locked by that key; "
                        "no access token is. Without it nothing of a sign-in is kept, and a restart signs everybody out (docs/HOSTING.md)")
    parser.add_argument("--ai-keys", metavar="KEY", default=os.environ.get("FACTORY_AI_KEYS", ""), help="with --store: an AWS KMS key (its id, alias or ARN) that locks the AI keys "
                        "people put in here, each project's, organisation's or person's own (docs/REQUESTS.md, \"AI keys\"). Off unless given. Without AWS, give the one key this floor is to "
                        "use as FACTORY_AI_KEY, or in the file FACTORY_AI_KEY_FILE names. Or FACTORY_AI_KEYS")
    parser.add_argument("--store", metavar="WHERE", default=os.environ.get("FACTORY_STORE", ""), help="with --hosted, --keep s3://… and --keep-sign-ins: dynamodb://TABLE, a DynamoDB "
                        "table that several copies of this server share, so that they behave as one. Sessions are then kept in the table, every token in it locked by the "
                        "KMS key; without it everything is as it always was, in this one copy's memory (docs/SERVERLESS.md)")
    parser.add_argument("--theme", metavar="NAME", default=os.environ.get("FACTORY_THEME") or themes.DEFAULT, help="the floor's own theme, its colours and fonts, for everybody who "
                        "has not chosen another for themselves on the page (default: transit). A theme changes how the floor looks, never what it means (docs/THEMES.md)")
    parser.add_argument("--setup-guide", metavar="URL", default=os.environ.get("FACTORY_SETUP_GUIDE", ""), help="the https address of the setup guide the page points to "
                        f"when a project has no factory file yet (default: {SETUP_GUIDE})")
    parser.add_argument("--projects", metavar="WHERE", default=os.environ.get("FACTORY_PROJECTS", ""), help="with --hosted, --sign-in and --store: `store`, to serve the "
                        "projects kept as records in the store (python3 -m factory.served), added and removed while the floor runs, in place of any given at start "
                        "(docs/SERVERLESS.md)")
    parser.add_argument("--github-news", metavar="WHERE", default=os.environ.get("FACTORY_GITHUB_NEWS", ""), help="with --projects store: dynamodb://TABLE, the table where "
                        "the function that takes GitHub's deliveries (factory/github_events.py) marks that something happened, so that an open page shows it sooner "
                        "(docs/SERVERLESS.md; default: GitHub is only asked)")
    parser.add_argument("--copy", metavar="WHERE", default=os.environ.get("FACTORY_COPY", ""), help="with --projects store: dynamodb://TABLE, a table of its own for "
                        "what GitHub last said of each project, so that a reading asks only what moved (docs/SERVERLESS.md; FACTORY_COPY)")
    parser.add_argument("--github-feed", metavar="WHERE", default=os.environ.get("FACTORY_GITHUB_FEED", ""), help="with --feed: dynamodb://TABLE, the table of its own where what "
                        "GitHub's deliveries say is kept (docs/SERVERLESS.md; FACTORY_GITHUB_FEED)")
    parser.add_argument("--feed", metavar="off|shadow|on", default=os.environ.get("FACTORY_FEED") or "off", help="with --copy: `shadow` compares what GitHub's deliveries say with "
                        "what GitHub answers, and writes the count of differences to the log; nothing is shown from it. `on` draws the page from them first, while GitHub is asked, and "
                        "is refused without --feed-proof (default: off; FACTORY_FEED)")
    parser.add_argument("--feed-proof", metavar="WORDS", default=os.environ.get("FACTORY_FEED_PROOF", ""), help="with --feed on: what the shadow has shown, the last line of "
                        "hosting/feed_count.py (docs/SERVERLESS.md; FACTORY_FEED_PROOF)")
    parser.add_argument("--feed-accounts", metavar="N,N", default=os.environ.get("FACTORY_FEED_ACCOUNTS", ""), help="with --feed: the GitHub accounts it is for, by number: the list the function that "
                        "takes the deliveries keeps by. Only their projects have a feed, and a stored copy kept twelve months; every other has neither (FACTORY_FEED_ACCOUNTS)")
    parser.add_argument("--check-often", action="store_true", default=os.environ.get("FACTORY_CHECK_OFTEN", "") == "1", help="with --github-news: let an open page ask this server "
                        "every second or few whether its project has changed, in place of every half minute")
    parser.add_argument("--roles", metavar="FUNCTION", default=os.environ.get("FACTORY_ROLES", ""), help="with --projects store: the account service's function that "
                        "says what role a person holds in an organisation, NAME-roles, for the page \"People and roles\" (default: there are no roles)")
    parser.add_argument("--not-served-link", metavar="URL", default=os.environ.get("FACTORY_NOT_SERVED_LINK", ""), help="with --projects store: the https address of a page "
                        "that says how to have a project served here, linked from what somebody none of whose projects is served is told (default: no link)")
    parser.add_argument("--app-slug", metavar="SLUG", default=os.environ.get("FACTORY_APP_SLUG", ""), help="with --sign-in: the GitHub App's slug, as in "
                        "https://github.com/apps/SLUG, for the page's \"Connect another organisation\" links to GitHub's own page for installing it (default: no link)")
    parser.add_argument("--account", metavar="URL", default=os.environ.get("FACTORY_ACCOUNT", ""), help="with --sign-in: the https address of the account service's page "
                        "that sets the factory up in a repository, where \"Set it up\" hands over, the repository named only as a hint (default: the page shows the steps "
                        "to set it up by a pull request)")
    parser.add_argument("--bind", metavar="IP", default="", help="with --hosted: the address to listen on (default: every address). Without --hosted the app listens on 127.0.0.1 only.")
    parser.add_argument("--agents", metavar="on|off", default=os.environ.get("FACTORY_AGENTS", ""), help="with --projects store and one-click sign-in: `on` lets each person "
                        "connect their own agents (Claude, Codex), which may look at what that person may see and do nothing else (docs/YOUR_AGENTS.md; default: off). "
                        "FACTORY_AGENTS_SINCE, a time as 2027-01-31T09:00:00Z, refuses every agent connected before it")
    parser.add_argument("--sign-in-auto", metavar="on|off", default=os.environ.get("FACTORY_SIGN_IN_AUTO", ""), help="on a hosted floor that signs people in with one click: `on` "
                        "begins that sign-in by itself when a person arrives with no sign-in here, in place of showing the button (default: off). docs/APP.md, \"Signing in by itself\"")
    args = parser.parse_args(argv)
    args.sign_in = args.sign_in or os.environ.get("FACTORY_SIGN_IN", "")
    args.decide = args.decide or os.environ.get("FACTORY_DECIDE", "") == "1"
    try:
        shipped = themes.names()
    except themes.ThemeError as e:
        print(f"The app's themes cannot be used: {e} Nothing was started.", file=sys.stderr)
        return 2
    if args.theme not in shipped:
        print(f"There is no theme called {args.theme!r} (--theme, or FACTORY_THEME). The themes are: {', '.join(shipped)}. Nothing was started.", file=sys.stderr)
        return 2
    if args.let_in not in LET_IN:
        print("FACTORY_LET_IN is `write` or `read`.", file=sys.stderr)
        return 2
    try:
        args.setup_guide = setup_guide(args.setup_guide)
    except ValueError:
        print("--setup-guide (or FACTORY_SETUP_GUIDE) takes the https address of a setup guide, such as https://example.com/setup/: a name after https://, "
              "no user name or password, plain ASCII with no spaces, at most 500 characters. Nothing was started.", file=sys.stderr)
        return 2
    if args.projects not in ("", "store"):
        print("--projects (or FACTORY_PROJECTS) is `store`, or not given at all. Nothing was started.", file=sys.stderr)
        return 2
    by_records = args.projects == "store"
    if args.agents not in ("", "on", "off"):
        print("--agents (or FACTORY_AGENTS) is `on` or `off`. Nothing was started.", file=sys.stderr)
        return 2
    if args.sign_in_auto not in ("", "on", "off"):
        print("--sign-in-auto (or FACTORY_SIGN_IN_AUTO) is `on` or `off`. Nothing was started.", file=sys.stderr)
        return 2
    auto = args.sign_in_auto == "on"
    try:
        args.not_served_link = not_served_link(args.not_served_link)
    except ValueError:
        print("--not-served-link (or FACTORY_NOT_SERVED_LINK) takes the https address of a page, such as https://example.com/served/: a name after https://, "
              "no user name or password, plain ASCII with no spaces, at most 500 characters. Nothing was started.", file=sys.stderr)
        return 2
    if args.not_served_link and not by_records:
        print("--not-served-link (or FACTORY_NOT_SERVED_LINK) goes with --projects store (FACTORY_PROJECTS=store): only a floor whose projects are records in its store "
              "says it. Nothing was started.", file=sys.stderr)
        return 2
    if args.app_slug and (len(args.app_slug) > 100 or not APP_SLUG.fullmatch(args.app_slug)):
        print("--app-slug (or FACTORY_APP_SLUG) is a GitHub App's slug, as in https://github.com/apps/SLUG: small letters, digits and single dashes between them, "
              "at most 100 characters. Nothing was started.", file=sys.stderr)
        return 2
    try:
        args.account = account_page(args.account)
    except ValueError:
        print("--account (or FACTORY_ACCOUNT) takes the https address of the account service's setup page, such as https://account.example.com/setup: a name after "
              "https://, no user name, password, query or fragment, plain ASCII with no spaces, at most 500 characters. Nothing was started.", file=sys.stderr)
        return 2
    if (args.app_slug or args.account) and not args.sign_in:
        print("--app-slug and --account (FACTORY_APP_SLUG, FACTORY_ACCOUNT) go with --sign-in: only a floor that signs people in lists the repositories they can reach. "
              "Nothing was started.", file=sys.stderr)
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
    # A floor whose projects are records in its store: only hosted, behind a sign-in, with a store to keep the
    # records in; and never with projects given at start as well (which would it serve?). Refused, in words, here.
    if by_records:
        if not (site.hosted and args.sign_in and args.store):
            print("--projects store (FACTORY_PROJECTS=store) goes with --hosted, --sign-in and --store: the projects are records kept in the store, and each person "
                  "signs in with GitHub. Nothing was started.", file=sys.stderr)
            return 2
        if args.repo or os.environ.get("GITHUB_REPOSITORY") or os.environ.get("GITHUB_REPOSITORIES"):
            print("--projects store (FACTORY_PROJECTS=store) serves the projects kept as records in the store, and no others: give no --repo, GITHUB_REPOSITORY or "
                  "GITHUB_REPOSITORIES with it. Nothing was started.", file=sys.stderr)
            return 2
    # Keeping people signed in across a restart: only when a key to lock what is kept was named, only hosted, and
    # only beside a kept history. Everything that can be known to be wrong without asking anybody is refused
    # here, in words, before anything is listened on. The locking is AWS KMS's or nobody's: there is no cipher
    # in this app to fall back on, and none is made up.
    locker = None
    if args.keep_sign_ins:
        if not (site.hosted and args.keep):
            print("--keep-sign-ins goes with --hosted and --keep: sign-ins are kept beside the history, in the place --keep names. Nothing was started.", file=sys.stderr)
            return 2
        try:
            locker = kms.key(args.keep_sign_ins, os.environ)
        except ValueError as e:
            print(f"{e} Nothing was started.", file=sys.stderr)
            return 2
        if not keep.given_access(os.environ):
            print("--keep-sign-ins needs AWS KMS to lock what it keeps, and this container was given no AWS access to ask it with. Nothing else is used in its place: "
                  "no sign-in is ever kept unlocked, or locked by something home-made. Nothing was started. Run it where a container is given a role, or without --keep-sign-ins.", file=sys.stderr)
            return 2
    # A store that several copies of the server share (store.py, shared.py): only when a table is named, and then
    # only with everything it needs: an S3 place for what is too large for a table, and a KMS key, since sessions
    # are then in the table and no token is ever put there unlocked. Nothing of it is loaded otherwise.
    table = None
    if args.store:
        if not (site.hosted and args.keep.startswith("s3:") and locker is not None):
            print("--store goes with --hosted, --keep s3://BUCKET/PREFIX and --keep-sign-ins KEY: what the copies share is kept in the table and in that bucket, and every "
                  "token in the table is locked by that key. Nothing was started.", file=sys.stderr)
            return 2
        from . import shared, store as shared_store      # noqa: PLC0415  loaded only by a server that was given a table
        try:
            table = shared_store.named(args.store, os.environ, space=site.host)
        except ValueError as e:
            print(f"{e} Nothing was started.", file=sys.stderr)
            return 2
    told = None
    if args.github_news:
        if not by_records:
            print("--github-news (or FACTORY_GITHUB_NEWS) goes with --projects store: only a project's record says which repository GitHub's deliveries are about. Nothing was started.", file=sys.stderr)
            return 2
        from . import news                               # noqa: PLC0415  loaded only by a server that is told what GitHub says
        try:
            told = news.News(shared_store.named(args.github_news, os.environ, space=site.host), often=args.check_often)
        except ValueError:
            print("--github-news (or FACTORY_GITHUB_NEWS) takes dynamodb://TABLE, in the region AWS_REGION says. Nothing was started.", file=sys.stderr)
            return 2
    elif args.check_often:
        print("--check-often (or FACTORY_CHECK_OFTEN=1) goes with --github-news: without it there is nothing sooner to see. Nothing was started.", file=sys.stderr)
        return 2
    copies = None
    if args.copy:
        if not by_records:
            print("--copy (or FACTORY_COPY) goes with --projects store: a copy is kept under the number in a project's record. Nothing was started.", file=sys.stderr)
            return 2
        from . import copied                             # noqa: PLC0415  loaded only by a server that keeps copies
        try:
            copies = copied.Copies(shared_store.named(args.copy, os.environ, space=site.host))
        except ValueError:
            print("--copy (or FACTORY_COPY) takes dynamodb://TABLE, in the region AWS_REGION says. Nothing was started.", file=sys.stderr)
            return 2
    # The feed (feed.py): compared with GitHub (`shadow`), or the page drawn from it first (`on`), and only for the accounts on the list the
    # receiver keeps by. Anybody's project may be on the same floor: another account's has no feed, and its copy no longer life.
    if args.feed not in ("off", "shadow", "on"):
        print("--feed (or FACTORY_FEED) is off or shadow; or on, with the shadow's proof (FACTORY_FEED_PROOF). Nothing was started.", file=sys.stderr)
        return 2
    if args.feed != "off":
        if copies is None or not args.github_feed:
            print("--feed (or FACTORY_FEED) goes with --copy and --github-feed (FACTORY_GITHUB_FEED): it is held against the stored copy. Nothing was started.", file=sys.stderr)
            return 2
        accounts = served.numbers(args.feed_accounts)
        if not accounts:
            print("--feed (or FACTORY_FEED) goes with --feed-accounts (FACTORY_FEED_ACCOUNTS): GitHub's numbers for the accounts it is for, with commas between. Nothing was started.", file=sys.stderr)
            return 2
        from . import feed                               # noqa: PLC0415  loaded only by a server that takes the feed
        lacks = feed.short_of(args.feed_proof) if args.feed == "on" else []
        if lacks:
            print("--feed on (or FACTORY_FEED=on) shows what GitHub's deliveries say, and is refused until a shadow has shown that they agree with GitHub: --feed-proof (or "
                  f"FACTORY_FEED_PROOF), as hosting/feed_count.py writes it from the floor's log, is short of: {', '.join(lacks)}. It is off or shadow until then. Nothing was started.", file=sys.stderr)
            return 2
        try:
            copies.feed = feed.Feed(shared_store.named(args.github_feed, os.environ, space=site.host), accounts=accounts, on=args.feed == "on")
        except ValueError:
            print("--github-feed (or FACTORY_GITHUB_FEED) takes dynamodb://TABLE, in the region AWS_REGION says. Nothing was started.", file=sys.stderr)
            return 2
    if os.environ.get("FACTORY_READER") and copies is not None and told is not None:      # (without both there is nowhere to read from, or no switch: as if it were not given)
        from . import wake                               # noqa: PLC0415  loaded only by a server given one's name
        copies.wake = wake.made(os.environ, told.store, lambda text: print(text, file=sys.stderr, flush=True))
    # People's own AI keys (ai_keys.py): kept in the floor's table, locked by a KMS key of their own; or, on a floor without AWS, the one
    # key it was given. Loaded only by a server given either.
    people_keys = None
    if args.ai_keys or os.environ.get("FACTORY_AI_KEY") or os.environ.get("FACTORY_AI_KEY_FILE"):
        from . import ai_keys                            # noqa: PLC0415
        try:
            people_keys = ai_keys.given(os.environ)
            if args.ai_keys and (people_keys is not None or table is None):
                raise ValueError("--ai-keys (or FACTORY_AI_KEYS) goes with --store, and not with FACTORY_AI_KEY or FACTORY_AI_KEY_FILE: people's keys are kept in that table.")
            if args.ai_keys:
                people_keys = ai_keys.Keys(table, kms.key(args.ai_keys, os.environ, "--ai-keys"), "https://" + site.host)
            from . import talker                         # noqa: PLC0415
            people_keys.model = os.environ.get("FACTORY_AI_MODEL") or talker.MODEL
            if not talker.MODELS.fullmatch(people_keys.model):
                raise ValueError(f"FACTORY_AI_MODEL takes the name of one of Anthropic's models, such as {talker.MODEL}.")
        except ValueError as e:
            print(f"{e} Nothing was started.", file=sys.stderr)
            return 2
    asks_roles = None
    if args.roles:
        if not by_records:
            print("--roles (or FACTORY_ROLES) goes with --projects store: it is for a floor whose projects an account service adds. Nothing was started.", file=sys.stderr)
            return 2
        from . import roles                              # noqa: PLC0415  loaded only by a server that has roles
        try:
            marks = shared_store.named("dynamodb://" + roles.table_of(args.roles), os.environ, space=roles.SPACE)
        except ValueError:
            print("--roles (or FACTORY_ROLES) takes the name of the account service's function for roles, which ends in -roles, in the region AWS_REGION says. "
                  "Nothing was started.", file=sys.stderr)
            return 2
        asks_roles = roles.Roles(args.roles, marks, marks.region, say=lambda text: print(text, file=sys.stderr, flush=True))
    # The GitHub App's client secret, for the one-click sign-in. From the environment alone (what is typed after a
    # command shows in the machine's list of what is running), taken out of it at once, and never printed.
    secret = os.environ.pop("FACTORY_SIGN_IN_SECRET", "")
    # Or, where the platform cannot hand a secret over that way (AWS Lambda): the name of the secret in AWS Secrets
    # Manager, and the server reads it itself, once, now, with its own role (secret.py). It is then held exactly as
    # the environment's is. If it cannot be read nothing is started: a server meant to sign people in with one
    # click never comes up signing them in with a code instead, and never offers a click it cannot finish.
    source = os.environ.get("FACTORY_SIGN_IN_SECRET_FROM", "")
    if source and secret:
        print("FACTORY_SIGN_IN_SECRET and FACTORY_SIGN_IN_SECRET_FROM were both given: give one. Nothing was started.", file=sys.stderr)
        return 2
    if source and not site.hosted:
        print("FACTORY_SIGN_IN_SECRET_FROM is for --hosted only, where GitHub has an address to send people back to. Here people sign in with a code, and it is not read.", file=sys.stderr)
    elif source:
        from . import secret as kept_secret              # noqa: PLC0415  loaded only by a server told to read its secret itself
        try:
            secret = kept_secret.fetch(source, os.environ)
        except kept_secret.SecretError as e:
            print(f"FACTORY_SIGN_IN_SECRET_FROM: {e} Nothing was started: people sign in here with one click or not at all.", file=sys.stderr, flush=True)
            return 2
    if secret and not signin.SECRET.fullmatch(secret):
        print(f"{'What FACTORY_SIGN_IN_SECRET_FROM names' if source else 'FACTORY_SIGN_IN_SECRET'} does not look like a GitHub App's client secret: it is one unbroken run of letters and digits. It was not used.", file=sys.stderr)
        return 2
    if secret and not site.hosted:
        print("FACTORY_SIGN_IN_SECRET is for --hosted only, where GitHub has an address to send people back to. Here people sign in with a code, and it is not used.", file=sys.stderr)
        secret = ""
    if auto and not (site.hosted and args.sign_in and secret):
        print("--sign-in-auto on (or FACTORY_SIGN_IN_AUTO=on) is only for a hosted floor that signs people in with one click: it needs --hosted, --sign-in and the GitHub App's "
              "client secret (FACTORY_SIGN_IN_SECRET or FACTORY_SIGN_IN_SECRET_FROM). A floor that signs people in with a code, or one on your own machine, has nothing to "
              "begin by itself. Nothing was started.", file=sys.stderr)
        return 2
    agents_since = 0
    if args.agents == "on":
        if not (by_records and site.hosted and args.sign_in and secret):
            print("--agents on (or FACTORY_AGENTS=on) is only for a hosted floor whose projects are records in its store (--projects store) and that signs people in with one click. "
                  "Nothing was started.", file=sys.stderr)
            return 2
        try:
            since = os.environ.get("FACTORY_AGENTS_SINCE", "")
            agents_since = calendar.timegm(time.strptime(since, "%Y-%m-%dT%H:%M:%SZ")) if since else 0
        except ValueError:
            print("FACTORY_AGENTS_SINCE is a time as 2027-01-31T09:00:00Z. Nothing was started.", file=sys.stderr)
            return 2
    projects, why_not = ([], "") if by_records else find_projects(args.repo, os.environ)
    if len(projects) > 1 and not site.hosted:
        print("Several projects go with --hosted. On your own machine the app shows one: give one --repo.", file=sys.stderr)
        return 2
    project = projects[0] if projects else ""
    if args.sign_in and not signin.CLIENT_ID.fullmatch(args.sign_in):
        print("--sign-in takes the client id of a GitHub App (it starts with Iv), not a secret or a token.", file=sys.stderr)
        return 2
    token = "" if args.sign_in else find_token(os.environ)
    if not project and not by_records:
        print(why_not, file=sys.stderr)
        return 2
    if not token and not args.sign_in:
        print("No GitHub access found: sign in with `gh auth login`, or set GITHUB_TOKEN to a token that can read the repository.", file=sys.stderr)
        return 2
    # What this server serves: the projects given at start, made once, here, and handed to everything that asks
    # (SignIns, and through it each person's Floors). Each place below that goes over them all is A WALK, through
    # `every_one`, that a server serving the listed projects must put something of its own in place of.
    # On a listed floor: the records in the very store the floor keeps everything else in (`table`, under its own
    # address), read one at a time by name (served.Listed). Nothing is walked there: each place below that walks
    # the fixed list asks `by_records` first.
    serving = served.Listed(table) if by_records else served.Fixed(projects)
    reaching = listing = None
    if by_records:
        # The way a listed floor's door asks GitHub which repositories a person can reach (factory/reach.py): loaded
        # here, for such a floor alone (tests/test_reach.py: the one line in factory/ that loads it for the door).
        from . import reach as reaching                  # noqa: PLC0415
    if args.sign_in:
        # (0.144.0, on Edd's word of 30 Dec 2026) The same, for the repositories listing alone (Floors.available), on
        # any floor that signs people in: never handed to a fixed list's door, which is exactly as it was (on a listed
        # floor the listing may also start the door's own ask, which can only narrow). Never on a
        # floor that signs nobody in (tests/test_reach.py: the one line in factory/ that loads it for the listing).
        from . import reach as listing                   # noqa: PLC0415
    history, staying, places, later = None, None, None, []
    if args.keep:
        try:
            keeper = keep.keeper(args.keep, os.environ)
        except keep.KeepError as e:
            print(str(e), file=sys.stderr)
            return 2
        said = lambda text: print(f"Keeping: {text}", file=sys.stderr, flush=True)      # noqa: E731
        if table is not None:
            # The copies share the history where it always was kept, each project's under its own name or in its
            # own folder, and the cost report beside it. Sessions are in the table, so nothing is kept of them here.
            # THE MAKER of a project's places (where its history is kept, under what name, and its cost report),
            # used when its Room is first made (shared.SignIns). Each project given at start is still made here,
            # before anything is listened on: a name the kept place cannot take stops the server now, as it always
            # did, not at somebody's first question.
            # (A listed floor: each project's in a folder of its own, as for several, made when its Room is first
            # made, ROOMS_KEPT at most at once. There is nothing to walk at start: a name the kept place cannot take
            # is said when that project is first asked about, as "cannot answer just now" (shared.SignIns).)
            places = OnDemand((lambda entry: (keep.under(keeper, entry.id).under((str(entry.repo),)), keep.SHARED_NAME, "cost.json")) if by_records      # PLACE/owner/repo/NUMBER/
                              else (lambda name: (keeper, keep.name_for(name), name.replace("/", "__") + ".cost.json")) if len(projects) == 1
                              else (lambda name: (keep.under(keeper, name), keep.SHARED_NAME, "cost.json")), serving, most=ROOMS_KEPT if by_records else None, kept=by_records)
            try:
                for name in () if by_records else every_one(serving):      # A WALK (fail at start: each project's place, made now); none on a listed floor
                    places[name]
                table.get("usual")                       # asked once, before anything is listened on: is the table there, and may it be used?
            except keep.KeepError as e:
                print(str(e), file=sys.stderr)
                return 2
            except shared_store.Refused as e:
                print(f"--store: {e} Nothing was started.", file=sys.stderr)
                return 2
            except shared_store.StoreError as e:         # it may mend itself: until it does, nobody is taken to be signed in
                print(f"The store: {e}", file=sys.stderr, flush=True)
            print(f"This copy shares {table} with any other copy of this server, and keeps each project's history and cost report in {keeper}. Sessions are kept in the "
                  "table, every token locked by AWS KMS. People stay signed in across a restart.", flush=True)
            # (Sign-ins an earlier run without a store kept in the bucket are removed. It is two asks of the bucket:
            # a server that must be quick to start does it later, with its other work: `Built.later`.)
            tidy = lambda: stay.forget(keeper, say=lambda text: print(text, file=sys.stderr, flush=True))      # noqa: E731
            later.append(tidy) if (sharing or {}).get("later") else tidy()
        elif len(projects) == 1:                         # one project: kept where it always was
            history = kept_history.History(keeper=keeper, name=keep.name_for(project), say=said)
            print(f"The history is kept in {keeper}: " + ("what was kept has been read back." if history.reading else "nothing was kept there yet, or it could not be read."), flush=True)
        else:                                            # several: each in a folder of its own, and none can reach another's
            # THE MAKER of a project's kept history, read back from the kept place, used when its Room is first
            # made (SignIns). Each project given at start is still read back here, before anything is listened on:
            # a name the kept place cannot take stops the server now, as it always did, and the start says how many
            # were read back. So on the fixed list nobody's first question waits for one.
            history = OnDemand(lambda name: kept_history.History(keeper=keep.under(keeper, name), name=keep.SHARED_NAME, say=lambda text: said(f"{name}: {text}")), serving)
            try:
                for name in every_one(serving):          # A WALK (fail at start, and what the start says): never on a listed floor, which always has a store
                    history[name]
            except keep.KeepError as e:
                print(str(e), file=sys.stderr)
                return 2
            back = sum(1 for one in history.values() if one.reading)
            print(f"The histories are kept in {keeper}, each project's in a folder of its own: what was kept has been read back for {back} of {len(projects)}.", flush=True)
        if table is not None:
            pass
        elif locker is not None:
            staying = stay.Stay(keeper, locker, "https://" + site.host, RENEWED_SECONDS, say=lambda text: print(f"Keeping sign-ins: {text}", file=sys.stderr, flush=True))
            print(f"Sign-ins are kept in {keeper}, as {stay.NAME}: for each, a refresh token locked by AWS KMS, and no access token. People stay signed in across a restart, "
                  f"until the week their sign-in lasts is up. {staying.read_back} kept from before.", flush=True)
        else:                                            # not kept: and so nothing an earlier run kept is left behind
            stay.forget(keeper, say=lambda text: print(text, file=sys.stderr, flush=True))

    def make():
        from . import intake                             # the request door: loaded here only, so that the app loads nothing more without it
        page = themes.page_for(PAGE.read_bytes(), args.theme)      # classic: the page byte for byte; another: the one place that names the floor's theme
        # (The setup guide is handed on only when it is not the usual one: the handler's own default is that.)
        guide = {"guide": args.setup_guide} if args.setup_guide != SETUP_GUIDE else {}
        how = {**({} if proxied else {"proxied": False}), **guide, **({"not_served": args.not_served_link} if args.not_served_link else {})}
        offers = {**({"connect": install_page(args.app_slug)} if args.app_slug else {}), **({"set_up": args.account} if args.account else {})}
        if offers:                                       # (said only when set: a floor without them is made exactly as before)
            how["offers"] = offers
        if auto:                                         # (said only when it is on: a floor without it is made exactly as before)
            how["auto"] = True
            if table is not None:                        # counted once for all copies, apart from every other sign-in begun
                how["auto_callers"] = shared.Callers(table, most=AUTO_MOST, kind="auto-caller/")
        if table is not None:
            signins = shared.SignIns(args.sign_in, () if by_records else project if len(projects) == 1 else projects, table, locker, "https://" + site.host, deciding=args.decide,
                                     let_in=args.let_in, secret=secret, places=places, serving=serving, say=log_line,
                                     **({"listed": True, "reaching": reaching} if by_records else {}), **({"news": told} if told is not None else {}), **({"copies": copies} if copies is not None else {}), listing=listing, **(sharing or {}))
            signins.roles, signins.ai_keys = asks_roles, people_keys
            if args.agents == "on":
                from . import agents                     # noqa: PLC0415  loaded only by a floor that lets agents in
                signins.agents = agents.Agents(signins, "https://" + site.host, guide=args.setup_guide, offers=offers, since=agents_since)
            return handler(None, page, signins, site, shared.Callers(table), **({"door": intake.Door("", hosted=True)} if args.intake else {}), **how), signins
        if args.sign_in:
            signins = SignIns(args.sign_in, project if len(projects) == 1 else projects, args.decide, let_in=args.let_in if site.hosted else "", history=history, secret=secret,
                              address="https://" + site.host if site.hosted else "", staying=staying, serving=serving, listing=listing)
            signins.ai_keys = people_keys
            return handler(None, page, signins, site, **({"door": intake.Door("", hosted=True)} if args.intake else {}), **how), signins
        door = {"door": intake.Door(project, intake.place_for(project, args.keep))} if args.intake else {}      # (made exactly as before without it)
        mine = Projects({project: token}, deciding=args.decide, **({"intake": True} if args.intake else {}))
        if people_keys is not None:
            mine.ai_keys = people_keys
        return handler(mine, page, **door, **guide), None
    return Built(args, site, projects, bool(secret), table is not None, make, later, serving=serving, listed=by_records, auto=auto)


if __name__ == "__main__":
    sys.exit(main())
