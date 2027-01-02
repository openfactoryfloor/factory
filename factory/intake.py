"""The request door: one route by which another program files a request into a hopper (docs/REQUESTS.md).

    POST /api/v1/projects/OWNER/REPO/requests        {"hopper", "title", "body", "from", "id"}
    Authorization: Bearer off_intake_...

    .venv/bin/python -m factory.intake key new    --project OWNER/REPO --label zapier-form   # prints the key, once
    .venv/bin/python -m factory.intake key list   --project OWNER/REPO                       # labels and dates, never a key
    .venv/bin/python -m factory.intake key revoke --project OWNER/REPO --label zapier-form   # at once

Off unless the app was started with --intake, on a server on a person's own machine, which opens the issue with the
GitHub access it already runs with and nothing else. A hosted floor answers a fixed 409: there is no person's
access for such a call, and the hosted service's way (a short-lived token made for the one call) is not built.

THE KEY. `off_intake_` and 43 URL-safe characters: 256 random bits. The prefix is there so that secret scanners can
recognise one. It belongs to one project and does this one thing; it is not a GitHub token. It is printed once,
when made, and kept only as the SHA-256 of the whole key: a key of 256 random bits cannot be guessed, so a slow
hash, which protects passwords people choose, adds nothing. Keys are read afresh on every request, so a revoked
key is refused at once. Kept with keep.py, as everything else is: the cache directory, or the place --keep names.

THIS DOOR IS NOT THE DECIDING ROUTES' DOOR. Those take a POST only from the app's own page (Host, Origin and the
X-Factory header) and act as the signed-in person. This route is for another program: it takes the key and
nothing else, ignores cookies (a signed-in person's session never files a request), and sends no permission to
other origins (no CORS headers; the server answers no OPTIONS request), so a page on another website cannot use anybody's session.

WHAT IT CAN DO: open one issue, carrying the hopper's label and the door's mark (hoppers.DOOR) as the first line of
its body. An issue with that mark never starts work by itself: it waits for a person's go-ahead. Nothing here can
merge, release, give a go-ahead or change a rule.

THE CHECKS, IN ORDER, so that a caller without a valid key learns nothing about which projects or hoppers exist:
    1. the door is open here (a hosted floor: 409)
    2. the body's size, before it is read (413)
    3. the key: one of this project's (401, identical for a wrong key, another project's key, an unknown project and
       a malformed header; past FLOOD refusals a minute, 429)
    4. the key's allowances, PER_HOUR an hour (checked before the body is read, so that a key past it has nothing read,
       and again under the lock) and its own per_day a day, where it has one (429, with Retry-After); written down before the body is
       read, or nothing is opened (503): an allowance that cannot be written down would not hold
    5. what was sent (400). (The body itself is read after 4, outside the door's one-at-a-time lock, so that a slow
       sender with a key holds up nobody else; it is at most LARGEST bytes, as it said before anything was read.)
    6. asked before, by the same key with the same id: the issue opened then (200)
    7. the hopper (404), as many requests in operation as the project may have (429), the project archived (409), the
       factory file (409)
    8. the issue (201); GitHub refused (502); not known whether it was opened (504)

NEVER WRITTEN anywhere: a key, or a request's body. The history gets a step with the source's name and the issue's
number (`requested`).
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import functools
import hashlib
import hmac
import json
import os
import re
import pathlib
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse

from . import config, hoppers, keep, kept, leftovers, release

PREFIX = "off_intake_"
KEY = re.compile(r"off_intake_[A-Za-z0-9_-]{43}")
BEARER = re.compile(r"Bearer (off_intake_[A-Za-z0-9_-]{43})")
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")
SOURCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}")
REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{1,100}")
HOPPER_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
ROUTE = re.compile(r"/api/v1/projects/(?P<project>[^/]+/[^/]+)/requests/?")
JOB = re.compile(r"/api/v1/projects/(?P<project>[^/]+/[^/]+)/requests/(?P<number>[1-9][0-9]{0,8})(?P<cancel>/cancel)?/?")
SAID_MOST = 10_000                # requests remembered as said "Cancelled" on, at most (the newest)
LIMIT_SECONDS = 60                # how long one reading of the builder's limits answers every ask (_builder_limit)
ASKS_PER_HOUR = 120              # times one key may ask about, or cancel, its requests in an hour
BUILDER_WORKFLOW = "factory-builder.yml"     # the builder starter's file name, whose runs are named by item (run-name)
KEYS = "intake-keys.json"
STATE = "intake-state.json"
LARGEST = 512 * 1024             # bytes of a request's body, refused before it is read: room for BODY characters at their largest
                                 # (an emoji sent as JSON's two escapes is 12 bytes)
TITLE = 200                      # characters of a title, on one line
BODY = 40_000                    # characters of a body (a brief); one that would not fit whole once quoted is refused too
LINE = 280                       # characters of a line in one quoted row, as the guide counts them: a longer line takes more rows
ROWS = 1000                      # rows quoted at most
WHOLE = 60_000                   # characters of the whole issue body at most: GitHub takes 65,536, so the mark is never cut off
PER_HOUR = 30                    # requests one key may make in an hour
KINDS = ("ordinary", "agent", "own")     # what a key may do; a key whose record says anything else is ordinary
PERSON = "person"                         # the kind line of a request sent from the Request page by a person (Page); never a key's kind
MADE_KINDS = KINDS                        # the kinds a key can be made with
PERSON_MERGES_DEFAULT = True              # a new key's built changes wait for a person to merge, unless it is made --merges-by-itself
BUILDER_START = "factory-builder.yml"    # the builder starter's file: started at once for an owner's brief (docs/REQUESTS.md)
PER_DAY = 10                     # what a key's own number of requests a day is read as where it is there but damaged. A key has none unless made with one
PER_DAY_MOST = 100
IN_OPERATION, IN_OPERATION_MOST = 5, 50      # requests a project may have in operation at once (Door._in_operation), unless its admin says another number; and the most they may say
BUILDS_MOST = 20                 # the most builds a key may allow a request; without a number of its own, bin.sent_back
FLOOD = 60                       # refused keys in a minute, after which a refusal is a 429 (only so that nothing is flooded)
DUMMY = hashlib.sha256(b"not a key").hexdigest()
KEPT_DAYS = 90                   # an id is remembered this long; a key's ids go when it is revoked
CUT = hoppers.DOOR_CUT            # the door's hidden line where it had to cut a request (the builder reads it too)
ROW_MOST = 300                   # characters inside one quoted row, after the quoting's own breaks

HOSTED = (409, {"error": "Requests cannot be filed on a hosted floor yet: it has no access of its own to open them with."})
OFF = (409, {"error": "This server only looks: it was not started to take requests (--intake)."})
BAD_KEY = (401, {"error": "This key is not one this project accepts."})
TOO_LARGE = (413, {"error": "The request is too large, or does not say its size."})
SLOW = (408, {"error": "The request's body did not all arrive in time, so nothing was opened. Send it again."})
FLOODED = (429, {"error": "Too many refused requests. Try again in a minute."})
NO_HOPPER = (404, {"error": "No such hopper."})
ARCHIVED = (409, {"error": "The project is archived on GitHub: it takes no requests."})
UNUSABLE = (409, {"error": "The project's factory file cannot be read just now, so nothing was opened."})
UNMARKED = (502, {"error": "GitHub did not keep the request's mark, so the issue was closed and nothing waits. Nothing more was opened."})
REFUSED = (502, {"error": "GitHub refused to open the issue, so nothing was opened."})
NOT_KNOWN = (504, {"error": "GitHub did not answer in time: it is not known whether the issue was opened. Look on GitHub before asking again."})
ALLOWANCE = {"error": "This key has made its allowance of requests for the hour. Try again later."}
PER_DAY_ALLOWANCE = {"error": "This key has made its allowance of requests for the day. Try again later."}
AS_MANY = "This project has {there} requests in operation, which is as many as it may have. Dealing with one frees a place: merge it, cancel it or send it to the bin."
FOR_A_PERSON = "This project has {there} requests in operation. The last place is kept for a person, so an agent can add no more. Dealing with one frees a place: merge it, cancel it or send it to the bin."
UNCOUNTED = (503, {"error": "How many requests are in operation could not be read just now, so nothing was opened. Try again shortly."})
UNSAVED = (503, {"error": "The request door cannot read or write down what it keeps just now, so it opened nothing. Try again shortly."})
ASK_ALLOWANCE = {"error": "This key has asked about its requests as often as it may this hour. Try again later."}
GONE = (409, {"error": "That request's issue is no longer the one the door opened, so nothing is said or done about it."})
UNREADABLE = (504, {"error": "GitHub could not be read just now, so nothing is said or done. Ask again later."})
NO_ACCOUNT = (504, {"error": "The server's own GitHub account could not be read just now, so it is not known whether that issue is the door's: nothing is said or done. Ask again later."})
DONE = (409, {"error": "That request is done already: there is nothing to cancel."})
NOT_YOURS_NOW = (409, {"error": "A pull request has been opened for that request, so only the owner's key, or a person on GitHub, can cancel it now."})


class IntakeError(Exception):
    """A key could not be made, listed or revoked. The message is safe to show."""


# ── keys ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def hashed(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def place_for(project: str, where: str | None = None, environ=os.environ):
    """Where a project's keys and the door's memory are kept: the place --keep names, or this machine's cache."""
    return keep.under(keep.keeper(where, environ) if where else keep.Files(kept.cache_dir(environ)), project)


def read_state(place) -> dict | None:
    """What the door remembers (STATE), read strictly: {} when there is none yet (a first run), None when it is there
    but cannot be read or understood. Then nothing is checked, counted or saved: read as empty, the allowances
    would start again from nothing, and the next save would write over what was kept."""
    try:
        text = place.load(STATE)
    except (keep.KeepError, OSError):
        return None
    if not text:
        return {} if text is None else None
    try:
        held = json.loads(text)
    except ValueError:
        return None
    return held if isinstance(held, dict) else None


def read_json(place, name: str) -> dict:
    try:
        text = place.load(name)
    except keep.KeepError:
        return {}
    try:
        held = json.loads(text) if text else {}
    except ValueError:
        return {}
    return held if isinstance(held, dict) else {}


def stored(place) -> list[dict]:
    """The key records as they are kept, each one a key at all (a hash and a label), and not otherwise read: what
    making or revoking a key writes back, so that nobody's record is changed by somebody else's key."""
    found = read_json(place, KEYS).get("keys")
    return [k for k in found if isinstance(k, dict) and isinstance(k.get("hash"), str) and re.fullmatch(r"[0-9a-f]{64}", k["hash"])
            and isinstance(k.get("label"), str)] if isinstance(found, list) else []


def keys_of(place) -> list[dict]:
    """The project's live keys: [{"label", "hash", "made", "kind", "per_day", "builds", "person_merges"}]. A record that is tampered
    with or half written falls to the least a key may do: its kind is "own" or "agent" only when it is exactly that
    word, and ordinary otherwise; its limits are whole numbers in range, and otherwise the defaults (never none).
    The one exception: a record with no "per_day" at all was made without one, and has the hour's allowance only
    (per_day None)."""
    return [settled(k) for k in stored(place)]


def settled(record: dict) -> dict:
    """One key's record as it is used: the kind and the limits read strictly, as keys_of says."""
    kind = record.get("kind") if record.get("kind") in KINDS else "ordinary"
    per_day = record.get("per_day")
    builds = record.get("builds")
    # A key made without a day's allowance has no "per_day" at all: the hour's allowance only. One whose "per_day" is there but damaged falls to the default.
    # Merging: a person merges a change built from its requests unless the record says exactly false. Missing, or
    # anything but true or false: a person merges (the safe way, whatever went wrong with the record).
    return {**record, "kind": kind, "person_merges": record.get("person_merges") is not False,
            "per_day": None if "per_day" not in record else per_day if type(per_day) is int and 1 <= per_day <= PER_DAY_MOST else PER_DAY,
            "builds": builds if type(builds) is int and 1 <= builds <= BUILDS_MOST else None}


