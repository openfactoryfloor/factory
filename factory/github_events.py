"""Where GitHub's deliveries arrive: a small AWS Lambda function of its own, beside a hosted floor's.

    handler(event, context)          name it as the function's handler: factory.github_events.handler

GitHub sends a delivery to one address of a GitHub App for everything that happens where the App is installed. This
function checks that a delivery is GitHub's and is for a project this floor serves, and leaves a mark (news.py) that
something happened there, with the number of the change, commit or run it was about. It asks GitHub nothing, and answers
at once. It is the floor's one public address with no sign-in, so it can do little: read one secret, look up a project's
record, add to one table, or two, and take a project's stored copy away. The floor's own function has no such address.

WHAT IT KEEPS OF A DELIVERY. In the marks, numbers and nothing else. With the feed on (feed.py, FACTORY_FEED), in a table of
its own, more: the part that hears from GitHub may now store titles, labels, states and usernames from GitHub's messages, and
the page may show them without asking GitHub first; it still never stores descriptions, comments, code or e-mail addresses,
and nothing is ever decided from what it stores. It may store branch names and a fork's repository name as well. (So far they are only compared with what GitHub says, and nothing is shown
from them.)

THE ORDER (`Door.take`). Each step returns on a no, and nothing is written or marked before the last:

    1. The size and the form: a POST, no `Origin` (no browser has business here), the three headers GitHub sends.
    2. The signature: HMAC-SHA256 over the exact bytes received, compared in constant time with each secret held (two
       while one is being changed). GitHub's older SHA-1 header is never looked at.
    3. Only now is the body read as JSON.
    4. The installation, against the list this function was given. NOT ON THE LIST: DROPPED, whatever the event is. A
       list that is missing, empty or cannot be read drops everything; there is no word for "all".
    5. That it was sent for this GitHub App, and is an event the floor has a use for.
    6. That the repository is one the floor serves: its record is there, and holds GitHub's very number for it.
    7. That this delivery has not come before. It is remembered only after its marks are left. The delivery's id and the
       kind of event come in headers, which GitHub's signature does not cover, so somebody holding one signed body could
       send it again under another id or kind: what that can do is bounded by the marks themselves (a time, for a project
       the body names; one reading in 15 seconds, within the allowance's share; GitHub asked again), not by this step.

With the feed, before the marks: the installation and the account, against two more lists, and the feed's own limits.
A feed that cannot be written stops nothing. Where the App or the repository was taken away, everything the feed holds of
it goes at once, after the marks, AND SO DOES ITS STORED COPY (copied.py), where the function was given that table; when
either cannot be done the answer is 503.

THE STORED COPY IS ONLY EVER DELETED HERE, never read, written or listed (`forgetting_from`, on the owner's word of 31
December 2026), and by a request that can say nothing of what it deletes (store.wipe_items), which is all this function's
role is given leave for. It is deleted by GitHub's number for the repository, which the delivery names, and for no other reason than
that delivery: it was taken away, or is no longer public and its record lets it be shown only while it is. Not for a person who
lost access, nor for a repository renamed, whose copy is not used (`of`).

THE ANSWER says nothing about why: 400 to whatever fails 1 or 2, always the same; 202 to everything GitHub signed,
kept or dropped; 503 when it could not be checked or kept just now. GitHub does not send a delivery again by itself:
one that is lost is made up for by the floor's own reading of GitHub, minutes later.

THE LOG has one line of fixed words for each delivery (WORDS), and one more for the feed: its kind, a fixed word and counts.
Where the feed is kept, GitHub's id for the delivery ends the feed's line of one that was kept, and the line of one answered
503, which GitHub shows as failed. Never anything else of the delivery or of whoever sent it.

THE SETTINGS, all of them needed; without them every delivery is answered 503:

    FACTORY_HOSTED                 the floor's address, as the floor has it
    FACTORY_STORE                  the floor's table, for the projects' records (read only)
    FACTORY_GITHUB_NEWS            dynamodb://TABLE: the table of marks, read and added to by name
    FACTORY_GITHUB_APP             the GitHub App's number
    FACTORY_GITHUB_INSTALLATIONS   the installations' numbers, with commas between. Set by whoever runs the floor, and by
                                   nothing else: not a request, a record, a delivery or a page
    FACTORY_GITHUB_SECRET_FROM     the NAME of the webhook's secret in AWS Secrets Manager. The value is read once, when a
                                   copy starts, and held in memory only. A second one is read from the same name with
                                   `-next` after it, when there is one: both are taken while the secret is being changed

AND FOR WHAT IS TAKEN AWAY:

    FACTORY_COPY                   dynamodb://TABLE: the stored copies, as the floor has it. Its role may delete there, and
                                   nothing else. Without it a copy stays until its own end

AND FOR THE READER (docs/READER.md), which is not started without it:

    FACTORY_READER                 the name of the floor's reader. It is started, for a project it is switched on for, when
                                   something happened there, and when it is taken away: it then deletes what it kept

AND FOR THE FEED, which is off without them:

    FACTORY_GITHUB_FEED            dynamodb://TABLE: the feed's own table. While it is given, what is taken away goes from it
    FACTORY_FEED                   `shadow`: deliveries are kept there. `off`, or anything else: none is
    FACTORY_FEED_INSTALLATIONS     the installations whose deliveries are kept: numbers, as above
    FACTORY_FEED_ACCOUNTS          the accounts whose repositories they are of: numbers, and the floor has the same list. Both lists must hold a delivery's
"""
from __future__ import annotations

