"""Where GitHub's deliveries arrive: a small AWS Lambda function of its own, beside a hosted floor's.

    handler(event, context)          name it as the function's handler: factory.github_events.handler

GitHub sends a delivery to one address of a GitHub App for everything that happens where the App is installed. This
function checks that a delivery is GitHub's and is for a project this floor serves, and leaves a mark (news.py) that
something happened there, with the number of the change, commit or run it was about. It keeps nothing else of the
delivery, asks GitHub nothing, and answers at once. It is the
floor's one public address with no sign-in, so it can do little: read one secret, look up a project's record, and add
to one table. The floor's own function has no such address.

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

THE ANSWER says nothing about why: 400 to whatever fails 1 or 2, always the same; 202 to everything GitHub signed,
kept or dropped; 503 when it could not be checked or kept just now. GitHub does not send a delivery again by itself:
one that is lost is made up for by the floor's own reading of GitHub, minutes later.

THE LOG has one line of fixed words for each delivery (WORDS), and never anything of the delivery or of whoever sent it.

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
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import sys
import time

from . import app, news, on_lambda, secret, served
from . import store as stores

PATH = "/api/v1/github/events"
LARGEST = 2_000_000              # bytes of a delivery's body
AGAIN_SECONDS = 15               # a copy that could not be made ready tries again no sooner than this
REPOSITORIES = 100               # repositories one delivery about an installation may mark: past these the floor's own five minutes hold
GUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
SIGNED = re.compile(r"sha256=([0-9a-f]{64})")
NAME = re.compile(r"[a-z_]{1,64}")
NUMBER = re.compile(r"[1-9][0-9]{0,18}")
SECRET_LEAST = 32                # characters: a shorter secret is refused, not used

# What the App is subscribed to. Each says only that the floor may have changed, and only for the actions named (None: any).
EVENTS = {"pull_request": None, "pull_request_review": None, "issues": None, "issue_comment": None, "push": None, "status": None, "repository": None,
          "check_suite": ("completed",), "workflow_run": ("completed",)}
# What GitHub sends to every App without being asked: access to some repositories was given or taken away.
INSTALLED = {"installation": "repositories", "installation_repositories": "repositories_removed"}
MOVED = ("privatized", "transferred", "deleted")      # of `repository`: who may see it may have changed

KEPT, REFUSED, UNLISTED, STRANGER, NOT_APP, NO_USE, UNSERVED, AGAIN, NOT_READY, NOT_KEPT = WORDS = (
    "kept", "refused: not signed by GitHub, or not in its form", "dropped: not on the list", "unlisted installation created", "dropped: not this app's",
    "dropped: nothing the floor shows", "dropped: not a project served here", "dropped: it came before", "not ready", "could not be kept")


class NotReady(Exception):
    """A setting is missing or cannot be used. The message is safe to show: it names the setting, never its value."""


def listed(text) -> frozenset:
    """The installations' numbers. Anything that is not such a list whole is no list: empty, and so everything is dropped."""
    parts = [p.strip() for p in str(text or "").split(",")]
    return frozenset(int(p) for p in parts) if all(NUMBER.fullmatch(p) for p in parts) else frozenset()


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

    def __init__(self, secrets, installations, app: int, serving, store, say, clock=time.time):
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
        if not about:
            return NO_USE, 202
        try:
            ids = [number for names, number in about if any(self.serves(name, number) for name in names)]
            if not ids:
                return UNSERVED, 202
            now = self.clock()
            if news.came_before(self.store, delivery.lower()):
                return AGAIN, 202
            for number in ids:
                news.leave(self.store, number, now, moved, self.numbers(name, event))
            news.done(self.store, delivery.lower(), now)      # last: a delivery cut short before here is taken whole when it is sent again
        except (stores.StoreError, served.Unavailable):
            return NOT_KEPT, 503
        return KEPT, 202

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
        about = []
        for r in found:
            if isinstance(r, dict) and type(r.get("id")) is int and isinstance(r.get("full_name"), str):
                owner, _, called = r["full_name"].partition("/")
                about.append(([r["full_name"], *(f"{was_owner or owner}/{was_called or called}" for was_owner, was_called in before if was_owner or was_called)], r["id"]))
        return about, moved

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

    def serves(self, project: str, number: int) -> bool:
        entry = self.serving.has(project)
        return entry is not None and entry.repo == number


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
    except (ValueError, secret.SecretError) as e:
        raise NotReady(type(e).__name__) from None
    return Door(secrets, listed(environ.get("FACTORY_GITHUB_INSTALLATIONS")), int(environ["FACTORY_GITHUB_APP"]), served.Listed(records, say=lambda text: say("a project's record cannot be used")), marks, say, clock), host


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