def new_key(place, label: str, now: datetime.datetime | None = None, kind: str = "ordinary", per_day: int | None = None,
            builds: int | None = None, person_merges: bool = PERSON_MERGES_DEFAULT) -> str:
    """Make a key, keep its hash, and give the key back: the only time it is ever seen. `kind`, `per_day` and
    `builds` are set here, by the person making it, and nowhere else: nothing the door is sent can change them."""
    if not LABEL.fullmatch(label or ""):
        raise IntakeError("A key's label is letters, digits, `.`, `_` and `-`, 40 at most, such as zapier-form.")
    if kind not in MADE_KINDS:
        raise IntakeError("A key is ordinary (a program's), agent (an agent's) or own (the owner's: its requests are given the go-ahead).")
    if type(person_merges) is not bool:
        raise IntakeError("Whether a person merges what is built from a key's requests is yes or no.")
    if per_day is not None and not (type(per_day) is int and 1 <= per_day <= PER_DAY_MOST):
        raise IntakeError(f"--per-day is a whole number from 1 to {PER_DAY_MOST}.")
    if builds is not None and not (type(builds) is int and 1 <= builds <= BUILDS_MOST):
        raise IntakeError(f"--builds is a whole number from 1 to {BUILDS_MOST}.")
    keys = keys_of(place)
    if any(k["label"] == label for k in keys):
        raise IntakeError(f"There is already a key labelled {label}. Revoke it first, or choose another label.")
    key = PREFIX + secrets.token_urlsafe(32)
    while not KEY.fullmatch(key):                    # token_urlsafe(32) is 43 characters; made again in the rare other case
        key = PREFIX + secrets.token_urlsafe(32)
    made = (now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    record = {"label": label, "hash": hashed(key), "made": made, "kind": kind, **({"per_day": per_day} if per_day is not None else {}),
              "person_merges": person_merges,
              **({"builds": builds} if builds is not None else {})}
    place.save(KEYS, json.dumps({"keys": [*stored(place), record]}))      # the others as they were kept, not as read
    return key


def revoke(place, label: str) -> bool:
    keys = stored(place)                             # written back as they were kept, not as read
    left = [k for k in keys if k["label"] != label]
    if len(left) == len(keys):
        return False
    place.save(KEYS, json.dumps({"keys": left}))
    return True


# ── the request's words ────────────────────────────────────────────────────────────────────────────────────────────
BREAK = "\u200b"                  # the quoting's own hidden break: after every @ and #, and inside every "<!--"


def kept_chars(line: str) -> str:
    """A line as the door keeps it: control and right-to-left characters, and the quoting's own break character,
    dropped; everything else, spaces and tabs included, as it was."""
    return "".join(ch for ch in line if (ch.isprintable() or ch == "\t") and ch != BREAK)


def broken(line: str) -> list[str]:
    """One kept line as the pieces the quoting writes, one for each of its characters: a backtick becomes an
    apostrophe (so that no row can close its code span); @ and # carry a hidden break after them (no mention, no
    issue link); and every "<!--" a hidden break inside it (no mark, no comment). Nothing else is changed: spaces,
    indentation and tabs are kept."""
    out = []
    for i, ch in enumerate(line):
        if ch == "`":
            out.append("'")
        elif ch in "@#":
            out.append(ch + BREAK)
        elif ch == "<" and line[i + 1:i + 4] == "!--":
            out.append("<" + BREAK)
        else:
            out.append(ch)
    return out


def quoted(text: str) -> list[str]:
    """Somebody's body as quoted rows, each one a Markdown code span: nothing in it is acted on. No row can close the
    quote, open a fence, an HTML comment or a mark, mention anybody or link an issue. A line longer than one row
    takes as many rows as it needs, each at most ROW_MOST characters inside, never splitting one character's
    quoting; nothing is dropped but what `kept_chars` drops. More than ROWS rows: the first ROWS, and the door's hidden
    cut line, so that the builder never builds it (the door refuses such a request before this: `whole`)."""
    rows = []
    for line in str(text).splitlines():
        line = kept_chars(line)
        if not line.strip():
            rows.append(">")
            continue
        row = ""
        for piece in broken(line):
            if len(row) + len(piece) > ROW_MOST:
                rows.append("> `" + row + "`")
                row = ""
            row += piece
        rows.append("> `" + row + "`")
    if len(rows) > ROWS:
        return rows[:ROWS] + [CUT, f"> `(the rest was cut: a request shows at most {ROWS} rows)`"]
    return rows


def carried(rows: list[str]) -> tuple[str, int]:
    """What quoted rows carry, read back: (every character of the non-empty rows in order, with the quoting's own
    breaks taken out, the number of empty rows)."""
    text, empty = [], 0
    for row in rows:
        if row == ">":
            empty += 1
        elif row.startswith("> `") and row.endswith("`") and len(row) >= 4:
            text.append(row[3:-1].replace(BREAK, ""))
    return "".join(text), empty


def request_token(key_hash: str, request_id: str) -> str:
    """A token for one request (one key, one id), written hidden in its issue, so that a try cut off before it was
    told the issue's number can find it. Made from the key's hash, not the key; it cannot be turned back into either."""
    return hashlib.sha256(f"factory-request\x1f{key_hash}\x1f{request_id}".encode()).hexdigest()[:32]


def token_line(token: str) -> str:
    return f"<!-- factory-request {token} -->"


def post_once(gh, path: str, body: dict, method: str = "POST") -> bytes:
    """One request to GitHub, never repeated: the client's usual retries could open a second issue when an answer
    is lost. (A client without a way to ask once is asked its usual way.)"""
    once = getattr(gh, "request_once", None)
    return once(method, path, body) if once else gh._request(method, path, body)


def requester_key(key_hash: str) -> str:
    """K: which key filed a request, as the door writes it in the head block (hoppers.KEY_LINE). Sixteen hex
    characters of a hash of the key's hash: it cannot be turned back into the key, but anyone who can read the issues
    can tell that two requests came from the same key."""
    return hashlib.sha256(("requester:" + key_hash).encode()).hexdigest()[:16]


def issue_body(source: str, body: str, token: str = "", builds: int | None = None, kind: str | None = None,
               person_merges: bool | None = None, key: str | None = None, sentence: str | None = None) -> str:
    """The door's mark, exactly hoppers.DOOR, first; then the request's token and, when the key that filed it has
    a number of builds of its own, that number (hoppers.builds_line); where it came from and whose words they are; then their words,
    as many rows as fit in WHOLE characters (a row that would not fit, and every row after it, is left out, and
    that is said)."""
    # The head block, in this order and nothing else: the mark, the token, the kind of key, the builds it allows, and
    # who merges what is built from it (hoppers.merges_itself reads that last line; nothing in it is ever trusted to
    # start work).
    lines = [hoppers.DOOR, *([token_line(token)] if token else []), *([hoppers.KIND_LINE.format(kind=kind)] if kind in (*KINDS, PERSON) else []),
             *([hoppers.builds_line(builds)] if builds else []),
             *([hoppers.MERGES_PERSON if person_merges else hoppers.MERGES_ITSELF] if person_merges is not None else []),
             *([hoppers.KEY_LINE.format(key=key)] if key else []),
             sentence or f"This request came in through the request door from `{source}`. What follows is their words, not the project's.", ""]
    size = sum(len(line) + 1 for line in lines)
    rows = quoted(body) if body.strip() else ["> `(nothing more was said)`"]
    for n, row in enumerate(rows):
        if size + len(row) + 1 > WHOLE - 80:
            lines += [CUT, "> `(the rest was too long to show here)`"]
            break
        lines.append(row)
        size += len(row) + 1
    return "\n".join(lines) + "\n"


def whole(body: str) -> bool:
    """Would this body be quoted whole? Judged on what the issue's rows actually carry, read back (`carried`): every
    kept character of every line present, in order, with a backtick shown as an apostrophe, and one empty row for
    each line of nothing but spaces. A brief is refused rather than filed short: the builder never builds half."""
    text = issue_body("x" * 40, body, "0" * 32, BUILDS_MOST, "ordinary", True, "0" * 16)      # with the fullest head block the door writes
    if CUT in text:
        return False
    rows = text.split("\n\n", 1)[1].split("\n") if "\n\n" in text else []
    got_text, got_empty = carried([r for r in rows if r])
    lines = [kept_chars(line) for line in str(body).splitlines()]
    want_text = "".join(line.replace("`", "'") for line in lines if line.strip())
    want_empty = sum(1 for line in lines if not line.strip())
    return got_text == want_text and got_empty == want_empty


def issue_title(title: str) -> str:
    return release.one(title)[:TITLE] or "A request"


def well_formed(sent) -> tuple[dict | None, str]:
    """(what was asked, or None, why not)."""
    if not isinstance(sent, dict):
        return None, "The request must be a JSON object."
    for name in ("hopper", "title", "body", "from", "id"):
        if not isinstance(sent.get(name, "" if name == "body" else None), str):
            return None, f"`{name}` must be text."
    if not HOPPER_ID.fullmatch(sent["hopper"]):
        return None, NO_HOPPER[1]["error"]
    title = " ".join(sent["title"].split())
    if not title or len(title) > TITLE:
        return None, f"`title` is one line of 1 to {TITLE} characters."
    body = sent.get("body", "")
    if len(body) > BODY:
        return None, f"A brief is {BODY:,} characters at most; this one is {len(body):,}. Send a shorter one."
    if body.strip() and not whole(body):
        return None, (f"A brief must fit whole in one GitHub issue once it is quoted: at most {ROWS:,} rows of up to {LINE} characters each "
                      f"(a longer line, or one with many @ or #, takes more than one), and {BODY:,} characters. This one would not fit, so it "
                      "was not filed. Send a shorter one.")
    if body.strip() and any(hoppers.DOOR_CUT_BEFORE.fullmatch(row) for row in quoted(body)):
        return None, ("A line of this brief reads exactly like the words earlier versions of the door wrote where they cut a request, such as "
                      "\"(the rest was too long to show here)\", and the builder would take it as cut and not build it. Reword that line.")
    if not SOURCE.fullmatch(sent["from"].strip()):
        return None, "`from` is a short name: letters, digits, spaces, `.`, `_` and `-`, 40 at most."
    if not REQUEST_ID.fullmatch(sent["id"]):
        return None, "`id` is your own id for this request: letters, digits, `.`, `_`, `:` and `-`, 100 at most."
    return {"hopper": sent["hopper"], "title": title, "body": sent.get("body", ""), "from": sent["from"].strip(), "id": sent["id"]}, ""


# ── the door ───────────────────────────────────────────────────────────────────────────────────────────────────────
class Door:
    """The route, for one project on a person's own machine (`hosted`: a fixed 409 for everything). `place` keeps the
    keys, and `STATE`: each key's requests in the last hour and the ids it has asked with. Both are read and written
    through keep.py, so they hold across a restart. One process: one request at a time goes through the door (a
    lock), so two identical requests open one issue. (Nothing here is shared between copies of a server: the route
    is never on a hosted floor.)"""

    def __init__(self, project: str, place=None, hosted: bool = False, clock=time.time):
        self.project, self.place, self.hosted, self.clock = project, place, hosted, clock
        self.lock, self.refused = threading.Lock(), []      # refused: when keys were refused lately (FLOOD)
        self._said_cancelled: dict[int, float] = {}         # requests this server has said "Cancelled" on, and when (_close_all)
        self._limit, self.limiting = None, threading.Lock()      # (when, the builder's limit then): _builder_limit

    def _flooded(self) -> bool:
        now = self.clock()
        self.refused = [t for t in self.refused if now - t < 60][-FLOOD:] + [now]
        return len(self.refused) > FLOOD

    def answer(self, path_project: str, headers, read, projects) -> tuple[int, dict, tuple]:
        """(status, body, extra headers). `read(n)` reads the request's body. `projects` is the app's Projects:
        its GitHub client (the server's own access) for this project, its factory file and its kept history."""
        if self.hosted:
            return (*HOSTED, ())
        try:
            length = int(headers.get("Content-Length") or "-1")
        except ValueError:
            length = -1
        if not 0 <= length <= LARGEST:
            return (*TOO_LARGE, ())
        # The key, before anything about any project is looked at. Every refusal here is the same answer, and the
        # same work: a hash, and a comparison with each of this project's keys.
        given = BEARER.fullmatch(str(headers.get("Authorization") or "").strip())
        presented = hashed(given.group(1)) if given else DUMMY
        keys = keys_of(self.place)
        matched = next((k for k in keys if hmac.compare_digest(presented, k["hash"])), None)
        if not given or matched is None or str(path_project).lower() != self.project.lower():
            return (*(FLOODED if self._flooded() else BAD_KEY), (("WWW-Authenticate", 'Bearer realm="requests"'),))
        # The allowances first, under the door's lock: a key past either has nothing read, and the request is counted
        # and written down before the body is read (nothing is read or opened when it cannot be written down).
        with self.lock:
            state = read_state(self.place)
            if state is None:
                return (*UNSAVED, (("Retry-After", "60"),))
            now = self.clock()
            counts = {k: [t for t in v if isinstance(t, (int, float)) and now - t < 3600] for k, v in (state.get("counts") or {}).items() if isinstance(v, list)}
            mine = counts.get(matched["hash"], [])
            if len(mine) >= PER_HOUR:
                return 429, ALLOWANCE, (("Retry-After", str(max(1, int(3600 - (now - min(mine))) + 1))),)
            refused_today = self._past_today(state, matched, now)
            if refused_today:
                return refused_today
            counts[matched["hash"]] = mine + [now]
            state["counts"] = counts                 # (a day counts the requests filed: added below, as one is opened)
            if not self._keep(state):
                # Not written down, the allowance would not hold: the next request would read the old count.
                return (*UNSAVED, (("Retry-After", "60"),))
        # The body is read here, outside the lock, so that one slow sender (with a key; at most LARGEST bytes, which it
        # said before anything was read) holds up nobody else. The server gives reading it a time limit (app.py:
        # BODY_SECONDS); one that runs out is a refusal here.
        try:
            raw = read(length) or b"null"
        except TimeoutError:
            return (*SLOW, ())
        except OSError:
            return 400, {"error": "The request is not JSON."}, ()
        # For an owner's key, the builder's own limits are read now, before the lock: that reading may take many GitHub
        # reads (once a minute: _builder_limit), and nobody else's filing or asking waits for it.
        limit = self._builder_limit(projects.hubs[self.project], projects) if matched["kind"] == "own" else None
        with self.lock:
            # The keys read again, now, as strictly as ever: one revoked while the body was on its way is refused, as
            # any wrong key is.
            keys = keys_of(self.place)
            matched = next((k for k in keys if hmac.compare_digest(presented, k["hash"])), None)
            if matched is None:
                return (*BAD_KEY, (("WWW-Authenticate", 'Bearer realm="requests"'),))
            state = read_state(self.place)
            if state is None:
                return (*UNSAVED, (("Retry-After", "60"),))
            now = self.clock()
            # The day's allowance asked again: another request of this key may have been filed while this body arrived.
            refused_today = self._past_today(state, matched, now)
            if refused_today:
                return refused_today
            try:
                sent = json.loads(raw)
            except (ValueError, UnicodeDecodeError, RecursionError):
                return 400, {"error": "The request is not JSON."}, ()
            asked, why = well_formed(sent)
            if asked is None:
                return (404, {"error": why}, ()) if why == NO_HOPPER[1]["error"] else (400, {"error": why}, ())
            now_ids = self._tidy(state, keys, now)
            ids = now_ids.setdefault(matched["hash"], {})
            before = ids.get(asked["id"])
            if isinstance(before, dict) and type(before.get("n")) is int:
                # Asked before with this id: the issue opened then, whatever has happened to it since (closed or
                # deleted). Nothing more is opened.
                return 200, {"number": before["n"], "url": f"https://github.com/{self.project}/issues/{before['n']}", "already": True}, ()
            try:
                wanted = hoppers.settings(projects._config(self.project))
            except Exception:                            # noqa: BLE001 - not readable, or not usable: said in fixed words
                return (*UNUSABLE, ())
            hopper = next((h for h in (wanted or {}).get("hoppers") or [] if h["id"] == asked["hopper"]), None)
            if hopper is None:
                return (*NO_HOPPER, ())
            gh = projects.hubs[self.project]
            token = request_token(matched["hash"], asked["id"])
            if isinstance(before, dict) and before.get("opening"):
                # An earlier try with this id began opening an issue and was cut off before it was told the number
                # (a restart, a time-out). Look for that issue by the request's token before opening another.
                try:
                    me = str(((projects.login() or {}) if hasattr(projects, "login") else {}).get("login") or "")
                except Exception:                        # noqa: BLE001
                    me = ""
                found = self._find(gh, hopper["label"], token, me) if me else None
                if found is None:
                    # Whose account the server opens issues as, or the hopper's issues, could not be read: whether
                    # the earlier try opened one is not known, and another is not opened on a guess.
                    return (*NOT_KNOWN, ())
                if found:
                    ids[asked["id"]] = {"n": found, "at": now}
                    self._keep(state)
                    return 200, {"number": found, "url": f"https://github.com/{self.project}/issues/{found}", "already": True}, ()
            try:
                full = self._full(gh, projects, wanted, matched["kind"] == "agent")
            except Exception:                            # noqa: BLE001  not known: nothing is opened on a guess
                return (*UNCOUNTED, (("Retry-After", "60"),))
            if full:
                return 429, {"error": full}, ()
            try:
                repo = gh.get("") or {}
                if repo.get("archived"):
                    return (*ARCHIVED, ())
                ids[asked["id"]] = {"opening": True, "at": now}       # written down before GitHub is asked
                # The day's count with it: a later save that fails cannot lose it. Taken back only where GitHub
                # refused and nothing was opened.
                state["days"][matched["hash"]] = state["days"].get(matched["hash"], []) + [now]
                if not self._keep(state):
                    # Not written down, neither the allowances nor a retry's search would know of it: nothing is opened.
                    return (*UNSAVED, (("Retry-After", "60"),))
                # The builds line wherever the key has a number of its own, even one no lower than the project's today:
                # if the project later allows more, the request still gets no more than its key allowed.
                fewer = matched["builds"]
                # An owner's key: its request is given the project's own go-ahead label in the call that opens it, so the
                # builder starts it by its existing first rule ("a person gave it the go-ahead"). Never in the lessons
                # hopper, and only where the factory file names a go-ahead label; otherwise it waits like any request.
                go = str((((wanted or {}).get("builder")) or {}).get("go") or "")
                given = matched["kind"] == "own" and bool(go) and not hopper.get("lessons")
                made = json.loads(post_once(gh, "issues", {"title": issue_title(asked["title"]),
                                                            "body": issue_body(asked["from"], asked["body"], token, fewer, matched["kind"], matched["person_merges"],
                                                                               requester_key(matched["hash"])),
                                                            "labels": [hopper["label"], *([go] if given else [])]}))
            except urllib.error.HTTPError as e:
                if e.code >= 500:                            # GitHub's own failure: it may have opened it, so the "opening" record stays
                    return (*NOT_KNOWN, ())
                ids.pop(asked["id"], None)                   # refused: nothing was opened, and nothing counted
                taken = state["days"].get(matched["hash"], [])
                if now in taken:
                    taken.remove(now)
                self._keep(state)
                return (*REFUSED, ())
            except (urllib.error.URLError, OSError, ValueError):
                return (*NOT_KNOWN, ())                      # the "opening" record stays: a retry looks for the issue first
            number = made.get("number") if isinstance(made, dict) else None
            if type(number) is not int:
                return (*NOT_KNOWN, ())
            ids[asked["id"]] = {"n": number, "at": now}
            self._keep(state)
            # Read back: the rule that keeps a request from starting by itself depends on the mark. Read twice at
            # most. Closed only when the body WAS read and the mark is truly not in it; when it cannot be read, it is
            # left (it was sent with the mark) and the answer says it was not checked.
            back = None
            for _ in range(2):
                try:
                    back = gh.get(f"issues/{number}")
                    break
                except Exception:                        # noqa: BLE001
                    back = None
            checked = isinstance(back, dict) and isinstance(back.get("body"), str)
            if checked and not hoppers.came_through_door(back):
                try:
                    post_once(gh, f"issues/{number}", {"state": "closed", "state_reason": "not_planned"}, method="PATCH")
                except Exception:                        # noqa: BLE001
                    pass
                ids.pop(asked["id"], None)                   # not a request that waits: the id may be asked again
                self._keep(state)
                return (*UNMARKED, ())
            when = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            try:
                projects.histories[self.project].note({"when": when, "request": number, "step": "requested", "source": asked["from"], "hopper": hopper["id"],
                                                       "kind": matched["kind"]})
                projects.histories[self.project].save()
            except Exception:                            # noqa: BLE001 - the issue is open; the history is a picture of it
                pass
            said = {"number": number, "url": f"https://github.com/{self.project}/issues/{number}", **({} if checked else {"mark_checked": False})}
            if matched["kind"] == "own":
                said["kind"] = "own"
                said.update(self._go_ahead(gh, back if checked else None, number, go, given, hopper, repo, limit))
            return 201, said, ()

    def _go_ahead(self, gh, back: dict | None, number: int, go: str, given: bool, hopper: dict, repo: dict, limits: dict | None = None) -> dict:
        """For an owner's request: whether it has the go-ahead (read back, as the mark is), and whether the builder was
        started for it. Fails towards waiting: a label that did not take, or a start that was refused, leaves it filed
        and waiting for the daily run, and says so."""
        if not given:
            why = ("its hopper is the one for lessons, which waits for a person" if hopper.get("lessons") else
                   "the factory file names no go-ahead label (builder.go)")
            return {"go_ahead": False, "started": False, "why": f"{why}, so it waits for a person's go-ahead like any request"}
        if not isinstance(back, dict):
            return {"go_ahead": False, "started": False,
                    "why": f"the issue could not be read back to see whether GitHub kept the go-ahead label `{go}`, so nothing was started: "
                           "if the label is there, the builder's next run takes it up"}
        if go.lower() not in hoppers._labels(back):
            return {"go_ahead": False, "started": False,
                    "why": f"GitHub did not keep the go-ahead label `{go}` (does the label exist?), so it waits for a person's go-ahead like any request"}
        # The builder's own limits first (the reading kept for a minute, _builder_limit): a run started when it would
        # start nothing new is a billed run for nothing.
        limit = self.limit_for(limits, hoppers.requester(back))
        if limit is None:
            return {"go_ahead": True, "started": False, "why": "whether the builder would start anything now could not be read, so its next run takes it up"}
        if limit:
            return {"go_ahead": True, "started": False, "why": f"the builder starts nothing new now ({limit}), so it waits its turn"}
        try:
            # Started for no item in particular: the builder takes the fair next request (in turn between requesters),
            # so a request filed while a slot is free does not go ahead of requests that waited longer.
            post_once(gh, f"actions/workflows/{BUILDER_START}/dispatches", {"ref": str(repo.get("default_branch") or "main")})
        except urllib.error.HTTPError as e:
            return {"go_ahead": True, "started": False, "why": f"the builder could not be started (GitHub said {e.code}: the server's access needs Actions: write, "
                                                               f"and {BUILDER_START} must take workflow_dispatch), so the builder's next run takes it up"}
        except Exception:                                # noqa: BLE001
            return {"go_ahead": True, "started": False, "why": "the builder could not be started just now, so its next run takes it up"}
        return {"go_ahead": True, "started": True,
                "why": "the builder was started; it takes requests in turn between requesters, so this one may not be the one it builds now"}

    @staticmethod
    def _past_today(state: dict, matched: dict, now: float):
        """The 429 for a key that has filed its per_day requests in the last day (days pruned into `state`), or None."""
        days = {k: [t for t in v if isinstance(t, (int, float)) and now - t < 86400] for k, v in (state.get("days") or {}).items() if isinstance(v, list)}
        state["days"] = days
        today = days.get(matched["hash"], [])
        if matched["per_day"] is not None and len(today) >= matched["per_day"]:
            return 429, PER_DAY_ALLOWANCE, (("Retry-After", str(max(1, int(86400 - (now - min(today))) + 1))),)
        return None

    @staticmethod
    def _tidy(state: dict, keys: list[dict], now: float) -> dict:
        """The ids still remembered: of live keys only, and asked within KEPT_DAYS."""
        live = {k["hash"] for k in keys}
        held = state.get("ids") if isinstance(state.get("ids"), dict) else {}
        # (0.113.0 kept a bare issue number for an id: read as one asked now, so that it is kept, not forgotten.)
        state["ids"] = {h: {i: v for i, v in ((i, {"n": v, "at": now} if type(v) is int else v) for i, v in (ids if isinstance(ids, dict) else {}).items())
                            if isinstance(v, dict) and isinstance(v.get("at"), (int, float)) and now - v["at"] < KEPT_DAYS * 86400}
                        for h, ids in held.items() if h in live}
        state["counts"] = {h: v for h, v in (state.get("counts") or {}).items() if h in live}
        state["days"] = {h: v for h, v in (state.get("days") or {}).items() if h in live}
        state["asks"] = {h: v for h, v in (state.get("asks") or {}).items() if h in live}
        return state["ids"]

    @staticmethod
    def _find(gh, label: str, token: str, me: str) -> int | None:
        """The issue an earlier, cut-off try opened: among the hopper's newest issues, an ISSUE (not a pull request)
        opened by the server's own account `me`, whose body begins with the door's mark and then this request's
        token line, as the door writes it. A number when found; 0 when there is none; None when they cannot be read.
        Anybody may copy a token into an issue of theirs: it is believed only in the door's own."""
        try:
            listed = gh.get(f"issues?state=all&labels={urllib.parse.quote(label, safe='')}&sort=created&direction=desc&per_page=100")
        except Exception:                                # noqa: BLE001
            return None
        if not isinstance(listed, list):
            return None
        start = hoppers.DOOR + "\n" + token_line(token) + "\n"
        for one in listed:
            if not isinstance(one, dict) or type(one.get("number")) is not int or "pull_request" in one:
                continue
            if str(((one.get("user") or {}).get("login")) or "").lower() == me.lower() and str(one.get("body") or "").replace("\r\n", "\n").startswith(start):
                return one["number"]
        return 0

    # ── asking about, and cancelling, a request this key filed ─────────────────────────────────────────────────────
    def job(self, path_project: str, number: int, headers, projects, cancel: bool = False) -> tuple[int, dict, tuple]:
        """Where request `number` stands, or cancel it: for the key that filed it, and nobody else. The same checks
        as filing, in the same order, and a refusal asks GitHub nothing: the key (401, identical for a wrong key,
        another project's, and a number this key did not file); the key's own allowance for asking (429). Then the
        issue is read and believed only as the door's own: an issue, not a pull request, in this repository, opened
        by the server's account, its body beginning with the door's mark and this key's token for that request
        (as Door._find believes one). Anything else: 409, and nothing is said or done."""
        if self.hosted:
            return (*HOSTED, ())
        given = BEARER.fullmatch(str(headers.get("Authorization") or "").strip())
        presented = hashed(given.group(1)) if given else DUMMY
        keys = keys_of(self.place)
        matched = next((k for k in keys if hmac.compare_digest(presented, k["hash"])), None)
        def refused():                               # counted as a refusal only when it is one (`_flooded` counts what it is asked)
            return (*(FLOODED if self._flooded() else BAD_KEY), (("WWW-Authenticate", 'Bearer realm="requests"'),))
        if not given or matched is None or str(path_project).lower() != self.project.lower():
            return refused()
        with self.lock:
            # The keys read again, now, as answer does: a key revoked meanwhile is refused, as any wrong key is.
            keys = keys_of(self.place)
            matched = next((k for k in keys if hmac.compare_digest(presented, k["hash"])), None)
            if matched is None:
                return refused()
            state = read_state(self.place)           # read strictly: one that cannot be read is not taken for none
            if state is None:
                return (*UNSAVED, (("Retry-After", "60"),))
            now = self.clock()
            asks = {k: [t for t in v if isinstance(t, (int, float)) and now - t < 3600] for k, v in (state.get("asks") or {}).items() if isinstance(v, list)}
            mine = asks.get(matched["hash"], [])
            if len(mine) >= ASKS_PER_HOUR:
                return 429, ASK_ALLOWANCE, (("Retry-After", str(max(1, int(3600 - (now - min(mine))) + 1))),)
            asks[matched["hash"]] = mine + [now]
            state["asks"] = asks
            filed = self._tidy(state, keys, now).get(matched["hash"], {})
            if not self._keep(state):
                return (*UNSAVED, (("Retry-After", "60"),))      # the count not written down, the allowance would not hold: GitHub is not asked
            request_id = next((i for i, v in filed.items() if isinstance(v, dict) and v.get("n") == number), None)
            if request_id is None:
                return refused()                     # not a request this key filed (or remembered): as a wrong key
            record = dict(filed[request_id])
        # The lock is held only for the key, the allowance and what the door remembers: GitHub is read without it, so a
        # slow answer from GitHub holds up no filing.
        gh = projects.hubs[self.project]
        try:
            me = str(((projects.login() or {}) if hasattr(projects, "login") else {}).get("login") or "")
        except Exception:                        # noqa: BLE001
            me = ""
        if not me:
            return (*NO_ACCOUNT, ())
        try:
            issue = gh.get(f"issues/{number}")
        except urllib.error.HTTPError as e:
            return (*(GONE if e.code in (404, 410) else UNREADABLE), ())
        except Exception:                        # noqa: BLE001
            return (*UNREADABLE, ())
        if not self._own(issue, request_token(matched["hash"], request_id), me):
            return (*GONE, ())
        try:
            wanted = hoppers.settings(projects._config(self.project)) or {}
        except Exception:                        # noqa: BLE001
            return (*UNUSABLE, ())
        try:
            if cancel:
                answer = self._cancel(gh, wanted, issue, number, matched, record)
                if answer[0] == 200:
                    # The door's own record that it cancelled this request: what lets this key finish the cancel later.
                    with self.lock:
                        state = read_state(self.place)
                        held = ((state or {}).get("ids") or {}).get(matched["hash"], {}).get(request_id) if state is not None else None
                        if isinstance(held, dict):
                            held["cancelled"] = now
                            self._keep(state)
                return answer
            return 200, self._status(gh, wanted, issue, number, projects), ()
        except Exception:                        # noqa: BLE001  read part-way, before anything was written: nothing is guessed
            return (*UNREADABLE, ())

    def _own(self, issue, token: str, me: str) -> bool:
        """Is this the door's own issue for the request (see `job`)? An issue moved to another repository, a pull
        request, or anybody else's issue that copied the mark or a token is not."""
        if not isinstance(issue, dict) or "pull_request" in issue or type(issue.get("number")) is not int:
            return False
        here = f"/repos/{self.project}".lower()
        if not str(issue.get("repository_url") or "").lower().endswith(here):
            return False
        if str(((issue.get("user") or {}).get("login")) or "").lower() != me.lower():
            return False
        return str(issue.get("body") or "").replace("\r\n", "\n").startswith(hoppers.DOOR + "\n" + token_line(token) + "\n")

    def _full(self, gh, projects, wanted: dict, agent: bool) -> str:
        """Why no more may be sent now, in words, or "". The last place is never an agent's. Two sent at the same moment may
        both be let in: GitHub's list shows neither to the other, and nothing is reserved (docs/REQUESTS.md says so)."""
        most = projects.requests_most(self.project) - agent
        there = self._in_operation(gh, wanted, most)
        return "" if there < most else (FOR_A_PERSON if agent else AS_MANY).format(there=there)

    def _in_operation(self, gh, wanted: dict, most: int) -> int:
        """How many requests the project has in operation, whoever sent them, counted as far as `most`. From GitHub alone: an
        open issue with the door's mark, in a hopper, opened by somebody who may write (anybody can type the mark, and an issue
        template can give a stranger's issue the hopper's label) or by an app (only one the project let in can). It stops counting when
        a person deals with it: it is closed (cancelled, or closed by its merge), what was built for it is merged, or a person
        gave it, or what was built for it, the bin's label. Sent back, it is being built again, and counts. What failed
        counts too: the factory's own label in the bin is no person's. Raises where GitHub cannot be read."""
        listed = gh.pages("issues?state=open", hoppers.MAX_ISSUES)
        ours = f"/repos/{self.project}".lower()             # (one moved to another repository is that one's)
        here = [i for i in listed if isinstance(i, dict) and "pull_request" not in i and type(i.get("number")) is int and hoppers.came_through_door(i) and hoppers.hopper_of(i, wanted)
                and str(i.get("repository_url") or ours).lower().endswith(ours)]
        if len(here) < most:
            return len(here)
        label, gave, count = str((wanted.get("bin") or {}).get("label") or "").lower(), self._gave(gh), 0
        writes = functools.cache(self._writes(gh))          # (asked once for each opener, and only where the limit may be met)

        def by_a_person(one: dict) -> bool:
            who = gave(one["number"], label) if label and label in hoppers._labels(one) else None
            return who is not None and not who.endswith("[bot]")
        for issue in here:
            who = issue.get("user") or {}
            if not (who.get("type") == "Bot" or writes(who.get("login"))) or by_a_person(issue):
                continue
            built = self._built(gh, issue["number"])
            count += not any(p.get("merged_at") or (p.get("state") == "open" and by_a_person(p)) for p in built)
            if count >= most:
                break
        return count

    def _built(self, gh, number: int) -> list[dict]:
        """The pull requests built for item `number` (its branch, factory/item-N, in this repository), open or not."""
        owner = self.project.split("/")[0]
        listed = gh.get(f"pulls?state=all&head={urllib.parse.quote(owner, safe='')}:factory/item-{number}&per_page=20")
        if not isinstance(listed, list):
            raise ValueError("GitHub's list of pull requests could not be read")
        return [p for p in listed if isinstance(p, dict) and hoppers.built_for(p, self.project) == number]

    def _building(self, gh, number: int) -> str:
        """Is a builder run going for item `number`? Read from the runs' names (the starter's run-name): "item" for a
        run started for exactly this item, "next" for a run started for no item in particular (it takes the fair next
        request, which may or may not be this one), "" for none, or when they cannot be read."""
        going = ""
        for state in ("in_progress", "queued"):
            try:
                listed = gh.get(f"actions/workflows/{BUILDER_WORKFLOW}/runs?status={state}&per_page=20")
            except Exception:                        # noqa: BLE001
                return ""
            runs = listed.get("workflow_runs") if isinstance(listed, dict) else None
            titles = {r.get("display_title") for r in runs or [] if isinstance(r, dict)}
            if f"build item {number}" in titles:
                return "item"
            if "build the next item" in titles:
                going = "next"
        return going

    def _change(self, gh, projects, pr: dict, merging: bool = False) -> dict:
        """An open pull request as the status report reads it (status.gather): its events, how often it was sent
        back, and where it stands, so that the bin's own rule (hoppers.in_the_bin) answers here as it does there.
        `merging` (0.160.9): as a merge from the project's page reads it (decide.newest_now), its newest version alone."""
        from . import decide, events, review_gate, status
        now = datetime.datetime.fromtimestamp(self.clock(), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            own = decide.newest_now(gh, self._cfg(projects), pr, now) if merging else events.export(gh, self._cfg(projects), [pr["number"]], context=review_gate.CONTEXT, recorded=now, settle=1)
        except decide.Refused as e:
            raise PageRefused(str(e)) from None
        found = {**status.as_open(pr, own, self.project), "title": str(pr.get("title") or ""),      # (with its tests on the present version)
                 "review_skipped": status.review_skipped(pr, own)}
        # What the review last said of this version, in its own "In short" lines (one read of its record), where it said.
        _, event = status.stand(pr, own)
        outcome = (event or {}).get("outcome")
        if outcome in ("pass", "sent_back") and not merging:
            said, ident = [], status.comment_id((event or {}).get("evidence"))
            if ident:
                try:
                    said = status.in_short(gh.get(f"issues/comments/{ident}").get("body"))
                except Exception:                        # noqa: BLE001  the verdict is still known; its words are not
                    said = []
            found["review"] = {"verdict": "passed" if outcome == "pass" else "sent back", "said": said[:3]}
        return found

    def _cfg(self, projects) -> dict:
        """The factory file, as the app reads it."""
        return projects._config(self.project)

    def _stage(self, change: dict, pr: dict, cfg: dict) -> tuple[str, str]:
        """Where a built change stands, in a word and a few words, from what the status report reads of it (status.as_open):
        `checking` (its tests and review are under way), `revising` (sent back, or its tests failed: the builder makes a
        new version), `ready` (passed its tests where the project has them, and its review: it waits to be merged), or
        `person` (its review needs a person to look at it)."""
        tested = hoppers.tested_by(cfg)
        if change.get("stands") == "sent_back" or change.get("tests") == "failed":
            return "revising", ("it was sent back" if change.get("stands") == "sent_back" else "its tests failed") + ", and the builder is making a new version"
        if change.get("stands") == "ready" and not change.get("draft") and (change.get("tests") == "passed" or not tested):
            return "ready", ("it passed its tests and its review, and merges by itself" if hoppers.door_recorded(pr) == "itself"
                             else "it passed " + ("its tests and " if tested else "") + "its review: it waits for a person to merge it")
        if change.get("stands") in ("person", "error"):
            return "person", "its review needs a person to look at it"
        return "checking", "a pull request has been built for it, and its " + ("tests and " if tested else "") + "review are under way"

    def _mergeable(self, gh, pr: dict, number: int, why: str) -> tuple[str, str]:
        """A change that has passed is ready to merge only when GitHub says it can be merged (`mergeable`, which GitHub
        gives only when asked about the one pull request: one read). It clashes with what was merged since: `conflicts`,
        which a person brings up to date. GitHub says it cannot be merged for another reason: `person`, in those words.
        Not worked out yet: still `checking`; not to be read: `checking`, saying so."""
        try:
            found = gh.get(f"pulls/{pr['number']}")
        except Exception:                                # noqa: BLE001  not known: not said to be ready
            found = None
        if not isinstance(found, dict):
            return "checking", "it passed; whether it can be merged could not be read just now"
        if found.get("mergeable") is True:
            return "ready", why
        if found.get("mergeable") is False and found.get("mergeable_state") == "dirty":
            if self._building(gh, number) == "item":      # (v0.129.0: a run named for it rebuilds it on the latest code)
                return "conflicts", "it clashes with what was merged since: the builder is rebuilding it on the latest code"
            from . import builder as building
            try:
                asked = len(building.rebuilds_asked(gh, pr["number"]))
            except Exception:                            # noqa: BLE001  not known: said as before
                asked = 0
            if asked >= building.REBUILDS_MOST:
                return "conflicts", "it still clashes with what was merged since, after two rebuilds: resolve its conflicts on GitHub, or cancel it"
            return "conflicts", "it clashes with what was merged since: a person brings it up to date (GitHub's Update branch or Resolve conflicts on the pull request)"
        if found.get("mergeable") is False:
            return "person", "it passed, but GitHub says it cannot be merged as it stands: a person looks at it on the pull request"
        return "checking", "it passed, and GitHub is still working out whether it can be merged"

    def _status(self, gh, wanted: dict, issue: dict, number: int, projects=None) -> dict:
        """{"number", "url", "status", "why"} (and "pr" where one was built): worked out from GitHub, now."""
        built = self._built(gh, number)
        opened = next((p for p in built if p.get("state") == "open"), None)
        merged = next((p for p in built if p.get("merged_at")), None)
        answer = {"number": number, "url": f"https://github.com/{self.project}/issues/{number}"}
        if opened or merged:
            answer["pr"] = (opened or merged)["number"]
            answer["built"] = built_words((opened or merged).get("body"))       # (from the pull request already read: no read more)
            if opened and isinstance((opened.get("base") or {}).get("ref"), str):
                answer["base"] = opened["base"]["ref"]                            # what the confirm names: this change's own branch
            if opened and re.fullmatch(r"[0-9a-f]{40}", str(((opened.get("head") or {}).get("sha")) or "")):
                answer["head"] = opened["head"]["sha"]
        if issue.get("state") == "closed" and issue.get("state_reason") in ("not_planned", "duplicate"):
            if opened:
                return {**answer, "status": "being built", "why": "its issue was closed, but the pull request built for it is still open"}
            return {**answer, "status": "cancelled", "why": "it was closed as not planned"}
        if issue.get("state") == "closed" or merged:
            return {**answer, "status": "done", "why": "the pull request built for it was merged" if merged else "its issue was closed as done"}
        the_bin = wanted.get("bin") or {}
        change = self._change(gh, projects, opened) if opened else None
        if the_bin.get("label"):
            # The bin's own rule, as the status report asks it: its label on the issue or the pull request, or a
            # change sent back as often as the project allows, or left unanswered too long.
            when = datetime.datetime.fromtimestamp(self.clock(), datetime.timezone.utc)
            binned = hoppers.in_the_bin(the_bin, [issue], [change] if change else [], when)
            if binned:
                # Where a person's own label put it there, the smallest action is taking that label off (decide.out_of_the_bin).
                by_hand = binned[0].get("kind") == "by_hand"
                path = fenced_said(gh, [number] + ([opened["number"]] if opened else []))
                if path:
                    return {**answer, "status": "stuck", "why": f"the builder's change was refused: it tried to change {path}, which this project keeps the builder off",
                            **({"unbin": binned[0]["number"]} if by_hand else {})}
                return {**answer, "status": "stuck", "why": f"it is in the bin, for a person to decide ({binned[0]['why']})",
                        **({"unbin": binned[0]["number"]} if by_hand else {})}
        if opened:
            # Still "being built" to a key's asks (the door's statuses are its interface); `stage` says where the change
            # stands, and the words say it plainly.
            stage, why = self._stage(change, opened, self._cfg(projects))
            if stage == "ready":
                stage, why = self._mergeable(gh, opened, number, why)
            return {**answer, "status": "being built", "stage": stage, "why": why, **({"review": change["review"]} if change.get("review") else {}),
                    **({"resolve": True} if stage == "conflicts" and "still clashes" in why else {})}
        going = self._building(gh, number)
        if going == "item":
            return {**answer, "status": "being built", "why": "the builder is working on it"}
        hopper = hoppers.hopper_of(issue, wanted)
        builder = wanted.get("builder") or {"at_once": hoppers.AT_ONCE, "go": None}
        start, why = hoppers.may_start(issue, hopper, builder, self._writes(gh), gave=self._gave(gh)) if hopper else (False, "it is in no hopper the factory file names")
        if start and projects is not None:
            # Its hopper lets it start: the builder's own limits say whether it will now (at_once, the breaker, the
            # waiting brake), in the builder's own words, as it decides them.
            # Only this request's own requester's entry is handed out, never another's.
            limit = self.limit_for(self._builder_limit(gh, projects), hoppers.requester(issue))
            if not limit and going == "next":
                why = ("its hopper lets it start, and a builder run is going: it takes requests in turn between requesters, so it may be "
                       "building this one or another; once a pull request is opened for this one, it is being built")
            elif limit:
                why = f"its hopper lets it start, but the builder starts nothing new of it now: {limit}"
            elif limit is not None:
                why = "its hopper lets it start: the builder takes waiting requests in turn between requesters, one a run"
        return {**answer, "status": "asked", "why": why}

    @staticmethod
    def _writes(gh):
        """Who may write to the project, asked of GitHub (for the start rule, hoppers.may_start)."""
        from . import reviewer
        return lambda login: reviewer.can_write(gh, login)

    @staticmethod
    def _gave(gh):
        """Who last put a label on an issue, from its events (hoppers.label_giver)."""
        return hoppers.label_giver(gh)

    def _builder_limit(self, gh, projects) -> dict | None:
        """The builder's limits in its own words (builder.limits_said: "stopped", "full", and "held" for each requester),
        or None when they cannot be told. That is a reading of the whole project, so it is made at most once a
        LIMIT_SECONDS for every ask, and kept here: never written down, and never handed out whole (`limit_for`)."""
        with self.limiting:                              # (one at a time: requests are looked at side by side, `Page.listing`)
            return self._limit_read(gh, projects)

    def _limit_read(self, gh, projects) -> dict | None:
        now = self.clock()
        with self.lock:
            kept = self._limit
            if kept is not None and now - kept[0] < LIMIT_SECONDS:
                return kept[1]
        from . import builder as building
        try:
            picked = building.pick(gh, projects._config(self.project), datetime.datetime.fromtimestamp(now, datetime.timezone.utc))
            said = picked.get("said") or {"stopped": "", "full": "", "held": {}}
        except Exception:                            # noqa: BLE001  not known: said as its hopper's rule alone
            said = None
        with self.lock:
            self._limit = (now, said)
        return said

    @staticmethod
    def limit_for(limits: dict | None, who: str) -> str | None:
        """Why no new item of requester `who` starts now, from the kept reading, in words that name only their own
        changes ("" when nothing holds them, None when it cannot be told): the backstop, their own limit, or at_once."""
        if limits is None:
            return None
        own = (limits.get("held") or {}).get(who, "")
        return limits.get("stopped") or own.replace("this requester's", "yours").replace("their requests'", "your requests'") or limits.get("full") or ""

    def _cancel(self, gh, wanted: dict, issue: dict, number: int, matched: dict, record: dict | None = None) -> tuple[int, dict, tuple]:
        """Cancel request `number`. An ordinary or agent key, only while it waits (no pull request built for it);
        an owner's key (kind "own", that word exactly) at any stage before it is done. The issue is closed first, as
        not planned, and its go-ahead label taken off (so that reopening it does not start it again unasked); then
        each open pull request built for it is closed (its branch is left); then both are read back. It answers
        "cancelled" only when the issue is closed and no pull request built for it is open."""
        built = self._built(gh, number)
        if any(p.get("merged_at") for p in built) or (issue.get("state") == "closed" and issue.get("state_reason") not in ("not_planned", "duplicate")):
            return (*DONE, ())
        # Once a pull request exists only the owner's key may cancel: except where the door's own record says this key
        # cancelled the request already, and a pull request was opened for it after all, in the moment a build was
        # ending; closing that is finishing the cancel, for the key that made it. (Not because the issue is closed as
        # not planned: a person may have closed it and left the pull request open on purpose.)
        cancelled_already = isinstance(record, dict) and isinstance(record.get("cancelled"), (int, float)) and issue.get("state") == "closed"
        if built and matched.get("kind") != "own" and not cancelled_already:
            return (*NOT_YOURS_NOW, ())
        try:
            self._close_all(gh, wanted, issue, number)
        except Exception:                            # noqa: BLE001  begun: what is left is read back and said, not guessed
            pass
        try:
            back = gh.get(f"issues/{number}")
            still = [p["number"] for p in self._built(gh, number) if p.get("state") == "open"]
        except Exception:                            # noqa: BLE001
            return 502, {"error": "Cancelling was begun, but what is left open could not be read back. Look on GitHub, or ask again.", "number": number}, ()
        if isinstance(back, dict) and back.get("state") == "closed" and not still:
            return 200, {"number": number, "url": f"https://github.com/{self.project}/issues/{number}", "status": "cancelled",
                         "why": "its issue is closed, and no pull request built for it is open"}, ()
        return 502, {"error": "Not everything could be closed: " + (f"pull request #{still[0]} is still open." if still else "its issue is still open."),
                     "number": number}, ()

    def _close_all(self, gh, wanted: dict, issue: dict, number: int) -> None:
        """The issue closed first, as not planned, with its go-ahead label taken off; then every open pull request
        built for it. Raises where GitHub fails; the caller reads back what is left."""
        if issue.get("state") != "closed":
            post_once(gh, f"issues/{number}", {"state": "closed", "state_reason": "not_planned"}, method="PATCH")
            with self.lock:                          # two cancels of one request at the same moment: one comment
                now = self.clock()
                kept = {n: t for n, t in self._said_cancelled.items() if now - t < KEPT_DAYS * 86400}       # (as long as the ids are kept)
                said = number in kept
                kept[number] = kept.get(number, now)
                self._said_cancelled = dict(sorted(kept.items(), key=lambda nt: nt[1])[-SAID_MOST:])
            if not said:
                try:
                    post_once(gh, f"issues/{number}/comments", {"body": "**Cancelled** by whoever filed it, through the request door."})
                except Exception:                    # noqa: BLE001  closed is what counts; the comment is a courtesy
                    pass
        go = str(((wanted.get("builder") or {}).get("go")) or "")
        if go and go.lower() in hoppers._labels(issue):
            try:
                post_once(gh, f"issues/{number}/labels/{urllib.parse.quote(go, safe='')}", None, method="DELETE")
            except Exception:                        # noqa: BLE001  a person still sees it closed; the next read says what is left
                pass
        for pr in self._built(gh, number):          # read again: one may have been opened while the issue was being closed
            if pr.get("state") == "open":
                post_once(gh, f"pulls/{pr['number']}", {"state": "closed"}, method="PATCH")
                try:
                    post_once(gh, f"issues/{pr['number']}/comments", {"body": f"**Closed**: the request it was built for (#{number}) was cancelled by "
                                                                            "whoever filed it, through the request door. Its branch is left."})
                except Exception:                    # noqa: BLE001
                    pass

    def _keep(self, state: dict) -> bool:
        """Write down what the door remembers. False when it could not be written: where that matters (before GitHub
        is asked to open anything) the caller opens nothing."""
        try:
            self.place.save(STATE, json.dumps(state, separators=(",", ":")))
        except (keep.KeepError, OSError):
            return False
        return True


CHECK_SEEN = re.compile(r"<!-- factory-check (passed|failed|not run|none) -->")      # (builder.CHECK_SEEN: intake does not load the builder)
CHECK_LINES = 3                  # of a failing check's last lines, at most this many on the Request page
PICTURES_SEEN = re.compile(r"<!-- factory-pictures run=([1-9][0-9]{0,15}) name=(factory-pictures-[1-3]-[0-9a-f]{16}) files=((?:(?:before|after)-[1-6]\.png,?){0,12})"
                           r"( same)?(?: missing=((?:(?:before|after):(?:build|answer|taken|none),?){1,2}))? -->")      # (builder.PICTURES_SEEN)


FENCED_SEEN = re.compile(r"<!-- factory-fenced path=([A-Za-z0-9%._~/-]{1,600}) -->")      # (builder.FENCED_SEEN)


def fenced_said(gh, numbers: list[int]) -> str | None:
    """The path the builder's own comment says its refused change tried to change (builder.fenced_mark), on the issue
    or the pull request: only a comment of the workflow's own account counts. None when there is none, or it cannot
    be read."""
    for number in numbers:
        try:
            comments = gh.pages(f"issues/{number}/comments", 300)
        except Exception:                                # noqa: BLE001  words only, never what decides: unread is the usual words
            continue
        for c in reversed([c for c in comments or [] if isinstance(c, dict)]):
            found = FENCED_SEEN.search(str(c.get("body") or "")) if hoppers.own(c) else None
            if found:
                return urllib.parse.unquote(found.group(1))[:300]
    return None


def built_words(body) -> dict:
    """What the builder said of its own change, read from the fixed places it writes them in a built pull request's
    description (builder.describe): {"did": its sentences, "unchecked": what it says it could not check}. Each is the
    model's own words, quoted there as code: given back as plain text, to be shown as text."""
    lines, out, at = str(body or "").replace("\r\n", "\n").split("\n"), {"did": [], "unchecked": "", "check": None}, None
    for line in lines:
        pics = PICTURES_SEEN.fullmatch(line)
        if pics:
            # The description says there are pictures (builder.picture_words): enough to offer the button, and for nothing
            # else. Whose they are, and what they show, is never read here: anybody who can edit it could say anything.
            out["pictures"] = True
            at = None
            continue
        seen = CHECK_SEEN.fullmatch(line)
        if seen:
            # Its own check before it was opened (builder.check_words, 0.134.0): the builder's word, and a failing
            # check's last lines, quoted as code, as other people's words.
            out["check"], at = {"verdict": seen.group(1), "lines": []}, "check"
        elif line == "What it says it did (its own words):":
            at = "did"
        elif line == "Then, after its own check failed, it says it changed:":
            at = "mended"                                # (builder.MENDED_SAID: a later attempt in the same run, set apart)
        elif line == "What it says it could not check:":
            at = "unchecked"
        elif at and line.startswith("> `") and line.endswith("`") and len(line) > 4:
            said = line[3:-1]
            if at == "check":
                out["check"]["lines"] = (out["check"]["lines"] + [said])[-CHECK_LINES:]
            elif at == "did":
                out["did"].append(said)
            elif at == "mended":
                out.setdefault("mended", []).append(said)
            elif not out["unchecked"]:
                out["unchecked"] = said
        elif not (at == "check" and line.startswith("Its own check")):
            at = None
    out["did"] = out["did"][:10]
    if "mended" in out:
        out["mended"] = out["mended"][:10]
    if out["check"] is None:
        del out["check"]                                 # (a change built before 0.134.0, or by a workflow that runs no check)
    return out


# ── the pictures a built change's own check took (v0.135.0; docs/BUILDER.md, "Pictures of the change") ───────────
PICTURES_ZIP_MOST = 14_000_000   # an artifact's zip larger than this, by GitHub's word and by its bytes, is not opened
PICTURE_MOST = 1_000_000         # each picture in it, unpacked
PICTURE_FILE = re.compile(r"(before|after)-([1-6])\.png")
PICTURES_WORDS = "Made by the change's own app on a test machine. They show what it looks like, not that it is right."
PICTURES_SAME = ("Made by the change's own app on a test machine. The pictures are the same before and after: they show no change to these pages. "
                 "They show what it looks like, not that it is right.")


NO_PICTURES = "No pictures for this version."
UNSHOWN = "GitHub would not show this run's pictures to you."
PUSHED_WITH = re.compile(r"Pushed by the builder, run ([1-9][0-9]{0,15}), (factory-pictures-[1-3]-[0-9a-f]{16})")      # (builder.PUSHED_WITH)


def factorys_run(gh, run: int, branch: str) -> bool:
    """Is workflow run `run` the factory's own builder: its workflow by its path, of this repository and not of a copy
    of it, on the default branch, and started as the builder is (on its schedule, or by name)? A run started by
    somebody's pull request can keep an artifact under any name, so an artifact's name alone proves nothing."""
    found = gh.get(f"actions/runs/{run}")
    if not isinstance(found, dict) or found.get("id") != run:
        return False
    ours = [str(((found.get(key) or {}).get("full_name")) or "").lower() == gh.repo.lower() for key in ("repository", "head_repository")]
    return all(ours) and str(found.get("path") or "").split("@")[0] == PAGE_WORKFLOW and found.get("event") in ("schedule", "workflow_dispatch") \
        and bool(branch) and found.get("head_branch") == branch


def pictures_word(gh, head: str) -> tuple[int, str] | None:
    """(run, name) of the pictures of exactly commit `head`, by the builder's own word on that very commit, set with
    the workflow's own token as it pushed it (builder.mark_pushed), or None. Never by the pull request's description,
    which a change's author can write; a commit pushed later by anybody has no such word."""
    from . import events
    listed = gh.get(f"commits/{head}/statuses?per_page=100") if re.fullmatch(r"[0-9a-f]{40}", head) else None
    if not isinstance(listed, list) or not events.pushed_mark(listed):
        return None
    word = PUSHED_WITH.fullmatch(str(next(s for s in listed if isinstance(s, dict) and s.get("context") == events.PUSHED_CONTEXT).get("description") or ""))
    return (int(word.group(1)), word.group(2)) if word else None


def pictures_from(gh, pr: dict, head: str) -> tuple[int, str] | None:
    """(run, name) of the pictures of pull request `pr` at its commit `head`, or None: only for a change into the
    repository's default branch, as GitHub names that branch now (a pull request's base is its author's choice), and
    only from the factory's own run. Asked afresh every time, with the person's own access; nothing of it is kept."""
    default = (gh.get("") or {}).get("default_branch")
    if not isinstance(default, str) or not default or (pr.get("base") or {}).get("ref") != default:
        return None
    word = pictures_word(gh, head)
    return word if word is not None and factorys_run(gh, word[0], default) else None


def open_pictures(data: bytes) -> list[dict]:
    """The PNGs in an artifact's zip, read strictly and bounded: at most twelve entries, each named as the builder
    names them and none twice, each at most PICTURE_MOST unpacked (by the zip's word and by what is read), each a PNG
    by its header. Anything else in it makes it none."""
    import io
    import zipfile
    import zlib
    if not isinstance(data, (bytes, bytearray)) or len(data) > PICTURES_ZIP_MOST:
        return []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as found:
            entries = found.infolist()
            if not entries or len(entries) > 12 or len({e.filename for e in entries}) != len(entries):
                return []
            out = []
            for entry in entries:
                # What the zip says of an entry is its own word: each is held to it AND to what is read. Only stored
                # or deflated, never encrypted, and neither its packed nor its unpacked size over the bound.
                if not PICTURE_FILE.fullmatch(entry.filename) or entry.file_size > PICTURE_MOST \
                        or entry.compress_size > PICTURE_MOST or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) or entry.flag_bits & 0x1:
                    return []
                with found.open(entry) as f:
                    png = f.read(PICTURE_MOST + 1)      # at most this much is ever unpacked, whatever the zip says
                if len(png) > PICTURE_MOST or png[:8] != b"\x89PNG\r\n\x1a\n" or png[12:16] != b"IHDR" \
                        or not 0 < int.from_bytes(png[16:20], "big") <= 1280 or not 0 < int.from_bytes(png[20:24], "big") <= 800:
                    return []                            # a PNG of at most 1280 by 800, by its own header, or none
                when, n = PICTURE_FILE.fullmatch(entry.filename).groups()
                out.append({"file": entry.filename, "when": when, "n": int(n), "png": png})
            return sorted(out, key=lambda p: (p["n"], p["when"] != "before"))
    except (zipfile.BadZipFile, zlib.error, OSError, ValueError, EOFError, RuntimeError, NotImplementedError):
        return []


def fetch_pictures(gh, run: int, name: str) -> list[dict] | str:
    """The pictures in artifact `name` of run `run`, opened and checked, or why there are none in words. Which run and
    name, `pictures_from` said. Its size is asked first, and its zip fetched through GitHub's redirect by this server
    (never handed to the browser), bounded, and opened strictly."""
    try:
        listed = gh.get(f"actions/runs/{run}/artifacts?name={name}&per_page=5") or {}
    except urllib.error.HTTPError as e:
        return UNSHOWN if e.code in (401, 403, 404) else "GitHub could not be read just now."
    found = next((a for a in listed.get("artifacts") or [] if isinstance(a, dict) and a.get("name") == name and not a.get("expired")), None)
    if found is None:
        return "No pictures of this version are kept (they are kept 14 days)."
    if type(found.get("size_in_bytes")) is not int or found["size_in_bytes"] > PICTURES_ZIP_MOST or type(found.get("id")) is not int:
        return "The pictures are larger than this page opens."
    data = gh.redirected(f"actions/artifacts/{found['id']}/zip", PICTURES_ZIP_MOST) if hasattr(gh, "redirected") else None
    if data is None:
        return "The pictures could not be fetched from GitHub just now."
    return open_pictures(data) or "The pictures could not be read as the builder keeps them, so they are not shown."


def pictures_said(cfg: dict, opened: list[dict]) -> dict:
    """What the page is given of opened pictures: each with its SHA-256, taken here from its bytes; whether before and
    after are the same, by those bytes; and which are missing, by which files are there. Nothing of it is anybody's word."""
    import base64
    pages = ((((hoppers.settings(cfg) or {}).get("builder") or {}).get("show") or {}).get("pages")) or []
    page = lambda n: pages[n - 1] if n <= len(pages) else None      # noqa: E731
    marks = {(p["n"], p["when"]): hashlib.sha256(p["png"]).hexdigest() for p in opened}
    numbers = sorted({n for n, _ in marks})
    missing = []
    for when in ("before", "after"):
        gone = [n for n in numbers if (n, when) not in marks]
        missing += [f"No pictures {when} the change."] if gone and gone == numbers else [f"No picture of {page(n) or f'page {n}'} {when} the change." for n in gone]
    same = not missing and all(marks[n, "before"] == marks[n, "after"] for n in numbers)
    return {"words": " ".join([PICTURES_SAME if same else PICTURES_WORDS, *missing]), "same": same,
            "pictures": [{"file": p["file"], "sha256": marks[p["n"], p["when"]], "when": p["when"], "page": page(p["n"]), "png": base64.b64encode(p["png"]).decode()} for p in opened]}


# ── the Request page: a person's own way through the door ─────────────────────────────────────────────────────────
PAGE_HOPPER = "requests"         # the hopper the page files into: its id, and it must say `pick_up: agent`
PAGE_AGAIN = 600                 # seconds within which the same title from the same person is taken as the same request
PAGE_SHOWN = 5                   # the person's newest requests shown under "Your requests"
PAGE_PULLS = 100                 # the newest pull requests read once for the whole list, to find what was built for each
PAGE_LISTED = 100                # the person's newest issues read to find them, and to count the day's
PAGE_WORKFLOW = ".github/workflows/" + BUILDER_START
NOT_WRITER = "Requests are for people who can change this project: GitHub does not let your account write to it."
NEWER = "This change has a newer version: look again."
# The builder a project's factory-builder.yml calls must be new enough for the page: one that holds a request by who
# stands behind it, records who merges it, and takes a start named by its item (v0.127.0 and later). Judged by the
# commits that file pins, never by anything else in it.
NOT_SWITCHED_ON = "Requests aren't switched on for this project yet."
OUTDATED = "This project's factory needs updating before requests can be sent."
OUTDATED_OR_UNKNOWN = "This project's factory, or this floor, needs updating before requests can be sent."
NOT_READ = "Whether requests can be sent could not be checked just now. Try again in a moment."
FIRST_SAFE = "d544a89b5e0f4cf50880fe72f8a62634b2918ee1"   # v0.127.0: a pinned commit is new enough when this is in its history
BUILDER_COMMITS = "FACTORY_BUILDER_COMMITS"             # the floor's setting: the builder commits it is told are new enough
# (0.160.28) The same list in the floor's own table, {"commits": [...]}: it gains one with nearly every release, and a
# function's settings may hold 4 KB in all. Where it is there, it is what counts; the setting is for where it is not.
COMMITS_ITEM, COMMITS_SECONDS = "settings/builder-commits", 300
BUILDER_USES = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/\.github/workflows/builder(?:-with-pass|-with-identity)?\.yml@([0-9a-f]{40})")
COMMIT = re.compile(r"[0-9a-f]{40}")
CHECKOUT = pathlib.Path(__file__).resolve().parent.parent    # the floor's own copy of Open Factory Floor
# (0.160.38) In a hosted floor's image: the commits of Open Factory Floor's main line up to the version the image holds,
# newest first, one a line, as git told whoever built it. Each version released is one of them, so nobody has to tell
# the floor about a new one. Nothing else makes this file: a checkout has none, and asks git.
MAIN_LINE = pathlib.Path(__file__).resolve().parent / "main_line.txt"
PAGE_ARCHIVED = "This project is archived on GitHub: it takes no requests."


class PageRefused(Exception):
    """Nothing was sent, and why, in words safe to show."""


class Beside(concurrent.futures.ThreadPoolExecutor):
    """Threads that ask GitHub side by side, each handing its connection on after each thing it does. Whoever asked closes them (app.my_requests)."""

    def __init__(self, gh, max_workers: int):
        super().__init__(max_workers=max_workers)
        self.way = kept.way_of(gh)

    def submit(self, work, *a, **k):
        def ask():
            try:
                return work(*a, **k)
            finally:
                if self.way is not None:
                    self.way.give_back()
        return super().submit(ask)


class Page(Door):
    """The Request page's way through the door (docs/REQUESTS.md), for one project and one signed-in person, with
    that person's own GitHub access: GitHub records them as the issue's author, so nobody can file as somebody
    else, and "mine" is read from GitHub (the author's numeric id), never from anything kept here. It needs no key:
    the person may write to the project, asked of GitHub afresh at every send and every cancel, and their request is
    given the go-ahead label as it is opened, as an owner's key's is. The quoting, the read-back, where a request
    stands and how it is cancelled are the door's own.

    Kept in memory only, for this person on this project: one send at a time (a second press while one is on its
    way is refused), what was sent in the last PAGE_AGAIN seconds (so that a press GitHub's list does not show yet is
    still "already sent"), and the door's one-minute reading of the builder's limits (Door._builder_limit)."""

    def __init__(self, project: str, clock=time.time, environ=os.environ, run=subprocess.run, store=None):
        super().__init__(project, None, False, clock)
        self.store, self._told = store, None             # the table the floor's copies share, or None; (when it was read, the list it gave or None)
        self.environ, self.run, self.known = environ, run, {}       # known: pinned commit -> new enough, asked of this floor's own copy
        self._writers: dict = {}                         # person's id -> (when, may write): for the conversation's readers, a minute
        self.sleep = time.sleep
        self.sending = threading.Lock()
        self.sent: dict[str, tuple[float, int | None]] = {}
        self.writes_once = threading.Lock()
        self._shared = threading.local()                 # one listing's reads, asked once for all the requests it shows

    # What every request in one listing asks alike is asked once for the list (`listing` fills these); asked outside
    # a listing (a cancel), each is asked as the door asks it.
    def _built(self, gh, number: int) -> list[dict]:
        held = getattr(self._shared, "pulls", None)
        if held is None:
            return super()._built(gh, number)
        return [p for p in held if hoppers.built_for(p, self.project) == number]

    def _building(self, gh, number: int) -> str:
        held = getattr(self._shared, "runs", None)
        if held is None:
            return super()._building(gh, number)
        return "item" if f"build item {number}" in held else "next" if "build the next item" in held else ""

    def _writes(self, gh):
        held = getattr(self._shared, "writes", None)
        if held is None:
            return super()._writes(gh)
        def writes(login):
            with self.writes_once:
                if login not in held:
                    held[login] = super(Page, self)._writes(gh)(login)
                return held[login]
        return writes

    def _share(self, gh, pool) -> None:
        """Read, once for the whole list: the newest pull requests (what was built for each request), and the builder's
        runs going now. Where either cannot be read, each request asks for itself."""
        going = [pool.submit(gh.get, f"actions/workflows/{BUILDER_WORKFLOW}/runs?status={state}&per_page=20") for state in ("in_progress", "queued")]
        try:
            pulls = gh.get(f"pulls?state=all&sort=created&direction=desc&per_page={PAGE_PULLS}")
            self._shared.pulls = [p for p in pulls if isinstance(p, dict)] if isinstance(pulls, list) else None
        except Exception:                                # noqa: BLE001
            self._shared.pulls = None
        titles: set = set()
        try:
            for one in going:
                listed = one.result()
                titles |= {r.get("display_title") for r in (listed.get("workflow_runs") if isinstance(listed, dict) else None) or [] if isinstance(r, dict)}
            self._shared.runs = titles
        except Exception:                                # noqa: BLE001
            self._shared.runs = set()                    # (as the door: runs that cannot be read say nothing is going)
        self._shared.writes = {}

    def _cfg(self, projects) -> dict:
        held = getattr(self._shared, "cfg", None)
        return held if held is not None else super()._cfg(projects)

    def _unshare(self) -> None:
        self._shared.pulls = self._shared.runs = self._shared.writes = self._shared.cfg = None

    @staticmethod
    def setup(cfg: dict) -> tuple[dict | None, dict, str]:
        """(the hopper the page files into, the factory file's hoppers, why not in plain words). The page sends
        nothing unless the factory file names all three: a hopper with id PAGE_HOPPER that says `pick_up: agent`,
        a go-ahead label (builder.go) and the bin's label. Nothing is made up where one is missing."""
        try:
            wanted = hoppers.settings(cfg) or {}
        except hoppers.HopperError:
            wanted = {}
        hopper = next((h for h in wanted.get("hoppers") or [] if h["id"] == PAGE_HOPPER), None)
        if not (hopper and hopper.get("pick_up") == "agent" and not hopper.get("lessons")
                and (wanted.get("builder") or {}).get("go") and (wanted.get("bin") or {}).get("label")):
            return None, wanted, NOT_SWITCHED_ON
        return hopper, wanted, ""

    @staticmethod
    def workflow(gh) -> str | None:
        """The builder's workflow file on the default branch, as text, or None when there is none."""
        try:
            return gh._request("GET", f"contents/{urllib.parse.quote(PAGE_WORKFLOW)}", accept="application/vnd.github.raw+json").decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise

    @staticmethod
    def pinned(text: str | None) -> list[str] | None:
        """The commits the builder's workflow file pins, read as GitHub runs it (its YAML, not its comments or words):
        every job must call one of the factory's builder workflows by a full commit (`uses: …/builder.yml@<40 hex>`, or
        builder-with-pass, builder-with-identity), and each job's `factory_ref`, where it gives one, is a pinned commit
        too. None for anything else (no jobs, a job that runs steps of its own, a branch or tag in place of a commit):
        what such a file runs is not known, so it is not new enough."""
        try:
            found = config.read_yaml(text or "")
        except config.ConfigError:
            return None
        jobs = found.get("jobs") if isinstance(found, dict) else None
        if not isinstance(jobs, dict) or not jobs:
            return None
        pins = []
        for job in jobs.values():
            uses = job.get("uses") if isinstance(job, dict) else None
            called = BUILDER_USES.fullmatch(uses) if isinstance(uses, str) else None
            if called is None:
                return None
            pins.append(called.group(1))
            ref = (job.get("with") or {}).get("factory_ref") if isinstance(job.get("with") or {}, dict) else None
            if ref is not None:
                if not (isinstance(ref, str) and COMMIT.fullmatch(ref)):
                    return None
                pins.append(ref)
        return pins

    def trusted(self) -> set[str] | None:
        """The commits this floor is told are new enough (in its table, COMMITS_ITEM; where there is none,
        FACTORY_BUILDER_COMMITS: full commit ids, separated by commas or spaces), or None when it is told none. Told
        something that is not all full commit ids: an empty set, so that nothing is taken as new enough on a mistake."""
        kept = self._kept_commits()
        said = kept if kept is not None else str(self.environ.get(BUILDER_COMMITS) or "").replace(",", " ").split()
        if not said and kept is None:
            return None
        return set(said) if all(isinstance(c, str) and COMMIT.fullmatch(c) for c in said) else set()

    @staticmethod
    def main_line(path: pathlib.Path | None = None) -> dict[str, bool]:
        """The main line in this floor's image (MAIN_LINE): each commit, and whether it is v0.127.0 (FIRST_SAFE) or later.
        Empty, so that nothing is taken as new enough from it, where there is no such file, where anything in it is not
        a full commit id, or where v0.127.0 is not in it."""
        try:
            line = (path or MAIN_LINE).read_text(encoding="utf-8").split()
        except (OSError, ValueError):
            return {}
        if FIRST_SAFE not in line or not all(COMMIT.fullmatch(c) for c in line):
            return {}
        last = line.index(FIRST_SAFE)
        return {c: at <= last for at, c in enumerate(line)}

    def _kept_commits(self) -> list | None:
        """The list in the floor's table, read at most every COMMITS_SECONDS; None where there is no table or no list. A
        table that cannot be read just now gives what it last gave."""
        if self.store is None:
            return None
        if self._told is None or self.clock() - self._told[0] >= COMMITS_SECONDS:
            from . import store as stores
            try:
                found = self.store.get(COMMITS_ITEM)
            except stores.StoreError:
                return self._told[1] if self._told else None
            commits = found.value.get("commits") if found is not None else None
            self._told = (self.clock(), None if found is None else commits if isinstance(commits, list) else [])
        return self._told[1]

    def _in_own_copy(self, commit: str) -> str:
        """Without a set: is v0.127.0 (FIRST_SAFE) in the history of `commit`, as this floor's own copy of Open Factory
        Floor knows it (git)? "yes"; "no" (the copy knows the commit, and it is older); or "unknown" (the copy has never
        seen it, or there is no copy, or no git). Only "yes" is remembered: after a `git pull` the copy may know more."""
        if commit in self.known:
            return "yes"
        try:
            done = self.run(["git", "-C", str(CHECKOUT), "merge-base", "--is-ancestor", FIRST_SAFE, commit], capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            return "unknown"
        if done.returncode == 0:
            self.known[commit] = True
            return "yes"
        return "no" if done.returncode == 1 else "unknown"

    def refusal(self, text: str | None) -> str:
        """"" where the builder this workflow file calls takes requests from the page safely; otherwise the one line the
        page says. By its pinned commits only: each must be on the main line this floor's image holds, at v0.127.0 or
        later, or in the set the floor is told besides (FACTORY_BUILDER_COMMITS); with neither, each must have v0.127.0
        in its history in this floor's own copy. Told an empty set (the operator's off switch, or a mistake), the floor
        trusts nothing, its image's line included; so too while the table that may hold that set has never been read, which
        is asked again at the next look. Anything not known is no."""
        pins = self.pinned(text)
        if not pins:
            return OUTDATED
        trusted, line = self.trusted(), self.main_line()
        if self.store is not None and self._told is None:     # (never read: it may be the off switch, so not "told nothing")
            return NOT_READ
        if line and trusted != set():                     # (a commit it does not hold is newer than this floor, or no release of ours)
            left = [p for p in pins if not line.get(p) and p not in (trusted or ())]
            return "" if not left else OUTDATED if all(p in line for p in left) else OUTDATED_OR_UNKNOWN
        if trusted is not None:
            return "" if all(p in trusted for p in pins) else OUTDATED
        said = [self._in_own_copy(p) for p in pins]
        return "" if all(a == "yes" for a in said) else OUTDATED_OR_UNKNOWN if "unknown" in said else OUTDATED

    def new_enough(self, text: str | None) -> bool:
        return not self.refusal(text)

    @staticmethod
    def next_run(text: str | None) -> str:
        """When the builder's workflow runs by itself, in words, where its schedule is one daily or one hourly time
        (the starters' own); "" for anything else, so nothing is said that may not be true."""
        try:
            found = config.read_yaml(text or "")
        except config.ConfigError:
            return ""
        on = (found.get("on", found.get(True)) if isinstance(found, dict) else None) or {}
        times = on.get("schedule") if isinstance(on, dict) else None
        if not isinstance(times, list) or len(times) != 1 or not isinstance(times[0], dict):
            return ""
        parts = str(times[0].get("cron") or "").split()
        if len(parts) != 5 or not parts[0].isdigit() or int(parts[0]) > 59 or parts[2:] != ["*", "*", "*"]:
            return ""
        if parts[1] == "*":
            return f"It also runs by itself each hour, at about {int(parts[0]):02d} minutes past."
        if parts[1].isdigit() and int(parts[1]) <= 23:
            return f"It also runs by itself each day at about {int(parts[1]):02d}:{int(parts[0]):02d} UTC."
        return ""

    def writable(self, gh) -> dict:
        """The repository, read afresh with the person's access: refused unless GitHub lets them write to it now."""
        said = gh.get("")
        if not isinstance(said, dict):
            raise ValueError("the repository could not be read")
        if said.get("archived") is True:
            raise PageRefused(PAGE_ARCHIVED)
        rights = said.get("permissions") if isinstance(said.get("permissions"), dict) else {}
        if not any(rights.get(k) is True for k in ("admin", "maintain", "push")):
            raise PageRefused(NOT_WRITER)
        return said

    def _theirs(self, issue, me: dict) -> bool:
        """Is this one of the person's page requests: an issue (not a pull request) in this repository, opened by
        the account with their numeric id, its body beginning with the door's mark."""
        if not isinstance(issue, dict) or "pull_request" in issue or type(issue.get("number")) is not int:
            return False
        if not str(issue.get("repository_url") or "").lower().endswith(f"/repos/{self.project}".lower()):
            return False
        if type(me.get("id")) is not int or (issue.get("user") or {}).get("id") != me["id"]:
            return False
        return str(issue.get("body") or "").replace("\r\n", "\n").startswith(hoppers.DOOR + "\n")

    def mine(self, gh, me: dict) -> list[dict]:
        """The person's page requests, newest first, from the newest PAGE_LISTED issues they opened, open or closed."""
        login = str(me.get("login") or "")
        if not hoppers.LOGIN.fullmatch(login):
            raise PageRefused("Who you are on GitHub could not be told just now, so nothing was sent.")
        listed = gh.get(f"issues?creator={urllib.parse.quote(login, safe='')}&state=all&sort=created&direction=desc&per_page={PAGE_LISTED}")
        if not isinstance(listed, list):
            raise ValueError("the list of issues could not be read")
        return [i for i in listed if self._theirs(i, me)]

    def _age(self, issue: dict, now: float) -> float | None:
        try:
            made = datetime.datetime.strptime(str(issue.get("created_at") or ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
        except ValueError:
            return None
        return now - made.timestamp()

    def listing(self, gh, projects, cfg, me: dict) -> dict:
        """What the page shows: whether requests can be sent from here, whether this person may send them, and their
        newest requests with where each stands (Door._status). Changes nothing. `cfg`: the factory file, or what reads it.
        (0.160.36) GitHub is asked side by side: first what every list needs, then what the requests found need."""
        with Beside(gh, max_workers=8) as pool:
            return self._listing(gh, projects, cfg, me, pool)

    def _listing(self, gh, projects, cfg, me: dict, pool) -> dict:
        workflow, writable, mine = pool.submit(self.workflow, gh), pool.submit(self.writable, gh), pool.submit(self.mine, gh, me)
        cfg = cfg() if callable(cfg) else cfg
        hopper, wanted, why = self.setup(cfg)
        if hopper is not None:
            text = workflow.result()
            if text is None:
                hopper, why = None, NOT_SWITCHED_ON
            elif (refused := self.refusal(text)):
                hopper, why = None, refused
        if hopper is None:
            return {"ready": False, "why": why, **({"off": True} if why == NOT_SWITCHED_ON else {}), "requests": []}
        try:
            self._branch = str(writable.result().get("default_branch") or "") or None
            may, said = True, ""
        except PageRefused as e:
            may, said = False, str(e)
        found = mine.result()
        shown = []
        if found:
            self._share(gh, pool)
            self._shared.cfg = cfg                       # the factory file the list was asked with: not read again for each change
        held = dict(self._shared.__dict__)

        def status(issue):
            self._shared.__dict__.update(held)           # (what was asked once for the list, in this thread as well)
            try:
                return self._status(gh, wanted, issue, issue["number"], projects)
            except Exception:                            # noqa: BLE001  one that cannot be read says so; the others still show
                return {"status": "not known", "why": "GitHub could not be read for it just now"}
            finally:
                self._unshare()
        try:
            for issue, where in zip(found, pool.map(status, found[:PAGE_SHOWN])):
                shown.append({"number": issue["number"], "title": str(issue.get("title") or ""), "url": f"https://github.com/{self.project}/issues/{issue['number']}",
                              "status": where["status"], "why": where.get("why") or "", **({"stage": where["stage"]} if where.get("stage") else {}),
                              **({"pr": where["pr"], "pr_url": f"https://github.com/{self.project}/pull/{where['pr']}"} if where.get("pr") else {}),
                              "may_cancel": may and where["status"] in ("asked", "being built", "stuck"),
                              **{k: where[k] for k in ("built", "review", "head", "base", "unbin", "resolve") if where.get(k)}})
        finally:
            self._unshare()
        return {"ready": True, "may": may, **({"why": said} if said else {}), "requests": shown,
                **({"branch": self._branch} if getattr(self, "_branch", None) else {})}

    def send(self, gh, projects, cfg: dict, me: dict, title, body, talk: bool = False, agent=None) -> dict:
        """Send one request as the person, with the go-ahead, and start the builder for it when its limits would start
        it now (named by its item, as "Run workflow" with an item number does). {"number", "url", "said", "started"}
        ("not_known" where GitHub did not say whether it opened the issue). PageRefused when nothing was sent.
        `talk` (a conversation first, v0.131.0): opened WITHOUT the go-ahead label, and nothing is started: the go-ahead
        comes with the agreed version (go_ahead). `agent`: the person's own agent that brings it (agents.Sender), which the
        issue says."""
        hopper, wanted, why = self.setup(cfg)
        if hopper is None:
            raise PageRefused(why)
        text = self.workflow(gh)
        if text is None:
            raise PageRefused(NOT_SWITCHED_ON)
        refused = self.refusal(text)
        if refused:
            raise PageRefused(refused)
        asked, why = well_formed({"hopper": PAGE_HOPPER, "title": title, "body": body if body is not None else "", "from": "page", "id": "page"})
        if asked is None:
            raise PageRefused(why)
        repo = self.writable(gh)
        if not self.sending.acquire(blocking=False):
            raise PageRefused("Your last request is still being sent. Wait for its answer, then look under Your requests.")
        try:
            now = self.clock()
            self.sent = {t: v for t, v in self.sent.items() if now - v[0] < PAGE_AGAIN}
            name = issue_title(asked["title"])
            if name in self.sent:
                return self._already(self.sent[name][1])
            found = self.mine(gh, me)
            same = next((i for i in found if str(i.get("title") or "") == name and (lambda age: age is not None and age < PAGE_AGAIN)(self._age(i, now))), None)
            if same is not None:
                return self._already(same["number"])
            words = carried_words(issue_body(me["login"], asked["body"]))
            same = next((i for i in found if i.get("state") == "open" and str(i.get("title") or "") == name and carried_words(i.get("body")) == words), None)
            if same is not None:
                raise PageRefused(f"You have sent this already, and it is still in operation: request {same['number']}. Nothing was sent.")
            full = self._full(gh, projects, wanted, agent is not None)
            if full:
                raise PageRefused(full)
            go = str(wanted["builder"]["go"])
            sentence = f"This request was sent by `{me['login']}` from the Request page of the project's factory floor. What follows is their words."
            if agent is not None:
                sentence = AGENT_SENT.format(who=me["login"], agent=agent.label)
            self.sent[name] = (now, None)            # from here on a second press is "already sent", whatever GitHub answers
            try:
                made = json.loads(post_once(gh, "issues", {"title": name, "body": issue_body(me["login"], asked["body"], kind=PERSON, person_merges=True, sentence=sentence),
                                                           "labels": [hopper["label"], *([] if talk else [go])]}))
            except urllib.error.HTTPError as e:
                if e.code >= 500:
                    return self._not_known()
                self.sent.pop(name, None)
                raise PageRefused("GitHub refused to open the issue, so nothing was sent.") from None
            except (urllib.error.URLError, OSError, ValueError):
                return self._not_known()
            number = made.get("number") if isinstance(made, dict) else None
            if type(number) is not int:
                return self._not_known()
            self.sent[name] = (now, number)
        finally:
            self.sending.release()
        back = None
        for _ in range(2):
            try:
                back = gh.get(f"issues/{number}")
                break
            except Exception:                            # noqa: BLE001
                back = None
        if isinstance(back, dict) and isinstance(back.get("body"), str) and not hoppers.came_through_door(back):
            try:
                post_once(gh, f"issues/{number}", {"state": "closed", "state_reason": "not_planned"}, method="PATCH")
            except Exception:                            # noqa: BLE001
                pass
            raise PageRefused(UNMARKED[1]["error"])
        try:
            projects.histories[self.project].note({"when": datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                                   "request": number, "step": "requested", "source": "the Request page" if agent is None else f"{me['login']}'s agent ({agent.label})", "hopper": hopper["id"],
                                                   "kind": PERSON, "by": me["login"]})
            projects.histories[self.project].save()
        except Exception:                                # noqa: BLE001 - the issue is open; the history is a picture of it
            pass
        said = {"number": number, "url": f"https://github.com/{self.project}/issues/{number}", "started": False}
        if talk:
            return {**said, "talk": True, "said": "Sent. The factory is reading it."}
        if not isinstance(back, dict):
            return {**said, "said": "Sent, but it could not be read back just now, so nothing was started: look under Your requests."}
        return {**said, **self.start_now(gh, projects, back, go, str(repo.get("default_branch") or "main"), text)}

    def start_now(self, gh, projects, back: dict, go: str, branch: str, text) -> dict:
        """For a request with the go-ahead, as read back (`back`): start the builder for it by name when its limits would
        start it now; otherwise nothing, said. {"started", "said"}. Only a start GitHub took is said as started."""
        number, said = back["number"], {"started": False}
        later = self.next_run(text)
        if go.lower() not in hoppers._labels(back):
            return {**said, "said": "Sent. GitHub did not keep its go-ahead label, so it waits for a person to give it one."}
        limit = self.limit_for(self._builder_limit(gh, projects), hoppers.requester(back))
        if limit is None:
            return {**said, "said": " ".join(["Sent. Whether the builder is free could not be read just now, so yours starts at its next run.", later]).strip()}
        if limit:
            return {**said, "said": " ".join(["Sent. The builder is busy; yours starts when it is next free.", later]).strip()}
        try:
            # Named by its item: the builder builds this request and no other (builder.pick with `only`, which asks
            # the same limits again, and a held requester's too). Only this answer is ever said as "started".
            post_once(gh, f"actions/workflows/{BUILDER_START}/dispatches", {"ref": branch, "inputs": {"item": str(number)}})
        except Exception:                                # noqa: BLE001
            return {**said, "said": " ".join(["Sent. The builder could not be started from here just now, so yours starts at its next run.", later]).strip()}
        return {**said, "started": True, "said": "Sent. The builder has started on it."}

    def _already(self, number: int | None) -> dict:
        if number is None:
            return {"already": True, "started": False, "said": "Already sent a moment ago: look under Your requests."}
        return {"already": True, "number": number, "url": f"https://github.com/{self.project}/issues/{number}", "started": False,
                "said": "Already sent a moment ago: look under Your requests."}

    @staticmethod
    def _not_known() -> dict:
        return {"not_known": True, "started": False, "said": "Sent, but we could not tell whether GitHub opened it: look under Your requests."}

    def theirs_built(self, gh, me: dict, number: int) -> dict:
        """One of the person's requests, and the open pull request built for it: (asked afresh) PageRefused otherwise."""
        self.writable(gh)
        try:
            issue = gh.get(f"issues/{number}")
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                raise PageRefused("That is not one of your requests.") from None
            raise
        if not self._theirs(issue, me):
            raise PageRefused("That is not one of your requests.")
        opened = next((p for p in self._built(gh, number) if p.get("state") == "open"), None)
        if opened is None:
            raise PageRefused("Nothing built for that request is open now: there is nothing to send back.")
        return opened

    @staticmethod
    def _pr_at(gh, number: int, head: str, default: str) -> dict:
        """Pull request `number` read now, and refused unless it is open, into the repository's default branch (the
        builder's own rule for its change: built_change), and at exactly `head`. Every read of it is held to these."""
        pr = gh.get(f"pulls/{number}")
        if not isinstance(pr, dict) or pr.get("state") != "open":
            raise PageRefused("That change is not open now: look again.")
        if not default or ((pr.get("base") or {}).get("ref")) != default:
            raise PageRefused("That change is not into this project's main branch now, so nothing was done: look at it on GitHub.")
        if str(((pr.get("head") or {}).get("sha")) or "").lower() != head:
            raise PageRefused(NEWER)
        return pr

    def fresh_change(self, gh, projects, cfg: dict, me: dict, number: int, head, merging: bool) -> dict:
        """One of the person's requests' built change, read afresh from GitHub there and then (its pull request, its
        history, its checks and, to merge, whether GitHub can merge it), as the floor's deciding reads a change, for
        the head the page showed and no other: PageRefused when it has a newer version, or is not at the point asked."""
        if not (isinstance(head, str) and re.fullmatch(r"[0-9a-f]{40}", head)):
            raise PageRefused("Which version of that change you were shown is not known: look again.")
        listed = self.theirs_built(gh, me, number)
        default = str((gh.get("") or {}).get("default_branch") or "")
        pr = self._pr_at(gh, listed["number"], head, default)
        now = head
        if merging and pr.get("mergeable") is None:
            # GitHub works out whether it can be merged only when asked: asked once more after a second, so that the
            # person need not press again. Every read of the pull request is held to the same checks (_pr_at).
            self.sleep(1)
            pr = self._pr_at(gh, listed["number"], head, default)
        change = self._change(gh, projects, pr, merging)
        try:
            label = ((hoppers.settings(cfg) or {}).get("bin") or {}).get("label")
        except hoppers.HopperError:
            label = None
        if label and label.lower() in (change.get("labels") or []):
            raise PageRefused("That change is in the bin: take it out of the bin first.")
        if merging:
            stage, _ = self._stage(change, pr, cfg)
            if stage != "ready":
                raise PageRefused("That change has not passed everything it must: it is not ready to merge now.")
            if pr.get("mergeable") is not True:
                raise PageRefused("GitHub cannot say that this change can be merged just now: look again in a moment.")
        return {"number": pr["number"], "draft": bool(pr.get("draft")), "stands": change.get("stands"), "clashes": pr.get("mergeable") is False,
                "tests": change.get("tests"), "labels": change.get("labels") or [], "head": now, "review_skipped": bool(change.get("review_skipped")),
                "author": ((pr.get("user") or {}).get("login")), "base": default}

    def may_talk(self, gh, me: dict, value: dict) -> None:
        """May this person read and add to this conversation? The person who began it, and people GitHub lets WRITE
        to the project now (asked afresh, kept for a minute): nobody else, so that drafts are never public. PageRefused."""
        if type(me.get("id")) is int and (value.get("by") or {}).get("id") == me["id"]:
            return
        now, held = self.clock(), self._writers.get(me.get("id"))
        if held is None or now - held[0] > 60:
            try:
                self.writable(gh)
                held = (now, True)
            except PageRefused:
                held = (now, False)
            self._writers[me.get("id")] = held
        if not held[1]:
            raise PageRefused("That conversation is for the person who began it, and people who can change this project.")

    def go_ahead(self, gh, projects, cfg: dict, me: dict, talks, number: int, version, digest) -> dict:
        """Go ahead with agreed version `version`, which the page showed as `digest` (SHA-256 of its text): only for
        somebody GitHub lets write now, and only when both match the floor's own snapshot. Then, as that person: the
        issue's body becomes that version (quoted as the door quotes, the request as first sent below it), the go-ahead
        label is put on, and the builder is started for it by name as for any request with the go-ahead."""
        if type(version) is not int or not (isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise PageRefused("Which version you were shown is not known: look again.")
        repo = self.writable(gh)
        hopper, wanted, why = self.setup(cfg)
        if hopper is None:
            raise PageRefused(why)
        go = str(wanted["builder"]["go"])
        issue = gh.get(f"issues/{number}")
        if not isinstance(issue, dict) or issue.get("state") != "open" or "pull_request" in issue or not hoppers.came_through_door(issue):
            raise PageRefused("That request is not open now.")
        if go.lower() in hoppers._labels(issue):
            raise PageRefused("That request has the go-ahead already.")
        value = talks.read(number)
        if value is None:
            raise PageRefused("There is no conversation for that request.")
        if value["state"] == "agreed" and (value.get("agreed") or {}).get("n") != version:
            raise PageRefused("Another version of this request was agreed already.")
        shown = next((v for v in value["versions"] if v["n"] == version), None)
        if shown is None or shown["digest"] != digest:
            raise PageRefused("This version has changed: look again.")
        brief = next((t["text"] for t in value["turns"] if t["who"] == "person"), "")
        author = str(((issue.get("user") or {}).get("login")) or "")
        text = shown["text"] + "\n\n(The request as it was first sent, for reference:)\n\n" + brief
        if len(text) > BODY or not whole(text):
            raise PageRefused("The agreed version and the request together are longer than an issue can hold. Ask for a shorter version.")
        sentence = (f"This request was sent by `{author}` from the Request page of the project's factory floor and talked over with the factory. "
                    f"What follows is version {version}, as `{me['login']}` agreed it, then the request as first sent: their words.")
        body = issue_body(author, text, kind=PERSON, person_merges=True, sentence=sentence)

        def agree(held):
            # Once: a second press, or another person's, is refused here; except the same version again, while the request
            # still has no go-ahead (checked above), which finishes a Go ahead that stopped half-way.
            if held["state"] != "open" and (held.get("agreed") or {}).get("n") != version:
                raise TalkError("That conversation has been agreed already.")
            held.update(state="agreed", agreed={"n": version, "by": me["login"], "at": self.clock()})
            return held
        talks._change(number, agree)
        same = lambda back: isinstance(back, dict) and str(back.get("body") or "").replace("\r\n", "\n").strip() == body.strip()      # noqa: E731
        try:
            post_once(gh, f"issues/{number}", {"body": body}, method="PATCH")
            back = gh.get(f"issues/{number}")
            if not same(back):
                raise ValueError("not as written")
            post_once(gh, f"issues/{number}/labels", {"labels": [go]})
            back = gh.get(f"issues/{number}")
        except Exception:                                # noqa: BLE001
            # Looked at once more: GitHub may have done it all and only its answer was lost. Otherwise the conversation
            # is open again, and nothing was started.
            try:
                back = gh.get(f"issues/{number}")
            except Exception:                            # noqa: BLE001
                back = None
            if not (same(back) and go.lower() in hoppers._labels(back)):
                talks._change(number, lambda held: {**held, "state": "open", "agreed": None})
                raise PageRefused("The agreed version could not be written to the request just now, so nothing was started. Try again.") from None
        return {"number": number, "version": version, **self.start_now(gh, projects, back, go, str(repo.get("default_branch") or "main"), self.workflow(gh))}

    # ── words about the work, while it is built and after (v0.160.41) ─────────────────────────────────────────
    def _their_request(self, gh, me: dict, number: int) -> dict:
        try:
            issue = gh.get(f"issues/{number}")
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                raise PageRefused("That is not one of your requests.") from None
            raise
        if not self._theirs(issue, me):
            raise PageRefused("That is not one of your requests.")
        return issue

    def add_words(self, gh, me: dict, number: int, text, agent=None) -> dict:
        """The person's words added to their own request, as them: at the end of its issue, quoted as the door quotes, under a line that says who
        and when. The builder reads the whole issue each time it builds, so its next version has them. `agent`: the person's own agent that brings them,
        which the next line says. -> the issue as it was."""
        if not isinstance(text, str) or not text.strip():
            raise PageRefused("Say something first.")
        if len(text) > TALK_MESSAGE:
            raise PageRefused(f"A message is at most {TALK_MESSAGE:,} characters.")
        self.writable(gh)
        issue = self._their_request(gh, me, number)
        if issue.get("state") != "open":
            raise PageRefused("That request is finished: send a new one.")
        when = datetime.datetime.fromtimestamp(self.clock(), datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        rows = quoted(text.strip())
        body = str(issue.get("body") or "").replace("\r\n", "\n").rstrip() + "\n\n" + "\n".join([ADDED.format(who=me["login"], when=when), *([AGENT_ADDED.format(agent=agent.label)] if agent is not None else []), "", *rows]) + "\n"
        if CUT in rows or len(body) > WHOLE:
            raise PageRefused("The request and what was added to it are as long as an issue can hold. Send a new request.")
        if any(hoppers.DOOR_CUT_BEFORE.fullmatch(row) for row in rows):
            raise PageRefused("The builder would take one line of that as a request that was cut short. Say it another way.")
        try:
            post_once(gh, f"issues/{number}", {"body": body}, method="PATCH")
        except Exception:                                # noqa: BLE001  GitHub may have done it, and only its answer was lost: looked at once
            back = gh.get(f"issues/{number}")
            if str((back or {}).get("body") or "").replace("\r\n", "\n").strip() != body.strip():
                raise PageRefused("GitHub did not take it, so nothing was sent. Try again in a moment.") from None
        return issue

    def story(self, gh, cfg, me: dict, number: int) -> list[dict]:
        """What was said about one of the person's requests, oldest first: {"who": "person", "builder" or "review", "at", "text"}, with "by" for a
        person and "verdict" for a review. Read from GitHub: what was added to the issue, and the comments of the pull request built for it. `cfg`: what reads
        the factory file, asked beside the rest (as `listing`)."""
        from . import review_gate, status
        with Beside(gh, max_workers=2) as pool:
            issue, built = pool.submit(self._their_request, gh, me, number), pool.submit(self._built, gh, number)
            cfg = cfg()
            said, built = added(issue.result().get("body")), built.result()
        pr = next((p for p in built if p.get("state") == "open"), None) or next((p for p in built if p.get("merged_at")), None)
        if pr is None:
            return said
        words = built_words(pr.get("body"))
        if words["did"]:
            said.append({"who": "builder", "at": str(pr.get("created_at") or ""), "text": "\n".join(words["did"])})
        review = cfg.get("review") if isinstance(cfg.get("review"), dict) else {}
        try:
            comments = review_gate.trust_writers(gh, gh.pages(f"issues/{pr['number']}/comments", 300), review.get("automatic"), lambda c: True)
        except urllib.error.HTTPError as e:              # (who may write is not told to everybody who may read: then the rest shows without them)
            e.close()
            comments = []
        for one in comments:
            body, by = str(one.get("body") or "").replace("\r\n", "\n"), one.get("user") or {}
            marker, at = review_gate.parse_marker(body), {"at": str(one.get("created_at") or "")}
            if marker and one.get("author_association") in (*review_gate.TRUSTED_ASSOCIATIONS, review_gate.AUTOMATIC):
                short = "\n".join(status.in_short(body))
                if f"\nSent back by @{by.get('login')}, who looked at this change" in body:      # (decide.send_back: a person's own words)
                    said.append({"who": "person", "by": by["login"], **at, "text": short, "back": True})
                else:
                    said.append({"who": "review", **at, "text": short, "verdict": "passed" if marker[1] == "pass" else "sent it back"})
            elif by.get("type") == "Bot" and "\nWhat it says it changed (its own words):\n" in body:      # (builder.record_again)
                words = built_words(body.replace("What it says it changed (", "What it says it did (", 1))
                said.append({"who": "builder", **at, "text": "\n".join(words["did"])})
        return sorted(said, key=lambda one: one["at"])

    def start_revision(self, gh, number: int, branch: str) -> str:
        """After a send-back from the page: the builder started for this item by name (it revises its own pull request,
        and only within the builds its request may use), unless a run for it is going already. Words to show."""
        if self._building(gh, number) == "item":
            return "Sent back with your words. The builder is already working on it."
        try:
            post_once(gh, f"actions/workflows/{BUILDER_START}/dispatches", {"ref": branch or "main", "inputs": {"item": str(number)}})
        except Exception:                                # noqa: BLE001
            return "Sent back with your words. The builder could not be started from here just now, so its next run takes it up."
        return "Sent back with your words. The builder has started on a new version."

    def cancel(self, gh, cfg: dict, me: dict, number: int) -> dict:
        """Cancel one of the person's own requests, at any stage before it is done (as an owner's key may), by the
        door's own way (Door._cancel). Their right to write is asked afresh first. PageRefused otherwise."""
        self.writable(gh)
        try:
            issue = gh.get(f"issues/{number}")
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                raise PageRefused("That is not one of your requests.") from None
            raise
        if not self._theirs(issue, me):
            raise PageRefused("That is not one of your requests.")
        try:
            wanted = hoppers.settings(cfg) or {}
        except hoppers.HopperError:
            wanted = {}
        code, body, _ = self._cancel(gh, wanted, issue, number, {"kind": "own"})
        if code != 200:
            raise PageRefused(body["error"])
        return body


# ── the conversation before building (v0.131.0) ──────────────────────────────────────────────────────────────────
# The floor's side of it: the conversation kept in the floor's store, each reply sealed when it is done, each version
# the factory proposes a numbered snapshot, and Go ahead writing exactly the version the page showed. Who answers is
# AN ENGINE, behind one narrow seam (Engine, below); none ships, so the conversation is off unless one is fitted.
TALK_DAYS = 30                   # a conversation is kept this long after its last change, then it is gone
TALK_REPLIES = 8                 # the factory's replies in one conversation, at most
TALK_MESSAGE = 4000              # characters of one message of a person's
TALK_PIECE = 2000                # characters of one piece of a reply, as the engine hands it over
TALK_REPLY = 20000               # characters of one reply, in all its pieces
TALK_WHOLE = 100_000             # characters of a whole conversation
TALK_STALE = 120                 # seconds a reply may be open with no piece before it is closed as cut short
NOT_ON = "The conversation is not switched on on this floor: send the request as it is, and the builder starts it."
TALK_GONE = "The conversation could not be read just now, so nothing was done. Try again in a moment."


ADDED = "Added from the Request page by `{who}` on {when} UTC:"
ADDED_SEEN = re.compile(r"Added from the Request page by `([A-Za-z0-9_-]{1,80})` on (\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d) UTC:")

# What says that a person's own agent did it (agents.py). The name is the person's for it, held to agents.LABEL: it can carry no mention, link or mark.
AGENT_SENT = "This request was sent by `{who}`'s agent ({agent}), for them, through the project's factory floor. What follows is the agent's words."
AGENT_ADDED = "Written by their agent ({agent})."
AGENT_ADDED_SEEN = re.compile(r"Written by their agent \(([A-Za-z0-9 .-]{1,30})\)\.")


def unquoted(rows: list[str]) -> str:
    """Quoted rows as the lines they were: a row that was filled to its end goes on in the next."""
    return "".join(carried([row])[0] + ("" if len(row) > ROW_MOST - 6 else "\n") for row in rows if row.startswith(">")).strip()


def carried_words(body) -> str:
    """A request's own words, read back from its issue: the quoted rows before anything was added."""
    lines = str(body or "").replace("\r\n", "\n").split("\n")
    end = next((i for i, line in enumerate(lines) if ADDED_SEEN.fullmatch(line)), len(lines))
    return unquoted(lines[:end])


def added(body) -> list[dict]:
    """What was added to a request (Page.add_words), read back: a quoted row never looks like the line that says who and when."""
    found, lines = [], str(body or "").replace("\r\n", "\n").split("\n")
    for line in lines:
        seen = ADDED_SEEN.fullmatch(line)
        if seen:
            found.append({"who": "person", "by": seen[1], "at": f"{seen[2]}T{seen[3]}Z", "text": []})
        elif found and not found[-1]["text"] and (by := AGENT_ADDED_SEEN.fullmatch(line)):
            found[-1]["by"] += f"'s agent ({by[1]})"
        elif found:
            found[-1]["text"].append(line)
    return [{**one, "text": unquoted(one["text"])} for one in found]


class Reply:
    """What an engine is handed for one reply: the conversation so far (`history`), to read, and three functions to
    answer with, made by the floor for this one reply. It holds nothing else: not the store, not GitHub."""

    work = False                     # True: about work already under way (Answers), not a request still being talked over

    def __init__(self, history: list[dict], piece, done, failed):
        self.history, self._piece, self._done, self._failed = history, piece, done, failed

    def piece(self, text: str) -> bool:
        """Some more of the reply's words. False when the floor will take no more (the reply is sealed, or too long)."""
        return self._piece(text)

    def done(self, proposal: str | None = None, why: dict | None = None) -> bool:
        """The reply is complete. `proposal`: the version of the request the factory now proposes to build, in full, or
        None. The floor seals the reply and numbers the proposal as a snapshot; nothing may change either after. `why`: something
        went wrong on the way that the person is told beside it ({"said", "status", "words"}: ours, and the service's own)."""
        return self._done(proposal, why) if why else self._done(proposal)

    def failed(self, why: dict | None = None, proposal: str | None = None) -> bool:
        """The engine could not answer. The reply is closed as cut short, with `why` as above, or in the floor's own words. `proposal`:
        a version that may be gone ahead with all the same."""
        return self._failed(why, proposal) if why or proposal else self._failed()


class Engine:
    """THE SEAM. An engine is anything with `begin(reply)`: it is asked to write one reply (a `Reply`), must return at
    once, and answers later through the Reply (piece, done, failed), from any thread or any copy of the floor that
    holds the same store. `reply.history` is the conversation so far: [{"who": "person" or "factory", "text"}], the
    person's brief first. The floor bounds everything it is handed (TALK_*); an engine's own bounds are its own."""

    def begin(self, reply: Reply) -> None:  # pragma: no cover - an engine fits this
        raise NotImplementedError


class Talks:
    """The conversations of one project, in a store with conditional writes (store.py). Every change is one
    compare-and-set of the conversation's one record, so two copies of the floor, or a page and an engine, never lose
    each other's writes. A store that cannot be read or written refuses (TalkError), and nothing is done."""

    def __init__(self, store, project: str, clock=time.time):
        self.store, self.project, self.clock = store, project, clock

    def key(self, number: int) -> str:
        return f"talk/{self.project.lower()}/{int(number)}"

    def _until(self) -> float:
        return self.clock() + TALK_DAYS * 86400

    def read(self, number: int) -> dict | None:
        from . import store as stores
        try:
            held = self.store.get(self.key(number))
        except stores.StoreError:
            raise TalkError(TALK_GONE) from None
        return held.value if held is not None else None

    def _change(self, number: int, how) -> dict:
        """Apply `how(value) -> value` to the conversation, compare-and-set, a few tries. TalkError on a refusal."""
        from . import store as stores
        for _ in range(8):
            try:
                held = self.store.get(self.key(number))
                if held is None:
                    raise TalkError("There is no conversation for that request.")
                value = how(json.loads(json.dumps(held.value)))
                if self.store.put_if(self.key(number), value, held.version, self._until()) is not None:
                    return value
            except stores.StoreError:
                raise TalkError(TALK_GONE) from None
        raise TalkError(TALK_GONE)

    def reply_for(self, number: int, turn: int, history: list[dict]) -> Reply:
        """The three functions an engine answers one reply with, and nothing more (the engine never holds the store)."""
        count = [0]

        def piece(text):
            count[0] += 1
            return self.piece(number, turn, count[0], text)
        return Reply(history, piece, lambda proposal=None, why=None: self.done(number, turn, proposal, why=why),
                     lambda why=None, proposal=None: self.done(number, turn, proposal, failed=True, why=why))

    def reply_to(self, number: int, turn: int, value: dict) -> Reply:
        """Reply `turn` of this conversation, with what was said before it."""
        return self.reply_for(number, turn, [{"who": t["who"], "text": t["text"]} for t in value["turns"][:turn]])

    def reserve(self, me: dict) -> None:
        """Before anything is opened: show that the store can be written now. TalkError where it cannot."""
        from . import store as stores
        try:
            self.store.count(f"talk-ready/{self.project.lower()}/{int(me['id'])}", 1, self.clock() + 3600)
        except stores.StoreError:
            raise TalkError(TALK_GONE) from None

    def begin(self, number: int, me: dict, brief: str) -> dict:
        """A conversation on request `number`, its brief as the first message (`reserve` went before). One
        conversation for a request."""
        from . import store as stores
        try:
            value = {"request": int(number), "by": {"login": me["login"], "id": me["id"]}, "began": self.clock(), "turns": [], "versions": [], "state": "open"}
            if self.store.put_new(self.key(number), value, self._until()) is None:
                raise TalkError("There is already a conversation for that request.")
        except stores.StoreError:
            raise TalkError(TALK_GONE) from None
        return self.say(number, me, brief, first=True)

    def say(self, number: int, me: dict, text, first: bool = False) -> dict:
        """The person's message, and a new reply opened for the factory to write. Refused while a reply is being written,
        once the conversation is agreed, or past its bounds."""
        if not isinstance(text, str) or not text.strip():
            raise TalkError("Say something first.")
        if len(text) > (BODY if first else TALK_MESSAGE):
            raise TalkError(f"A message is at most {TALK_MESSAGE:,} characters.")

        def how(value):
            self._close_stale(value)
            turns = value["turns"]
            if value["state"] != "open":
                raise TalkError("This conversation is finished: its version has been agreed.")
            if turns and turns[-1]["who"] == "factory" and not turns[-1]["sealed"]:
                raise TalkError("The factory is still answering. Wait for its answer.")
            if sum(1 for t in turns if t["who"] == "factory") >= TALK_REPLIES:
                raise TalkError(f"This conversation has had its {TALK_REPLIES} answers. Go ahead with the version proposed, or send a new request.")
            if sum(len(t["text"]) for t in turns) + len(text) > TALK_WHOLE:
                raise TalkError("This conversation is as long as one may be. Go ahead with the version proposed, or send a new request.")
            turns.append({"who": "person", "text": text, "by": me["login"], "at": self.clock(), "sealed": True})
            turns.append({"who": "factory", "text": "", "at": self.clock(), "last": self.clock(), "sealed": False, "pieces": 0})
            return value
        return self._change(number, how)

    def _close_stale(self, value: dict) -> None:
        last = value["turns"][-1] if value["turns"] else None
        if last and last["who"] == "factory" and not last["sealed"] and self.clock() - last.get("last", last["at"]) > TALK_STALE:
            last.update(sealed=True, cut=True)

    def piece(self, number: int, turn: int, n: int, text) -> bool:
        if not isinstance(text, str) or len(text) > TALK_PIECE:
            return False
        ok = []

        def how(value):
            turns = value["turns"]
            if not (0 <= turn < len(turns)) or turns[turn]["who"] != "factory" or turns[turn]["sealed"] or n != turns[turn]["pieces"] + 1 \
                    or len(turns[turn]["text"]) + len(text) > TALK_REPLY:
                ok.append(False)
                return value
            turns[turn].update(text=turns[turn]["text"] + text, pieces=n, last=self.clock())
            ok.append(True)
            return value
        try:
            self._change(number, how)
        except TalkError:
            return False
        return ok[-1] if ok else False

    def done(self, number: int, turn: int, proposal, failed: bool = False, why: dict | None = None) -> bool:
        ok = []

        def how(value):
            turns = value["turns"]
            if not (0 <= turn < len(turns)) or turns[turn]["who"] != "factory" or turns[turn]["sealed"]:
                ok.append(False)
                return value
            turns[turn].update(sealed=True, **({"cut": True} if failed else {}), **({"why": why} if why else {}))
            if isinstance(proposal, str) and proposal.strip() and len(proposal) <= BODY:
                # The snapshot: numbered, taken now, never changed. Go ahead names it, with a digest of what was shown.
                value["versions"].append({"n": len(value["versions"]) + 1, "text": proposal, "turn": turn,
                                          "digest": hashlib.sha256(proposal.encode("utf-8")).hexdigest()})
            ok.append(True)
            return value
        try:
            self._change(number, how)
        except TalkError:
            return False
        return ok[-1] if ok else False

    def view(self, value: dict, turn: int = 0, at: int = 0) -> dict:
        """What the page is given: every turn from `turn` on, the first of them from character `at`, and the proposed
        versions; so that a short poll carries only what is new."""
        self._close_stale(value)
        turns = [dict(t) for t in value["turns"]]
        out = []
        for i, t in enumerate(turns):
            if i < turn:
                continue
            text = t["text"][at:] if i == turn else t["text"]
            out.append({"i": i, "who": t["who"], "text": text, "from": at if i == turn else 0, "sealed": bool(t["sealed"]),
                        **({"cut": True} if t.get("cut") else {}), **({"why": t["why"]} if t.get("why") else {}), **({"by": t["by"]} if t.get("by") else {})})
        return {"state": value["state"], "turns": out, "count": len(turns),
                "versions": [{"n": v["n"], "text": v["text"], "digest": v["digest"]} for v in value["versions"]],
                **({"agreed": value["agreed"]} if value.get("agreed") else {})}


class Answers(Talks):
    """What the factory answers, where an AI key works, to what a person says of work under way (the page's message box). Their words are on
    the request itself (Page.add_words): this keeps only what was asked and answered, in the same bounds as a conversation."""

    def key(self, number: int) -> str:
        return f"work/{self.project.lower()}/{int(number)}"

    def ask(self, number: int, me: dict, text: str, about: str) -> dict:
        """`about`: the request and what was said of it until now, for the engine to read. TalkError past a bound: then there is no answer."""
        from . import store as stores
        if self.read(number) is None:
            self.reserve(me)
            try:
                self.store.put_new(self.key(number), {"request": int(number), "by": {"login": me["login"], "id": me["id"]}, "began": self.clock(), "turns": [], "versions": [],
                                                      "state": "open"}, self._until())
            except stores.StoreError:
                raise TalkError(TALK_GONE) from None
        self._change(number, lambda value: {**value, "about": about[:BODY]})
        return self.say(number, me, text)

    def reply_to(self, number: int, turn: int, value: dict) -> Reply:
        reply = super().reply_to(number, turn, value)
        reply.history.insert(0, {"who": "person", "text": value.get("about") or ""})
        reply.work = True
        return reply

    def done(self, number: int, turn: int, proposal, failed: bool = False, why: dict | None = None) -> bool:
        return super().done(number, turn, None, failed, why)      # (nothing is proposed here)

    def told(self, value: dict | None, last: bool = False) -> list[dict]:
        """The answers, for the thread: all, or only the newest."""
        if value is None:
            return []
        self._close_stale(value)
        found = [{"who": "factory", "at": datetime.datetime.fromtimestamp(t["at"], datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "text": t["text"], "sealed": bool(t["sealed"]),
                  **({"cut": True} if t.get("cut") else {}), **({"why": t["why"]} if t.get("why") else {})} for t in value["turns"] if t["who"] == "factory"]
        return found[-1:] if last else found


class TalkError(Exception):
    """Nothing was done, and why, in words safe to show."""


# ── the command ────────────────────────────────────────────────────────────────────────────────────────────────────
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Keys for the request door (docs/REQUESTS.md).")
    steps = parser.add_subparsers(dest="what", required=True)
    key = steps.add_parser("key", help="make, list or revoke a key")
    key.add_argument("action", choices=("new", "list", "revoke"))
    key.add_argument("--project", required=True, help="OWNER/REPO")
    key.add_argument("--label", default=None, help="a name for the key, such as zapier-form (new, revoke)")
    key.add_argument("--keep", default=None, help="where the app keeps things, if it was started with --keep")
    key.add_argument("--kind", default=None, choices=MADE_KINDS,
                     help="new: ordinary (a program's) or agent (an agent's), whose requests wait for a person's go-ahead; or own (the owner's: "
                          "its requests are given the go-ahead and built, so keep it as you keep a deploy credential)")
    merging = key.add_mutually_exclusive_group()
    merging.add_argument("--person-merges", dest="person_merges", action="store_const", const=True, default=None,
                         help="new: a person merges what is built from its requests (the default)")
    merging.add_argument("--merges-by-itself", dest="person_merges", action="store_const", const=False,
                         help="new: what is built from its requests may merge by itself, as factory.yml's merge_by_itself says")
    key.add_argument("--per-day", type=int, default=None, help=f"new: requests a day, 1 to {PER_DAY_MOST} (no limit by the day unless said)")
    key.add_argument("--builds", type=int, default=None, help=f"new: builds a request may use, 1 to {BUILDS_MOST} (the project's bin.sent_back unless said, and never more)")
    args = parser.parse_args(argv)
    if args.action != "new" and (args.kind, args.per_day, args.builds, args.person_merges) != (None, None, None, None):
        print(f"--kind, --per-day, --builds, --person-merges and --merges-by-itself are for making a key (key new), not for key {args.action}. To change what a key may do, "
              "revoke it and make another.", file=sys.stderr)
        return 2
    try:
        place = place_for(args.project, args.keep)
        if args.action == "new":
            made = new_key(place, args.label or "", kind=args.kind or "ordinary", per_day=args.per_day, builds=args.builds,
                           person_merges=PERSON_MERGES_DEFAULT if args.person_merges is None else args.person_merges)
            print(made)                                  # the key, once, and nothing else on standard output
            print(f"Made key {args.label} for {args.project}. It is shown this once: put it in the tool that will send requests, as a secret. "
                  "Only its hash is kept.", file=sys.stderr)
        elif args.action == "list":
            keys = keys_of(place)
            for k in keys:
                kind = "own (the owner's: its requests are given the go-ahead)" if k["kind"] == "own" else k["kind"]
                day = f"{k['per_day']} a day" if k["per_day"] is not None else "no day's allowance (the hour's applies)"
                print(f"{k['label']}  {kind}, {day}, "
                      f"{str(k['builds']) + ' builds' if k['builds'] else 'builds as the project allows'}, "
                      f"{'a person merges' if k['person_merges'] else 'may merge by itself'}, made {k.get('made') or 'at an unknown time'}")
            if not keys:
                print(f"{args.project} has no keys.")
        else:
            if not args.label:
                raise IntakeError("Which key? Give its --label.")
            print(f"Revoked {args.label}: it is refused from now on." if revoke(place, args.label) else f"{args.project} has no key labelled {args.label}.")
    except (IntakeError, keep.KeepError) as e:
        print(str(e), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