import base64
import binascii
import concurrent.futures
import hashlib
import hmac
import json
import os
import re
import sys
import time

from . import app, news, on_lambda, secret, served, wake
from . import store as stores

PATH = "/api/v1/github/events"
LARGEST = 2_000_000              # bytes of a delivery's body
AGAIN_SECONDS = 15               # a copy that could not be made ready tries again no sooner than this
REPOSITORIES = 100               # repositories of one delivery whose records are looked for. Past these, one taken away has its mark whether it is served here or not
GUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
SIGNED = re.compile(r"sha256=([0-9a-f]{64})")
NAME = re.compile(r"[a-z_]{1,64}")
NUMBER = re.compile(r"[1-9][0-9]{0,18}")
UNDER_WAY = news.REMEMBERED + 1  # seconds after the marks are left that a floor may still write a copy: it goes by what it read of them until then
CUT = 30                         # repositories named as removed: with so many, or none, the list may not be all of them, and everything of that account goes
TIDY = 60                        # seconds between two runs of `tidy` on one copy
SECRET_LEAST = 32                # characters: a shorter secret is refused, not used

# What the App is subscribed to. Each says only that the floor may have changed, and only for the actions named (None: any).
EVENTS = {"pull_request": None, "pull_request_review": None, "issues": None, "issue_comment": None, "push": None, "status": None, "repository": None,
          "check_suite": ("completed",), "workflow_run": ("completed",)}
# What GitHub sends to every App without being asked: access to some repositories was given or taken away.
INSTALLED = {"installation": "repositories", "installation_repositories": "repositories_removed"}
MOVED = ("privatized", "transferred", "deleted")      # of `repository`: who may see it may have changed
GONE = {"repository": ("transferred", "deleted"), "installation": ("deleted", "suspend"), "installation_repositories": ("removed",)}      # it is no longer connected
# What GitHub's body of each of those holds. Its signature is of the body alone, and the header saying which event it is is not signed: a body
# of another kind holds the thing it is about ("issue", "comment", "release", ...), and is never taken for one of these (`gone`).
HOLDS = {"repository": {"repository", "changes"}, "installation": {"repositories", "requester", "account"}, "installation_repositories": {"repositories_added", "repositories_removed", "requester"}}
ANY = {"action", "installation", "sender", "organization", "enterprise"}

FORGOTTEN = "copies: removed"    # the log's words when stored copies were deleted, with how many repositories
WHOSE = "feed: a delivery took something away and does not say whose it was"
NOT_TIDY = "feed: what is left to remove was not removed just now"
KEPT, REFUSED, UNLISTED, STRANGER, NOT_APP, NO_USE, UNSERVED, AGAIN, NOT_READY, NOT_KEPT = WORDS = (
    "kept", "refused: not signed by GitHub, or not in its form", "dropped: not on the list", "unlisted installation created", "dropped: not this app's",
    "dropped: nothing the floor shows", "dropped: not a project served here", "dropped: it came before", "not ready", "could not be kept")


class NotReady(Exception):
    """A setting is missing or cannot be used. The message is safe to show: it names the setting, never its value."""


listed = served.numbers           # the installations' numbers. Anything that is not such a list whole is no list: empty, and so everything is dropped


def _number(found, key: str):
    value = found.get(key) if isinstance(found, dict) else None
    number = value.get("id") if isinstance(value, dict) else None
    return number if type(number) is int and number > 0 else None


def _at(found, *keys):
    """The words at the end of these keys, or None."""
    for key in keys:
        found = found.get(key) if isinstance(found, dict) else None
    return found if isinstance(found, str) else None


def _says_a_record(event: dict) -> bool:
    """Is this comment, or what it said before, one the factory reads? Its records begin with a hidden marker. Anybody
    may comment on a public repository: an ordinary comment changes nothing on the floor, and marks nothing."""
    comment, before = event.get("comment"), ((event.get("changes") or {}) if isinstance(event.get("changes"), dict) else {}).get("body")
    texts = (comment.get("body") if isinstance(comment, dict) else None, before.get("from") if isinstance(before, dict) else None)
    return any(isinstance(text, str) and "<!--" in text for text in texts)


class Door:
    """One copy's way of taking deliveries. `serving`: the projects' records (served.Listed), read only."""

    def __init__(self, secrets, installations, app: int, serving, store, say, clock=time.time, feeding=None, forget=None, sleep=None, wake=None):
        self.wake = wake or (lambda numbers: None)       # wake.Wake, where there is a reader
        self.feeding = feeding                           # feed.Taking, where there is a feed
        self.forget, self.sleep = forget, sleep or time.sleep          # `forget(numbers)`: delete repositories' stored copies. All there is here of that table
        self.tidied = 0.0                                # when this copy last did (`tidy`)
        self.secrets, self.installations, self.app = tuple(s.encode() for s in secrets), frozenset(installations), app
        self.serving, self.store, self.say, self.clock = serving, store, say, clock

    def signed(self, body: bytes, given: str) -> bool:
        found = SIGNED.fullmatch(given)
        if found is None:
            return False
        right = [hmac.compare_digest(hmac.new(key, body, hashlib.sha256).hexdigest(), found.group(1)) for key in self.secrets]      # (every one is compared, whichever is right)
        return any(right)

    def take(self, method: str, headers: dict, body: bytes) -> int:
        """One delivery: the status to answer it with. `headers`: names in small letters."""
        said, status = self._take(method, headers, body)
        self.say(said)
        return status

    def _take(self, method: str, headers: dict, body: bytes) -> tuple[str, int]:
        name, delivery, given = (headers.get(h) for h in ("x-github-event", "x-github-delivery", "x-hub-signature-256"))
        if method != "POST" or "origin" in headers or len(body) > LARGEST or not all(isinstance(h, str) for h in (name, delivery, given)) \
                or not NAME.fullmatch(name) or not GUID.fullmatch(delivery) or not self.signed(body, given):
            return REFUSED, 400
        try:
            event = json.loads(body)
        except (ValueError, RecursionError):
            event = None
        if _number(event, "installation") not in self.installations:
            return STRANGER if name == "installation" and isinstance(event, dict) and event.get("action") == "created" else UNLISTED, 202
        if headers.get("x-github-hook-installation-target-id") != str(self.app) or headers.get("x-github-hook-installation-target-type") != "integration":
            return NOT_APP, 202
        about, moved = self.about(name, event)
        # A comment that has no mark of the factory's now may have been one of its records until it was edited: only the feed
        # is told, which knows a record by its number. No reading is asked for by it.
        only = not about and self.feeding is not None and self.feeding.wants(event) and name == "issue_comment" and event.get("action") in ("edited", "deleted")
        if only:
            about = self.repositories([event.get("repository")])
        gone, account = self.gone(name, event), self.account(name, event)
        every = self.feeding is not None and gone is not None and (name == "installation" or name in INSTALLED and not 0 < len(gone) < CUT)      # everything of the account's, whatever is named
        gone = gone or []
        if not about and not gone and not every:
            return NO_USE, 202
        unwritten = None
        if self.feeding is not None and (gone or every):
            gone, unwritten = self.written(self.feeding, account, gone, every)
        try:
            found = [(number, next((entry for entry in map(self.serving.has, names) if served.matches(entry, number)), None)) for names, number in about]
            ids = [number for number, entry in found if entry is not None]
            looked = {number for _, number in about}
            rest = [number for number in gone if number not in looked]      # past REPOSITORIES
            if not ids and not rest:
                self.away(gone, account, self.feeding)                               # (a record already removed: nothing of it stays here all the same)
                self.wake(gone)
                if unwritten is not None:
                    raise unwritten
                return UNSERVED, 202
            # The feed keeps only what the record lets be shown, as the door does (served.serves_as): one that may be shown
            # only while it is public, and is not, has nothing here.
            hidden = [] if gone else [number for number, entry in found if entry is not None and not served.serves_as(entry, number, served.public(event.get("repository")))]
            now = self.clock()
            if news.came_before(self.store, delivery.lower()):
                return AGAIN, 202
            if self.feeding is not None and not gone and not hidden and name != "repository":
                self.feeding.take(name, event, ids[0], now, delivery)      # (before the marks: whoever sees those finds this)
            for number in ids if not only else ():
                news.leave(self.store, number, now, moved, self.numbers(name, event))
            if rest:                                                # before anything of theirs is deleted: a reading under way may write it again
                with concurrent.futures.ThreadPoolExecutor(8) as several:
                    list(several.map(lambda number: news.taken(self.store, number, now), rest))
            if hidden:                                              # (these after them: that who may see it has changed is said whatever becomes of this)
                if self.feeding is not None:
                    _, unwritten = self.written(self.feeding, account, hidden)
                self.away(hidden, account, self.feeding, UNDER_WAY if moved else 0)      # (no wait at each delivery of a private repository: the next takes what a reading wrote late)
            self.away(gone, account, self.feeding, UNDER_WAY)
            if unwritten is not None:
                raise unwritten
            news.done(self.store, delivery.lower(), now)      # last: a delivery cut short before here is taken whole when it is sent again
        except (stores.StoreError, served.Unavailable):
            return NOT_KEPT + (self.feeding.named(delivery) if self.feeding is not None and self.feeding.wants(event) else ""), 503
        self.wake([*(ids if not only else ()), *gone])   # (last: whatever becomes of it, the delivery was kept)
        self.tidy(self.feeding, now)
        return KEPT, 202

    def written(self, feeding, account, numbers: list, every: bool = False) -> tuple:
        """Write down that these are going (`every`: all the account has), in one write, before anything is deleted: what this run
        does not come to, a later one does (`tidy`). -> (these and all others that go, the error if it could not be written): what
        a delivery names goes all the same, and it is then not taken as having come."""
        if account is None:
            self.say(WHOSE)
        try:
            return list(dict.fromkeys([*numbers, *feeding.going(account, None if every else numbers, self.clock())])), None
        except stores.StoreError as e:
            return numbers, e

    def tidy(self, feeding, now: float) -> None:
        """After a delivery that was kept, once a minute at most: delete some of what is still here and should not be, because a
        delivery that said so was cut off, named only some, or never came (removal.due). A failure is the next run's to mend."""
        if feeding is None or 0 <= now - self.tidied < TIDY:
            return
        self.tidied = now

        def is_served(project, number):
            return served.matches(self.serving.has(project), number)
        try:
            found = feeding.due(is_served, now)
            if found is not None:
                self.away(found[1], found[0], feeding)
        except (stores.StoreError, served.Unavailable):
            self.say(NOT_TIDY)

    def away(self, gone: list, account, feeding, wait: float = 0) -> None:
        """Delete all that is kept of these repositories, which were taken away: the feed's, and the stored copy. Both are
        tried whatever becomes of the other; it raises when any could not be. `wait`: a floor's
        reading under way may write the copy until then, and nobody is shown it meanwhile (the marks)."""
        def copies():
            self.sleep(wait)
            self.forget(gone)
            self.say(f"{FORGOTTEN} ({len(gone)} repositories)")
        if not gone:
            return
        if feeding is not None:
            feeding.drop(gone, copies if self.forget is not None else None)
            feeding.went(account, gone, self.clock())      # last: until then they are written down as still to go
        elif self.forget is not None:
            copies()

    @staticmethod
    def gone(name: str, event: dict) -> list | None:
        """GitHub's numbers for the repositories this delivery says were taken away: every one it names, however many (its
        size is the bound), and whatever is served. None for any other delivery, and for a body of another kind (`HOLDS`)."""
        action = event.get("action")
        if action not in GONE.get(name, ()) or "starred_at" in event or any(isinstance(event[k], (dict, list)) for k in set(event) - ANY - HOLDS[name]):
            return None
        given = event.get(INSTALLED[name]) if name in INSTALLED else [event.get("repository")]
        return list(dict.fromkeys(r["id"] for r in given if isinstance(r, dict) and type(r.get("id")) is int and r["id"] > 0)) if isinstance(given, list) else []

    @staticmethod
    def account(name: str, event: dict) -> int | None:
        """GitHub's number for the account that had what this delivery takes away; None when it does not say. An event of one
        repository says only the installation's own number, so there it is by the repository's owner: of one that was
        transferred, the owner before."""
        if name in INSTALLED:
            return _number(event["installation"], "account")
        if event.get("action") != "transferred":
            return _number(event.get("repository"), "owner")
        before = event.get("changes")
        for step in ("owner", "from"):
            before = before.get(step) if isinstance(before, dict) else None
        return _number(before, "user") or _number(before, "organization")

    @staticmethod
    def about(name: str, event: dict) -> tuple[list, bool]:
        """([(the names the project may have here, GitHub's number for it)] this delivery may have changed, whether who
        may see them may have changed). Nothing else is taken from it. More than one name, because a repository that
        was renamed or moved comes under its new one, and the floor's record is under the old."""
        action, before = event.get("action"), []
        if name in INSTALLED:
            given = event.get(INSTALLED[name])
            found, moved = given[:REPOSITORIES] if isinstance(given, list) and action in ("deleted", "suspend", "removed") else [], True
            before = [(_at(event, "installation", "account", "login"), None)]      # a repository moved away is removed from the installation of the account it was in
        elif name in EVENTS and (EVENTS[name] is None or action in EVENTS[name]) and (name != "issue_comment" or _says_a_record(event)):
            found, moved = [event.get("repository")], name == "repository" and action in MOVED
            if name == "repository" and action == "renamed":
                before = [(None, _at(event, "changes", "repository", "name", "from"))]
            elif name == "repository" and action == "transferred":      # from a person, or from an organisation
                before = [(_at(event, "changes", "owner", "from", whose, "login"), None) for whose in ("user", "organization")]
        else:
            return [], False
        return Door.repositories(found, before), moved

    @staticmethod
    def repositories(found: list, before=()) -> list:
        """[(the names it may have here, its number)] of these. `before`: (the owner, the name) it may have had."""
        about = []
        for r in found:
            if isinstance(r, dict) and type(r.get("id")) is int and isinstance(r.get("full_name"), str):
                owner, _, called = r["full_name"].partition("/")
                about.append(([r["full_name"], *(f"{was_owner or owner}/{was_called or called}" for was_owner, was_called in before if was_owner or was_called)], r["id"]))
        return about

    @staticmethod
    def numbers(name: str, event: dict) -> dict:
        """What this delivery was about, by number and by nothing else (news.numbers_of): {} when it cannot be said so, and
        then only that it came is marked. A push to the main branch is such a one: it may make any open change clash."""
        def of(thing, key):
            found = event.get(thing)
            return found.get(key) if isinstance(found, dict) else None
        if name in ("pull_request", "pull_request_review"):
            about = {"changes": [of("pull_request", "number")]}
        elif name in ("issues", "issue_comment"):
            about = {"changes": [of("issue", "number")]}
        elif name == "status":
            about = {"commits": [event.get("sha")]}
        elif name == "check_suite":
            about = {"commits": [of("check_suite", "head_sha")]}
        elif name == "workflow_run":
            about = {"commits": [of("workflow_run", "head_sha")], "runs": [of("workflow_run", "id")]}
        elif name == "push" and isinstance(of("repository", "default_branch"), str) and event.get("ref") != "refs/heads/" + of("repository", "default_branch"):
            about = {"commits": [event.get("after")]}
        else:
            return {}
        return news.numbers_of(about)


def secrets_from(named: str, environ, fetch=secret.fetch) -> list[str]:
    """The webhook's secret, and the next one when there is one. Read once, for as long as this copy lives."""
    found = [fetch(named, environ)]
    try:
        found.append(fetch(named + "-next", environ))
    except secret.Refused:                               # there is none (or it may not be read): only one is taken
        pass
    if any(len(one) < SECRET_LEAST for one in found):
        raise NotReady("the webhook's secret is too short to be one")
    return found


def door_from(environ=os.environ, say=print, clock=time.time, fetch=secret.fetch, named=stores.named) -> tuple[Door, str]:
    """(the Door these settings make, the floor's own name). NotReady, in words that hold no value, when they make none."""
    lacking = [name for name in ("FACTORY_HOSTED", "FACTORY_STORE", "FACTORY_GITHUB_NEWS", "FACTORY_GITHUB_APP", "FACTORY_GITHUB_SECRET_FROM") if not environ.get(name)]
    if lacking:
        raise NotReady(f"it has not been given {', '.join(lacking)}")
    if not NUMBER.fullmatch(environ["FACTORY_GITHUB_APP"]):
        raise NotReady("FACTORY_GITHUB_APP is not a GitHub App's number")
    try:
        host = app.Site(environ["FACTORY_HOSTED"]).host
        records, marks = (named(environ[name], environ, space=host) for name in ("FACTORY_STORE", "FACTORY_GITHUB_NEWS"))
        secrets = secrets_from(environ["FACTORY_GITHUB_SECRET_FROM"], environ, fetch)
        feeding, forget = feeding_from(environ, say, named, host), forgetting_from(environ, named, host)
    except (ValueError, secret.SecretError) as e:
        raise NotReady(type(e).__name__) from None
    return Door(secrets, listed(environ.get("FACTORY_GITHUB_INSTALLATIONS")), int(environ["FACTORY_GITHUB_APP"]), served.Listed(records, say=lambda text: say("a project's record cannot be used")), marks, say, clock, feeding, forget, wake=wake.made(environ, marks, say)), host


def feeding_from(environ, say, named, host: str):
    """The feed's side of the Door (feed.Taking), or None where no table is given for it. ValueError for one that is not a table.
    Without both lists, or for any word but `shadow`, nothing is kept there, and what is taken away still goes from it."""
    if not environ.get("FACTORY_GITHUB_FEED"):
        if environ.get("FACTORY_FEED", "off") != "off":
            say("feed: off: it has not been given FACTORY_GITHUB_FEED")
        return None
    from . import feed                                   # (loaded only by a function that was given a table for it)
    installations, accounts, mode = listed(environ.get("FACTORY_FEED_INSTALLATIONS")), listed(environ.get("FACTORY_FEED_ACCOUNTS")), environ.get("FACTORY_FEED", feed.OFF)
    if mode != feed.OFF and (mode != feed.SHADOW or not installations or not accounts):
        say("feed: off: " + ("FACTORY_FEED is neither off nor shadow" if mode != feed.SHADOW else "FACTORY_FEED_INSTALLATIONS and FACTORY_FEED_ACCOUNTS must both be lists of numbers"))
        mode = feed.OFF
    return feed.Taking(named(environ["FACTORY_GITHUB_FEED"], environ, space=host), installations, accounts, say, mode == feed.SHADOW)


def forgetting_from(environ, named, host: str):
    """What deletes repositories' stored copies, by their numbers; None where no table is given. The table itself goes no further than
    here, so that nothing else in this function can reach it (tests/test_copied.py). ValueError for one that is not a table."""
    if not environ.get("FACTORY_COPY"):
        return None
    from . import copied                                 # (loaded only by a function that was given a table for it)
    table = named(environ["FACTORY_COPY"], environ, space=host)
    return lambda numbers: copied.wipe(table, numbers)


class Copy:
    """One copy of the function: made ready at its first event, then handed one event at a time."""

    def __init__(self, make=door_from, clock=time.time, say=None):
        self.say = say or (lambda text: print("github-events: " + text, file=sys.stderr, flush=True))
        self.make, self.clock, self.door, self.host, self.tried = make, clock, None, None, None

    def ready(self) -> bool:
        now = self.clock()
        if self.door is None and (self.tried is None or not 0 <= now - self.tried < AGAIN_SECONDS):
            self.tried = now
            try:
                self.door, self.host = self.make(say=self.say)
            except NotReady as e:
                self.say(f"{NOT_READY}: {e}")
            except Exception as e:  # noqa: BLE001  nothing of it is repeated
                self.say(f"{NOT_READY}: {type(e).__name__}")
        return self.door is not None

    def __call__(self, event, context=None) -> dict:
        if not on_lambda.is_request(event) or event["rawPath"] != PATH:
            return answer(404)
        if not self.ready():
            return answer(503)
        domain = event["requestContext"].get("domainName")
        if not isinstance(domain, str) or domain.lower() != self.host.lower():
            return answer(404)
        sent, body = event.get("headers"), event.get("body")
        headers = {k.lower(): v for k, v in sent.items() if isinstance(k, str)} if isinstance(sent, dict) else {}
        try:
            body = b"" if body is None else base64.b64decode(body, validate=True) if event.get("isBase64Encoded") else body.encode("utf-8")
        except (binascii.Error, ValueError, AttributeError, TypeError):
            body = b""                                   # (no signature is right for it, so it is refused with the rest)
        return answer(self.door.take(event["requestContext"]["http"]["method"], headers, body))


def answer(status: int) -> dict:
    """The same few bytes for one status, whatever the reason."""
    return {"statusCode": status, "headers": {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
            "cookies": [], "body": json.dumps({"taken": status == 202}), "isBase64Encoded": False}


_copy = None


def handler(event, context=None) -> dict:
    global _copy
    if _copy is None:
        _copy = Copy()
    return _copy(event, context)
