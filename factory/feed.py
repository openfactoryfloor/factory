"""The feed: what GitHub's deliveries say of a project, cut to the fields the stored copy keeps, in a table of its own
(`--feed`, docs/SERVERLESS.md, "The feed").

The receiver (github_events.py) writes rows here, and the floor folds them into the stored copy (copied.py). With `shadow`
it only COMPARES what that makes with what GitHub then says, and nothing is shown from the feed. With `on` the page is
drawn from it first (`shown`), while GitHub is asked; `on` is refused without the proof of the shadow (`short_of`). Either
way nothing is decided from it.

THE RULE. A delivery alone may make a change look worse or the same. Anything that makes it look better (passed,
reviewed, the builder's word, ready to merge, the go-ahead given) is shown only after GitHub has been asked about that
very thing. So a row may change only what is on PATCHES, and `fold` refuses it wherever there is a doubt. What is
refused, and every other delivery, is a NEED: a number to ask GitHub about.

WHAT IS KEPT, in the feed's own table. N is GitHub's number for the repository.

    fed/N        of      [the project's name in small letters, whether it is public], as the delivery said
                 rows    what the deliveries said, each one of PATCHES, with `i`: a number of its own, later ones higher
                 needs   {"changes" | "requests" | "comments" | "commits" | "runs": [[number, i]]}, numbers only
                 told    {kind of delivery: how many}, since the floor last took them
                 minute, hour    [when it began, how many were kept since]
                 missed  when one could not be kept, or null. An item just made says so too: what came before it is not known
    counted/I    {"taken": [[minute, how many]]}: what the receiver has taken of installation I's share of any hour (FOR_ONE)
    account/A, accounts    which projects of each account have anything here: removal.py
    watched/N    {"at": seconds}: when somebody GitHub lets in, who may write, last had the project read here, to the day

A row holds titles, labels, states, usernames, numbers, times, commit ids, branch names, a fork's name and links, and the factory's own
marks: never a description, a comment, code, a commit's message or an e-mail address. tests/test_feed.py holds every
field to the letter.

FOR WHOM. Only the repositories of the accounts on one list, which the receiver and the floor are both given: the receiver
keeps nothing of another's (`Taking.wants`), and the floor reads nothing and clears what is there (`Feed.keeps`).

HOW LONG. fields.DAYS after `watched/N`, and a row is written only while that stands. The receiver removes both at once
when the App or the repository is taken away, and whoever takes a project off the floor removes them with its copy
(copied.remove). `counted/I` names no repository, and ends by itself two hours after it was last written. Whoever reads an item checks its end date (store.py): AWS removes what has lapsed days late.

EVERY ROW IS TREATED AS HOSTILE when it is read, whoever wrote it: what is not exactly of its form is no row, and a feed
that cannot be read is no feed, never an error.

WHAT IS GONE STAYS GONE. A record edited or deleted counts no longer, whatever comes after it. So its row is left there
when the others are taken out, until a whole reading has asked GitHub everything (`Feed.against`).

It never loads the stored copy: it is handed what of it it needs.
"""
from __future__ import annotations

import collections
import concurrent.futures
import datetime
import json
import re
import time
import urllib.parse

from . import review_gate
from . import removal
from . import store as stores
from .fields import CHANGE, DAYS, OTHER, REQUEST, TITLE, change_bones, merges, pick, request_bones

OFF, SHADOW, ON = MODES = ("off", "shadow", "on")        # (`on` is the floor's alone: the receiver writes the same under `shadow`)
COUNT = 3                        # how `same` is counted: one more whenever that changes (1: whole answers; 2, 0.160.14: each change and request; 3, 0.160.16: only those a delivery told of)
FOLD = 1                         # one more whenever `fold`, or what is kept of a delivery, changes: what was counted before then proves nothing of it
# The least a shadow must have shown before `on`, on a floor whose accounts are all its owner's own: hosting/feed_count.py adds it up from the floor's log
BAR = {"lines": 100, "whole": 5, "hours": 48, "same": 30, "samework": 10, "change": 30, "request": 30, "push": 30, "comment": 30, "status": 30, "suite": 30, "run": 30}
# THE FIXED LIST of what a row may be, and what each may change. tests/test_feed.py holds it to the letter.
PATCHES = {
    "change": ("pulls/N", "pulls?", "issues?"),          # a change, and its row in the lists
    "request": ("issues/N", "issues?"),                  # a request, the same
    "tip": ("branches/B",),                              # the main branch's newest commit
    "merged": ("final commits/SHA",),                    # which change a commit merged: "(#N)"
    "gone": ("issues/N/comments", "issues/comments/ID", "issues/N", "issues?"),      # a comment edited or deleted, a request deleted
}
KINDS = ("change", "review", "request", "comment", "push", "status", "suite", "run")      # of deliveries, by the body's own shape
HEADERS = {"pull_request": "change", "pull_request_review": "review", "issues": "request", "issue_comment": "comment", "push": "push", "status": "status", "check_suite": "suite", "workflow_run": "run"}
NEEDS = ("changes", "requests", "comments", "commits", "runs")
ASKED = ("mergeable", "mergeable_state")                 # of a change: never taken from a delivery, as "it does not clash" makes it look better
LISTED = tuple(name for name in CHANGE if name not in (*ASKED, "commits", "merged_by"))      # what GitHub's lists of changes say of each

LARGEST = 40_000                 # bytes of one `fed/N`: past these nothing is added until the floor has taken some
ROW = 4_000                      # bytes of one row
BODY = 65_536                    # characters of a description: GitHub lets nobody write a longer one, so a longer one is not looked at
A_MINUTE, AN_HOUR = 60, 600      # deliveries kept for one repository: every one is a write that is paid for
FOR_ONE = 3_000                  # in any hour, for one installation, counted here for every copy of the receiver together
BLOCK = 25                       # of those a copy takes at a time, before it uses them, so that not every delivery is one write more
HOLD = 60                        # seconds a copy may use what it took: after them the rest goes back
MOST = 200                       # numbers of one kind needed: past these it is full
AGAIN = 600                      # seconds: that something could not be kept is written down no more often than this
MANY_LABELS = 20                 # on one thing: with more, GitHub is asked
SETTLING = 60                    # seconds GitHub's answers may run behind its deliveries, and clocks differ
DAY = 86_400
TRIES = 4

SHA = re.compile(r"[0-9a-f]{40}")
TIME = re.compile(r"20[0-9]{2}-[01][0-9]-[0-3][0-9]T[0-2][0-9]:[0-5][0-9]:[0-6][0-9]Z")
DELIVERY = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")      # GitHub's id for a delivery, in small letters
LOGIN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,98}(?:\[bot\])?")
NAME = re.compile(r"[a-z0-9_.-]{1,100}/[a-z0-9_.-]{1,100}")
MERGES = re.compile(r"\(#[1-9][0-9]{0,8}\)")
CLOSES = re.compile(r"closes #[0-9]{1,9}")

KEPT, AFRESH, NOT_LISTED, UNWATCHED, MINUTE, HOUR, INSTALLATION, FULL, CLASHED, DOWN, REMOVED = WORDS = (      # (AFRESH: kept, and nothing of this project was there before, so what came earlier is not known: `missed`)
    "kept", "kept, begun afresh", "not on its lists", "nobody has looked", "past the minute's share", "past the hour's share", "past the installation's share", "full",
    "another was writing it", "could not be kept", "removed")


def _stamp(at: float) -> str:
    return datetime.datetime.fromtimestamp(max(at, 0), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _at(row, *names):
    """What is at the end of these names, or None."""
    for name in names:
        row = row.get(name) if isinstance(row, dict) else None
    return row


LATE_LINES = 3                   # lines of a proof whose `better` may be a delivery that was only late


def short_of(proof: str) -> list[str]:
    """What the shadow's proof (FACTORY_FEED_PROOF, as hosting/feed_count.py writes it: "fold=1 count=3 lines=120 ...") lacks of BAR;
    [] when it is all there. `better`, as it was counted, must be 0, or all of it `late`: each a close whose delivery was only late, proved
    by hand (docs/SERVERLESS.md), in LATE_LINES lines at most (`betterlines`) and no two of one project within a day (`sameday`). Each of the `doubts` (`different`, `missed`, and what could
    not be compared or read) must be `explained`, by somebody who has written its cause down. It is the owner's word, held to numbers: what no count can say is a person's to have read."""
    said = dict(re.findall(r"([a-z]+)=([0-9]{1,9})(?= |$)", proof))
    better, late, lines, sameday = (int(said.get(name, -1)) for name in ("better", "late", "betterlines", "sameday"))
    right = better == late and sameday == 0 and (better > 0) == (lines > 0) and 0 <= lines <= min(LATE_LINES, better)
    return (["fold"] if said.get("fold") != str(FOLD) else []) + (["count"] if said.get("count") != str(COUNT) else []) + ([] if right else ["better"]) + (["explained"] if "doubts" not in said or said.get("explained") != said["doubts"] else []) + [name for name, least in BAR.items() if int(said.get(name, 0)) < least]


# ── the form of a row ─────────────────────────────────────────────────────────────────────────────────────────────
def _number(value) -> bool:
    return type(value) is int and 0 < value < 10 ** 18


def _words(most: int):
    return lambda value: isinstance(value, str) and len(value) <= most


def _like(shape):
    return lambda value: isinstance(value, str) and shape.fullmatch(value) is not None


def _or_none(right):
    return lambda value: value is None or right(value)


def _in(*values):
    return lambda value: isinstance(value, str) and value in values


def _bones(cut):
    """Only the factory's own marks: what is left of a description once it is cut."""
    return lambda value: value is None or isinstance(value, str) and cut(value) == value


def _all(right, least: int, most: int):
    return lambda value: isinstance(value, list) and least <= len(value) <= most and all(right(one) for one in value)


def _object(form: dict):
    """These names and no others, each right. One that ends in "?" may be left out."""
    how = {name.rstrip("?"): right for name, right in form.items()}
    must = {name for name in form if not name.endswith("?")}
    return lambda value: isinstance(value, dict) and must <= set(value) <= set(how) and all(how[name](one) for name, one in value.items())


_flag = lambda value: type(value) is bool                # noqa: E731
_none = lambda value: value is None or value == {}       # noqa: E731  (only whether there is one)
_user = _object({"login": _like(LOGIN), "type": _words(20), "id": _number})
_dated = {"number": _number, "state": _in("open", "closed"), "title": _words(TITLE), "html_url": _words(300), "created_at": _like(TIME), "updated_at": _like(TIME),
          "closed_at": _or_none(_like(TIME)), "labels": _all(_object({"name": _words(TITLE)}), 0, MANY_LABELS), "user": _user}
_change = _object({**_dated, "merged_at": _or_none(_like(TIME)), "draft": _flag, "merge_commit_sha": _or_none(_like(SHA)), "commits?": lambda value: type(value) is int and 0 <= value < 10 ** 6,
                   "auto_merge": _none, "merged_by?": _or_none(_user), "body": _bones(change_bones), "base": _object({"ref": _words(TITLE)}),
                   "head": _object({"sha": _like(SHA), "ref": _words(TITLE), "repo?": _or_none(_object({"full_name": _words(201)}))})})
_request = _object({**_dated, "state_reason?": _or_none(_in("completed", "not_planned", "duplicate", "reopened")), "body": _bones(request_bones)})
FORMS = {
    "change": _object({"kind": _in("change"), "i": _number, "value": _change, "marks": _bones(request_bones)}),
    "request": _object({"kind": _in("request"), "i": _number, "value": _request}),
    "tip": _object({"kind": _in("tip"), "i": _number, "branch": _words(TITLE), "before": _like(SHA), "after": _like(SHA), "at": _number}),
    "merged": _object({"kind": _in("merged"), "i": _number, "commits": _all(lambda one: isinstance(one, list) and len(one) == 2 and _like(SHA)(one[0]) and _like(MERGES)(one[1]), 1, 50)}),
    "gone": _object({"kind": _in("gone"), "i": _number, "what": _in("comment", "request"), "n": _number, "on": _number}),
}


def fits(row, of) -> bool:
    """Is this exactly a row, of this repository? What it links to is the change or the request itself, there."""
    kind = row.get("kind") if isinstance(row, dict) else None
    if not isinstance(kind, str) or kind not in FORMS or not FORMS[kind](row) or len(json.dumps(row)) > ROW:
        return False
    if kind not in ("change", "request"):
        return True
    value = row["value"]
    return value["html_url"].lower() == f"https://github.com/{of[0]}/{'pull' if kind == 'change' else 'issues'}/{value['number']}" \
        and (value["state"] == "open") == (value["closed_at"] is None) and not (value.get("merged_at") and value["state"] == "open")


# ── what a delivery says ──────────────────────────────────────────────────────────────────────────────────────────
Said = collections.namedtuple("Said", "kind of rows needs")


def shape(event) -> str | None:
    """Which kind of delivery this is, by what is in it. (GitHub's signature does not cover the header that says so.)"""
    if not isinstance(event, dict):
        return None
    has = {name for name in ("pull_request", "review", "issue", "comment", "thread", "workflow_run", "check_suite") if name in event}
    if not all(isinstance(event[name], dict) for name in has):
        return None
    kinds = {frozenset(("pull_request",)): "change", frozenset(("pull_request", "review")): "review", frozenset(("issue",)): "request", frozenset(("issue", "comment")): "comment",
             frozenset(("workflow_run",)): "run", frozenset(("check_suite",)): "suite"}
    if has:
        return kinds.get(frozenset(has))
    if isinstance(event.get("commits"), list) and isinstance(event.get("ref"), str) and "after" in event:
        return "push"
    return "status" if "sha" in event and "context" in event else None


def rows(name: str, event) -> Said | None:
    """What of this delivery is kept: rows, each cut by the fields of the answer it changes, and the numbers GitHub is to
    be asked about. None when it is not one of KINDS, is not what its header says, or names no repository."""
    kind, where = shape(event), event.get("repository") if isinstance(event, dict) else None
    if kind is None or HEADERS.get(name) != kind or not NAME.fullmatch(str(_at(where, "full_name")).lower()):
        return None
    of, action, out, needs = [where["full_name"].lower(), where.get("private") is False and where.get("visibility", "public") == "public"], event.get("action"), [], {}

    def need(what: str, number) -> None:
        if (_like(SHA) if what == "commits" else _number)(number):
            needs.setdefault(what, []).append(number)

    def add(row: dict) -> bool:
        right = fits({**row, "i": 1}, of)
        out.extend([row] if right else [])
        return right
    if kind == "change":
        given = event["pull_request"]
        if len(str(given.get("body") or "")) > BODY:
            need("changes", given.get("number"))
            return Said(kind, of, out, needs)
        cut = {name_: value for name_, value in pick(given, CHANGE).items() if name_ not in ASKED}
        if not add({"kind": "change", "value": cut, "marks": request_bones(given.get("body"))}) or action in ("labeled", "unlabeled", "synchronize", "reopened", "ready_for_review"):
            need("changes", given.get("number"))
    elif kind == "review":
        need("changes", event["pull_request"].get("number"))
    elif kind == "request":
        given = event["issue"]
        if action in ("deleted", "transferred"):
            add({"kind": "gone", "what": "request", "n": given.get("number"), "on": given.get("number")})
            need("requests", given.get("number"))
        elif "pull_request" in given or len(str(given.get("body") or "")) > BODY or not add({"kind": "request", "value": pick(given, REQUEST)}) or action in ("labeled", "unlabeled", "reopened"):
            need("requests", given.get("number"))
    elif kind == "comment":
        on, comment = event["issue"].get("number"), event["comment"]
        if action in ("edited", "deleted"):              # with a mark of the factory's in it or without: it may have had one
            add({"kind": "gone", "what": "comment", "n": comment.get("id"), "on": on})
            need("comments", on)
        elif isinstance(comment.get("body"), str) and "<!--" in comment["body"]:
            need("comments", on)
    elif kind == "push":
        need("commits", event["after"])
        if isinstance(where.get("default_branch"), str) and event["ref"] == "refs/heads/" + where["default_branch"]:
            add({"kind": "tip", "branch": where["default_branch"], "before": event.get("before"), "after": event["after"], "at": where.get("pushed_at")})
            merged = [[one.get("id"), merges(one.get("message"))] for one in event["commits"] if isinstance(one, dict)]
            add({"kind": "merged", "commits": [one for one in merged if one[1]][-50:]})      # (none: not a row)
    elif kind == "status":
        need("commits", event["sha"])
    elif kind == "suite":
        need("commits", event["check_suite"].get("head_sha"))
    elif kind == "run":
        need("commits", event["workflow_run"].get("head_sha"))
        need("runs", event["workflow_run"].get("id"))
    return Said(kind, of, out, needs)


# ── keeping it ────────────────────────────────────────────────────────────────────────────────────────────────────
Fed = collections.namedtuple("Fed", "of rows needs told missed")
NOTHING = Fed(None, [], {}, {}, None)


def _time(value, now: float) -> bool:
    return type(value) in (int, float) and 0 < value <= now + SETTLING


def parsed(value, now: float) -> Fed | None:
    """What an item holds: each row and number that is exactly of its form. None when the item is not a feed."""
    of = _at(value, "of")
    if not (isinstance(of, list) and len(of) == 2 and _like(NAME)(of[0]) and type(of[1]) is bool) or len(json.dumps(value)) > LARGEST + 100:
        return None
    given, needs, told = value.get("rows"), value.get("needs"), value.get("told")
    if not isinstance(given, list) or not isinstance(needs, dict) or not isinstance(told, dict):
        return None
    latest, numbers = (now + SETTLING) * 1_000_000, {}
    for what in NEEDS:
        pairs = needs.get(what)
        right = _like(SHA) if what == "commits" else _number
        good = [pair for pair in pairs if isinstance(pair, list) and len(pair) == 2 and right(pair[0]) and _number(pair[1])][:MOST] if isinstance(pairs, list) else []
        if good:
            numbers[what] = good
    return Fed(of, [row for row in given if fits(row, of) and row["i"] <= latest], numbers, {kind: told[kind] for kind in KINDS if _number(told.get(kind))},
               value.get("missed") if _time(value.get("missed"), now) else None)


def key(number: int) -> str:
    return f"fed/{number}"


def watched(number: int) -> str:
    return f"watched/{number}"


def _get(store, name: str):
    """The item, None when there is none, and False when what is there cannot be a value of ours."""
    try:
        return store.get(name)
    except stores.Unreachable as e:
        if not e.unusable:
            raise
        return False


def leave(store, number: int, said: Said, now: float) -> str:
    """Add what a delivery said to the repository's feed. -> one of WORDS. Nothing is kept unless somebody let in has
    looked within the ceiling. Three reads and at most one write, but where another copy writes at the same moment.

    WHAT IS TAKEN AWAY MEANWHILE stays away: `remove` lets go of `watched/N` first, and that is looked at again here once
    the row is written. So either that sees this row, or this sees that it is gone and takes the row back out."""
    def looked():
        at = _at((_get(store, watched(number)) or stores.Item({}, None, None)).value, "at")
        return at if _time(at, now) and at + DAYS * DAY > now else None
    for _ in range(TRIES):
        at = looked()
        if at is None:
            return UNWATCHED
        item = _get(store, key(number))
        if item is False:
            store.delete(key(number))
            item = None
        held = item.value if item is not None else {}
        base = parsed(held, now) if item is not None else NOTHING
        missed = base.missed if base is not None and item is not None else now      # (none there: the first ever, or one that was deleted since)
        if base is None or item is not None and base.of != said.of:      # another name, or seen by other people: what was said before is of something else
            base, missed = NOTHING, now
        i = max([int(now * 1_000_000), *(row["i"] + 1 for row in base.rows), *(pair[1] + 1 for pairs in base.needs.values() for pair in pairs)])
        counts, why = {}, None
        for name, seconds, most, word in (("minute", 60, A_MINUTE, MINUTE), ("hour", 3600, AN_HOUR, HOUR)):
            began = held.get(name)
            if not (isinstance(began, list) and len(began) == 2 and _time(began[0], now) and type(began[1]) is int and 0 <= now - began[0] < seconds):
                began = [now, 0]
            counts[name], why = began, why or (word if began[1] >= most else None)
        needs = {what: dict(map(tuple, pairs)) for what, pairs in base.needs.items()}
        for what, found in said.needs.items():
            needs.setdefault(what, {}).update(dict.fromkeys(found, i))
        value = {"of": said.of, "rows": base.rows + [{**row, "i": i + n} for n, row in enumerate(said.rows)], "needs": {what: [list(pair) for pair in pairs.items()] for what, pairs in needs.items()},
                 "told": {**base.told, said.kind: base.told.get(said.kind, 0) + 1}, "missed": missed, **{name: [began, n + 1] for name, (began, n) in counts.items()}}
        if why is None and (len(json.dumps(value)) > LARGEST or any(len(pairs) > MOST for pairs in needs.values())):
            why = FULL
        if why is not None:                              # what is there stays, and is never emptied to make room
            if base is not NOTHING and missed is not None and now - missed < AGAIN:
                return why
            value = {"of": said.of, "rows": base.rows, "needs": base.needs, "told": base.told, "missed": now, **counts}
        until = at + DAYS * DAY
        if (store.put_new(key(number), value, until=until) if item is None else store.put_if(key(number), value, item.version, until=until)) is not None:
            try:
                still = looked() is not None
            except stores.StoreError:                    # it cannot be told: the row goes all the same, and GitHub is asked as if it had been missed
                store.delete(key(number))
                raise
            if not still:
                store.delete(key(number))
                return UNWATCHED
            return why or (AFRESH if base is NOTHING else KEPT)
    return CLASHED


def remove(store, number: int) -> None:
    """All there is of a repository here: the App or the repository was taken away, or the project was. In this order (`leave`)."""
    store.delete(watched(number))
    store.delete(key(number))


def _minutes(value, now: float) -> collections.Counter:
    """{minute: how many} of a share taken in the last hour, each minute until an hour after what was taken in it could be used."""
    out, pairs = collections.Counter(), _at(value, "taken")
    for pair in pairs if isinstance(pairs, list) else ():
        if isinstance(pair, list) and len(pair) == 2 and all(type(n) is int and n > 0 for n in pair) and now - 60 * (pair[0] + 1) < 3600 + HOLD:
            out[pair[0]] += pair[1]
    return out


class Taking:
    """The receiver's side: which deliveries are kept, for the installations and accounts on both lists and no others."""

    def __init__(self, store, installations, accounts, say, keeping: bool = True):
        self.store, self.installations, self.accounts, self.say, self.keeping = store, frozenset(installations), frozenset(accounts), say, keeping
        self.held, self.shut = {}, {}                    # {an installation on the list: [how many this copy still holds, when it took them]}, and until when there are none

    def _share(self, installation: int, now: float) -> bool:
        """May one delivery more of this installation be kept? Its share of any hour is counted in the table, for however many copies
        there are: a copy takes BLOCK of it before it uses any, and what it did not use in HOLD goes back when it next takes. So one
        that ends in between has used them, and there are never more than FOR_ONE. It raises when the table cannot be asked."""
        held = self.held.get(installation)
        if held and held[0] > 0 and 0 <= now - held[1] < HOLD:
            held[0] -= 1
            return True
        if 0 < self.shut.get(installation, 0) - now <= HOLD:      # (just told there is none: the table is not asked at every delivery of a flood)
            return False
        back, name = self.held.pop(installation, (0, 0)), f"counted/{installation}"      # (given back once: a write that failed may have been made)
        for _ in range(TRIES * 2):
            item = _get(self.store, name)
            taken = _minutes(item.value if item else None, now)
            minute = int(back[1] // 60)
            if back[0] and minute in taken:
                taken[minute] = max(0, taken[minute] - back[0])
            got = min(BLOCK, FOR_ONE - sum(taken.values()))
            if got > 0:
                taken[int(now // 60)] += got
            value, until = {"taken": [[m, n] for m, n in sorted(taken.items()) if n]}, now + 2 * 3600
            if (self.store.put(name, value, until=until) if item is False else self.store.put_new(name, value, until=until) if item is None
                    else self.store.put_if(name, value, item.version, until=until)) is not None:
                self.held[installation] = [max(got - 1, 0), now]
                if got <= 0:
                    self.shut[installation] = now + HOLD
                return got > 0
        raise stores.Unreachable("The store was too busy to take a change.")

    def wants(self, event: dict) -> bool:
        """Is anything of this delivery's repository kept: is the feed on, and are both its numbers on their lists?"""
        installation, account = _at(event, "installation", "id"), _at(event, "repository", "owner", "id")
        return self.keeping and _number(installation) and installation in self.installations and _number(account) and account in self.accounts

    @staticmethod
    def named(delivery) -> str:
        """GitHub's id for a delivery, as the log has it after a space; nothing for whatever is not of its very shape. It is a random
        number, opens nothing and names nobody: a person finds it on the App's own page of deliveries by it."""
        given = delivery.lower() if isinstance(delivery, str) and delivery.isascii() else ""
        return " " + given if DELIVERY.fullmatch(given) else ""

    def take(self, name: str, event: dict, number: int, now: float, delivery: str | None = None) -> bool:
        """Keep what is to be kept of one delivery, for the repository of this number. -> was it kept? It never raises: a
        feed that cannot be written leaves the marks (news.py) as they always were."""
        kind = shape(event) if self.keeping else None
        if kind is None or HEADERS.get(name) != kind:
            return False
        said = None
        if not self.wants(event):                        # both of these before anything is made of what it holds
            word = NOT_LISTED
        else:
            try:
                if self._share(event["installation"]["id"], now):
                    said = rows(name, event)
                    if said is None or not (said.rows or said.needs):
                        return False
                    word = leave(self.store, number, said, now)
                else:
                    word = INSTALLATION
            except stores.StoreError:
                word = DOWN
        self.say(f"feed: {kind}: {word}" + (f" ({len(said.rows)} rows, {sum(map(len, said.needs.values()))} numbers){self.named(delivery)}" if word in (KEPT, AFRESH) else ""))
        return word in (KEPT, AFRESH)

    def drop(self, numbers, copies=None) -> None:
        """The App, or these repositories, were taken away: nothing of them is kept here any longer. It may raise, and
        the delivery is then taken whole when it is sent again. Several at a time: an account may have thousands.
        `copies()`: delete their stored copies, once `watched/N` is gone and before the rest (Copies.write looks there)."""
        wrong = []

        def each(name):
            with concurrent.futures.ThreadPoolExecutor(min(8, len(numbers) or 1)) as several:
                for one in [several.submit(self.store.delete, name(number)) for number in numbers]:
                    if one.exception() is not None:
                        wrong.append(one.exception())
        each(watched)
        if copies is not None:
            try:
                copies()
            except stores.StoreError as e:
                wrong.append(e)
        each(key)
        if wrong:
            raise wrong[0]
        self.say(f"feed: {REMOVED} ({len(numbers)} repositories)")

    # What an account has here (removal.py), so that taking it away does not rest on this delivery naming it all, or on this run ending.

    def going(self, account, numbers, now: float) -> list:
        return removal.take(self.store, account, numbers, now) if _number(account) else []

    def went(self, account, numbers, now: float) -> None:
        if _number(account):
            removal.gone(self.store, account, numbers, now)

    def due(self, served, now: float):
        return removal.due(self.store, served, self.accounts if self.keeping else None, now)


# ── folding it ────────────────────────────────────────────────────────────────────────────────────────────────────
class Listed:
    """One of GitHub's lists of changes or requests, by the question that asks for it: which it holds, in what order."""

    def __init__(self, path: str):
        """ValueError for a question whose filter is not known here."""
        self.what, _, query = path.partition("?")
        asked = urllib.parse.parse_qsl(query, keep_blank_values=True, strict_parsing=True)
        q = dict(asked)
        known = {"state", "sort", "direction", "per_page", "page", *(("labels", "creator", "since") if self.what == "issues" else ())}
        if self.what not in ("pulls", "issues") or len(q) != len(asked) or set(q) - known:
            raise ValueError("not a list known here")
        self.state, self.sort, self.size, self.page = q.get("state", "open"), q.get("sort", "created"), int(q.get("per_page", "30")), int(q["page"]) if "page" in q else None
        self.labels, self.creator, self.since = [one.lower() for one in q.get("labels", "").split(",") if one], q.get("creator", "").lower(), q.get("since", "")
        if self.state not in ("open", "closed", "all") or self.sort not in ("created", "updated") or q.get("direction", "desc") != "desc" or not 0 < self.size <= 100:
            raise ValueError("not a list known here")
        self.name = (self.what, *sorted((k, v) for k, v in q.items() if k != "page"))      # the same for every page of it

    def holds(self, row: dict) -> bool:
        return self.state in ("all", row.get("state")) and labelled(row).issuperset(self.labels) and (not self.creator or str(_at(row, "user", "login")).lower() == self.creator) \
            and str(row.get("updated_at") or "") >= self.since

    def order(self, row: dict) -> tuple:
        return str(row.get(self.sort + "_at") or ""), row.get("number") or 0


def labelled(row: dict) -> set:
    return {str(_at(one, "name")).lower() for one in row.get("labels") or []}


class _View:
    """The copy's answers with what the rows changed. `asked`: the questions whose answer is no longer known."""

    def __init__(self, answers: dict):
        self.answers, self.now, self.asked, self.read = answers, {}, set(), {}

    def get(self, path: str):
        if path in self.now:
            return self.now[path]
        if path in self.asked or path not in self.answers:
            return None
        if path not in self.read:
            self.read[path] = json.loads(self.answers[path][1])
        return self.read[path]

    def put(self, path: str, value) -> None:
        self.now[path] = value

    def drop(self, *names) -> None:
        """These are to be asked of GitHub: a question, or (a name that ends in a slash) every one that begins so."""
        for path in self.answers:
            if any(path == name or name.endswith("/") and path.startswith(name) for name in names):
                self.asked.add(path)
                self.now.pop(path, None)

    def lists(self, what: str) -> list[list]:
        """Every list of these that is held, each as [(Listed, path)] of its pages in order."""
        found = {}
        for path in [path for path in self.answers if path.startswith(what + "?") and path not in self.asked]:
            try:
                one = Listed(path)
                found.setdefault(one.name, []).append((one, path))
            except ValueError:
                self.asked.add(path)
        return [sorted(pages, key=lambda pair: pair[0].page or 0) for pages in found.values()]

    def held(self, what: str, n: int) -> dict | None:
        """The newest that is held of a change or a request, from its own answer or a list's."""
        found = [self.get(f"{what}/{n}")] + [row for pages in self.lists(what) for _, path in pages for row in self.get(path) or [] if _at(row, "number") == n]
        return max((row for row in found if isinstance(row, dict)), key=lambda row: str(row.get("updated_at") or ""), default=None)

    def place(self, what: str, n: int, new: dict | None) -> None:
        """Put the change or request where it belongs in every list, or take it out (None). A list that cannot be told
        without GitHub (a full one that loses a row: which comes in its place?) is to be asked."""
        for pages in self.lists(what):
            one, paths = pages[0][0], [path for _, path in pages]
            parts = [self.get(path) for path in paths]
            if [page.page for page, _ in pages] not in ([None], list(range(1, len(pages) + 1))) or not all(isinstance(part, list) and all(isinstance(row, dict) for row in part) for part in parts):
                self.drop(*paths)
                continue
            everything, whole = [row for part in parts for row in part], len(parts[-1]) < one.size
            was = next((row for row in everything if row.get("number") == n), None)
            left, made = [row for row in everything if row is not was], {**(was or {}), **new} if new is not None else None
            if made is not None and one.holds(made):
                at = next((k for k, row in enumerate(left) if one.order(row) <= one.order(made)), len(left))
                if not whole and at == len(left):        # past the end of what is held
                    if was is not None:
                        self.drop(*paths)
                    continue
                left.insert(at, made)
            elif was is None:
                continue
            elif not whole:
                self.drop(*paths)
                continue
            if whole and one.page is not None and len(left) >= one.size * len(paths):
                self.drop(*paths)                        # it now needs a page that was never asked for
                continue
            for k, path in enumerate(paths):
                self.put(path, left[k * one.size:(k + 1) * one.size])


Folded = collections.namedtuple("Folded", "answers gone needs patched asked pushed")


def gone_in(answers: dict, fed: Fed) -> list[dict]:
    """The rows that say something is gone. A comment's only when the copy holds it, as one of the factory's records:
    strangers' comments fill nothing up."""
    said = [row for row in fed.rows if row["kind"] == "gone"]
    on = {f"issues/{row['on']}/comments" for row in said if row["what"] == "comment"}
    held = {_at(one, "id") for path, answer in answers.items() if on and path.split("?")[0] in on for one in json.loads(answer[1])}
    return [row for row in said if row["what"] == "request" or row["n"] in held]


def writers(answers: dict) -> frozenset:
    """Who may write, by an answer GitHub gave about that very person and the copy holds: logins, in small letters."""
    found = ((re.fullmatch(r"collaborators/([^/]+)/permission", path), said) for path, said in answers.items())
    return frozenset(urllib.parse.unquote(of.group(1)).lower() for of, said in found if of and _at(json.loads(said[1]), "permission") in ("admin", "write"))


def _doubt(kind: str, old: dict | None, new: dict, marks: tuple, since: str) -> bool:
    """Must GitHub be asked before this is shown? Whatever could make it look better, and whatever is not known here.
    `marks`: of a change, the request's marks held for it (None: not known) and those the delivery had."""
    if old is None:                                      # only one opened since the copy was made, open, with no label and none of the factory's marks
        said = [*(new["body"] or "").split("\n"), *(marks[1] or "").split("\n")]
        return new["created_at"] < since or new["state"] != "open" or bool(new["labels"]) or new.get("auto_merge") is not None \
            or not all(line in ("", OTHER) or kind == "change" and CLOSES.fullmatch(line) for line in said)
    same = [("body",), ("created_at",), ("user", "login"), ("user", "id")]
    if kind == "change":
        same += [("auto_merge",), ("head", "ref"), ("head", "repo", "full_name"), ("base", "ref")]
        if old.get("draft") and not new["draft"] or marks[0] is not None and marks[0] != marks[1] or old.get("state") == "closed" and old.get("merged_at") != new["merged_at"]:
            return True
    return any(_at(old, *names) != _at(new, *names) for names in same) or labelled(old) != labelled(new) or old.get("state") != "open" and new["state"] == "open"


def fold(answers: dict, at: float, fed: Fed, known: frozenset) -> Folded:
    """What the copy's answers are once the feed's rows are taken, and what GitHub must be asked. It asks nobody, changes
    nothing it is given, and makes the same of the same rows folded twice, late, or in another order.

    `answers`, `at`: the copy's, and when it was made. `known`: who may write (`writers`, and whoever's reading it is). A change or a request is
    taken only when GitHub's time for it is later than the one held, its author is known to write, its labels and marks are
    as they were, and it is not gone; anything else is a need. An older one says nothing new, and is passed over."""
    view, since, patched, pushed = _View(answers), _stamp(at - SETTLING), set(), False
    needs = {what: {pair[0] for pair in fed.needs.get(what, [])} for what in NEEDS}
    gone = gone_in(answers, fed)
    comments, requests = ({row["n"] for row in gone if row["what"] == what} for what in ("comment", "request"))
    needs["comments"] |= {row["on"] for row in gone if row["what"] == "comment"}
    for path in [path for path in answers if path.startswith("issues/")] if comments or requests else ():
        part = path.split("?")[0].split("/")
        if part[1] == "comments":
            if part[2].isdigit() and int(part[2]) in comments:
                view.drop(path)
        elif part[1].isdigit() and int(part[1]) in requests:
            view.drop(path)
        elif part[-1] == "comments" and comments:        # only a record that says "pass" is taken out. One that holds a change back stays until GitHub is asked: without it the change would look better
            was = view.get(path)
            view.put(path, [{} if _at(one, "id") in comments and (review_gate.parse_marker(one.get("body")) or ("", ""))[1] == "pass" else one for one in was])
    for n in requests:
        view.place("issues", n, None)
    for row in sorted((row for row in fed.rows if row["kind"] != "gone"), key=lambda row: (row["value"]["updated_at"] if "value" in row else "", row["i"])):
        if row["kind"] == "merged":
            for commit, said in row["commits"]:
                if "final commits/" + commit not in answers:
                    view.put("final commits/" + commit, {"commit": {"message": said}})
            continue
        if row["kind"] == "tip":
            pushed, path = True, "branches/" + urllib.parse.quote(row["branch"], safe="")
            held = _at(view.get(path), "commit", "sha")
            if held == row["before"] and row["at"] >= at - SETTLING:
                view.put(path, {"commit": {"sha": row["after"]}})
            elif held != row["after"]:
                view.drop(path)
            continue
        kind, new, marks = row["kind"], row["value"], row.get("marks")
        what, n = "pulls" if kind == "change" else "issues", new["number"]
        old = view.held(what, n)
        when, beside = str(_at(old, "updated_at") or ""), _at(view.held("issues", n), "body") if kind == "change" else None
        if when > new["updated_at"] and n not in requests:
            continue
        if n in requests or old is not None and when == new["updated_at"] or new["user"]["login"].lower() not in known or _doubt(kind, old, new, (beside, marks), since):
            needs["changes" if kind == "change" else "requests"].add(n)
            continue
        own, more = view.get(f"{what}/{n}"), {}
        if kind == "change":
            commit = new["head"]["sha"]
            if _at(old, "head", "sha") != commit:        # another version: nothing held of it counts, of this change or of another, until GitHub is asked
                needs["changes"].add(n)
                needs["commits"].add(commit)
                view.drop(f"commits/{commit}/", f"pulls/{n}/")
            if _at(old, "head", "sha") != commit or new["state"] != "open":
                more = {"mergeable": None, "mergeable_state": "unknown"}
            view.drop(f"issues/{n}")
            view.place("pulls", n, {name: new[name] for name in LISTED if name in new})
            view.place("issues", n, {**{name: new[name] for name in REQUEST if name in new}, "pull_request": {}, "body": marks})
        else:
            view.place("issues", n, new)
        if own is not None:
            view.put(f"{what}/{n}", {**own, **new, **more})
    if pushed:                                           # any open change may clash with what was merged
        needs["changes"].update(row["number"] for pages in view.lists("pulls") for _, path in pages for row in view.get(path) or [] if row.get("state") == "open" and _number(row.get("number")))
    patched = {path for path, value in view.now.items() if path not in answers or value != json.loads(answers[path][1])}
    made = {path: said for path, said in answers.items() if path not in view.asked and path not in patched}
    # (With no tag: GitHub never gave this answer, and "not modified" must never be said of it.)
    made.update({path: ["", json.dumps(view.now[path], separators=(",", ":"))] for path in patched})
    return Folded(made, gone, needs, patched, view.asked, pushed)


# ── holding it against GitHub ─────────────────────────────────────────────────────────────────────────────────────
SAME, TO_ASK, LATER, BEHIND, UNTOLD, WRONG = OUTCOMES = ("same", "asked", "later", "behind", "untold", "different")
# What a line says happened, for whoever counts what has been seen (hosting/feed_count.py): fixed words.
SAW = ("merged", "sent back", "new version", "released", "branch renamed", "record edited", "record deleted", "from a fork", "request deleted", "labels", "old", "after a quiet day")
PLACES = [(re.compile(shape_), name) for shape_, name in (
    (r"pulls/\d+", "change"), (r"pulls\?.*", "changes"), (r"issues/\d+", "request"), (r"issues\?.*", "requests"), (r"issues/(\d+/)?comments.*", "comments"), (r"issues/\d+/events.*", "labels"),
    (r"pulls/\d+/commits.*", "commits"), (r"commits/[0-9a-f]{40}/statuses.*", "statuses"), (r"commits/[0-9a-f]{40}/check-runs.*", "checks"), (r"actions/runs/\d+/jobs.*", "jobs"),
    (r"actions/.*", "runs"), (r"branches/.*", "tip"), (r"final commits/.*", "merged"))]


WORK = ("change", "changes", "request", "requests")


def place_of(path: str) -> str:
    return next((name for shape_, name in PLACES if shape_.fullmatch(path)), "other")


def _things(said) -> dict:
    """Each thing an answer tells of, by its number."""
    if isinstance(said, dict):
        inside = next((said[name] for name in ("workflow_runs", "check_runs", "jobs") if isinstance(said.get(name), list)), None)
        if inside is None:
            return {None: said}
        said = inside
    return {(_at(row, "number") or _at(row, "id") or _at(row, "sha") or -k): row for k, row in enumerate(said, 1)} if isinstance(said, list) else {None: said}


def _agree(ours, theirs) -> bool:
    """Are they the same in all that GitHub said? (A list says less of a change than its own answer does.) Whether one that is
    closed clashes is nothing to anybody, and a delivery is never taken to say it (ASKED): that it is not known is no difference."""
    if not isinstance(theirs, dict) or not isinstance(ours, dict):
        return ours == theirs
    unsaid = ASKED if ours.get("state") == "closed" and ours.get("mergeable") is None else ()
    return all(name in unsaid or name in ours and ours[name] == value for name, value in theirs.items())


def better(ours, theirs) -> bool:
    """Would what the feed made have looked better than what GitHub says, of a change or a request? In doubt, yes."""
    if not isinstance(ours, dict):
        return False                                     # not shown at all
    if not isinstance(theirs, dict):                     # shown, and GitHub does not list it: only one closed and not merged can look no better than that
        return ours.get("state") != "closed" or bool(ours.get("merged_at"))
    return any((bool(ours.get("merged_at")) > bool(theirs.get("merged_at")), bool(theirs.get("draft")) > bool(ours.get("draft")), (ours.get("mergeable") is True) > (theirs.get("mergeable") is True),
                ours.get("state") == "open" and theirs.get("state") == "closed", labelled(ours) != labelled(theirs), ours.get("body") != theirs.get("body"), ours.get("auto_merge") != theirs.get("auto_merge"),
                _at(ours, "head", "sha") != _at(theirs, "head", "sha")))


def _rows(text: str | None) -> dict:
    """The changes or requests of an answer, each by its number."""
    return {_at(row, "number"): row for row in _things(json.loads(text)).values() if _number(_at(row, "number"))} if text is not None else {}


def _listing(text: str, path: str, of) -> list:
    """What a list is sorted by, of these numbers, in the order it has them."""
    return [Listed(path).order(row)[0] for row in json.loads(text) if _at(row, "number") in of]


def fell_off(was: dict, ours: dict, real: dict, path: str, heard) -> set:
    """The numbers that GitHub's full list lost at its end because others came in above them, in this very reading [M11]. All must hold: the list
    was full and is; what came in was told of by a row (`heard`) and had been held back from `ours`; what left is the last of `ours`, in the list's own order; and no more
    left than came in. Only for a list of one page."""
    if "?" not in path or Listed(path).page is not None or not len(was) == len(ours) == len(real) == Listed(path).size:
        return set()
    came = [n for n in real.keys() - ours.keys() - was.keys() if n in heard]
    return set(sorted(ours, key=lambda n: Listed(path).order(ours[n]))[:len(came)]) - real.keys()


def moved(held: dict, made: dict, path: str) -> dict:
    """{number: its row, before or after} of the changes and requests that are not in `made`'s answer as they were in the held one."""
    was, now = _rows(held[path][1]) if path in held else {}, _rows(made[path][1])
    return {n: now.get(n) or was[n] for n in was.keys() | now.keys() if was.get(n) != now.get(n)}


def right(held: dict, first: dict, asked: dict, named=None) -> dict:
    """{"change": how many, "request": how many} that would rightly have been shown before GitHub was asked: each once, however many
    answers it is in. One counts when a delivery changed it on the page as it would first be drawn (`first`, by `shown`: nothing of a number that waits for GitHub),
    and GitHub, asked after, agrees about it in EVERY answer that has it, the order of a list too. An answer that GitHub was not asked for again agrees with nothing.
    An answer the copy did not hold is looked at too (from 0.160.16): what it says of the thing must be as shown, in all that both tell. That it
    does not have the thing says nothing: nobody knows here what it had before.
    `named`: the numbers the deliveries told of, and no other counts (from 0.160.16): a full list loses its last one when another comes in above it."""
    found, wrong = {}, set()
    for path in [path for path in {**first, **asked} if place_of(path) in WORK and (path in held or path in first)]:
        made = {**held, **first}
        changed = moved(held, first, path) if path in first else {}
        found.update({n: "change" if path.startswith("pulls") or row.get("pull_request") is not None else "request" for n, row in changed.items()})
        if path not in asked:
            wrong |= changed.keys()
            continue
        ours, real = _rows(made[path][1]), _rows(asked[path][1])
        agreed = {n for n in ours.keys() & real.keys() if _agree(ours[n], real[n])}
        wrong |= (ours.keys() | real.keys()) - agreed
        if changed and "?" in path and _listing(made[path][1], path, agreed) != _listing(asked[path][1], path, agreed):      # (among those it agrees about: another that has moved moves no more than itself)
            wrong |= changed.keys()
    drawn = [(path.startswith("pulls"), _rows(said[1])) for path, said in first.items() if place_of(path) in WORK]
    for path in [path for path in asked if place_of(path) in WORK and path not in held and path not in first]:
        for n, real in _rows(asked[path][1]).items():
            for pulls, ours in drawn:                    # (a description is cut another way in an answer about changes than in one about requests)
                row = {name: value for name, value in real.items() if name in ours.get(n, {}) and (name != "body" or pulls == path.startswith("pulls"))}
                if n in ours and not _agree(ours[n], row):
                    wrong.add(n)
    return dict(collections.Counter(what for n, what in found.items() if n not in wrong and (named is None or n in named)))


def compare(folded: Folded, asked: dict, read_at: float, said_at: dict | None = None, held: dict | None = None, behind: set | None = None, wrong: set | None = None,
            told_of: frozenset = frozenset(), first: dict | None = None) -> tuple[dict, int]:
    """({outcome: {what of: how many answers}}, how many things would have looked better than GitHub says). `asked`: the
    answers GitHub gave after the feed was read, {question: [tag, text]}. An answer the feed did not change, and GitHub
    did not either, is not counted. `said_at`: the newest time a row gives for each change and request, by its number.
    `held`: the copy's answers before the fold. `behind`, when given, is filled with the numbers of what was behind, and `wrong`
    with (what of, number) of what was different and has a number of its own: an order has none, nor has a branch's tip.
    `told_of`: the questions a row told the answer to (a branch's tip, a merged commit). `first`: the answers the page would have been
    drawn with before GitHub was asked (`shown`). Changes and requests that are `same` are counted one by one, by `right`, and not by answers
    (from 0.160.14). Each of the other answers is one of:

        same         what the feed made is what GitHub says (a branch's tip, a merged commit, a record taken away)
        asked        it is not, or it is but of a change or a request held back: GitHub would have been asked before it was shown
        later        GitHub's own time for it is after the feed was read, and after every row about it: its delivery had not come yet
        behind       GitHub's own time for it is before the row's: its answer had not caught up with its delivery. Never said of
                     what GitHub's answer does not list: that has no time to go by
        untold       GitHub says something new that no delivery told of; or something else, with no later time, in an answer the
                     feed did not change and of a thing no row told of: the feed made nothing, and GitHub changed its own answer. Or the last
                     of a full list, gone off its end as another came in (`fell_off`)
        different    the feed made something that GitHub does not say, or lost something that was there or that a row told of"""
    out, looked, late, said_at = {}, 0, _stamp(read_at - 10), said_at or {}
    numbers = folded.needs["changes"] | folded.needs["requests"] | folded.needs["comments"]

    def told(path, n) -> bool:                           # would GitHub be asked about this very thing?
        part = path.removeprefix("final ").split("?")[0].split("/")
        if part[0] in ("pulls", "issues"):
            return n in numbers if len(part) == 1 else bool(folded.needs["comments"]) if part[1] == "comments" else int(part[1]) in numbers
        if part[0] == "actions":
            return int(part[2]) in folded.needs["runs"] if part[-1] == "jobs" else n in folded.needs["runs"]
        return (folded.pushed if len(part) == 1 else part[1] in folded.needs["commits"]) if part[0] == "commits" else False

    def at(row) -> str:
        return max(str(_at(row, name) or "") for name in ("updated_at", "created_at", "completed_at", "started_at"))
    for path, (_, text) in asked.items():
        if path in folded.asked:
            verdicts = [TO_ASK]
        elif path not in folded.answers or path not in folded.patched and folded.answers[path][1] == text:
            continue                                     # the copy had no answer to it, or it is as it was
        else:
            said, theirs, verdicts = json.loads(folded.answers[path][1]), json.loads(text), [SAME]
            ours, real, was = _things(said), _things(theirs), _things(json.loads(held[path][1])) if held and path in held else {}
            fell = fell_off(was, ours, real, path, said_at) if place_of(path) in WORK else set()
            for n in ours.keys() | real.keys():
                mine, row = ours.get(n), real.get(n)
                if n in ours and n in real and _agree(mine, row):
                    continue
                heard = said_at.get(n or _at(mine, "number"), "") if place_of(path) in WORK else ""
                fault = WRONG if heard or path in folded.patched or path in told_of else UNTOLD
                if told(path, n):
                    verdicts.append(TO_ASK)
                elif n not in real:
                    verdicts.append(UNTOLD if n in fell and not heard else fault)
                elif at(row) <= heard:                   # GitHub's answer has nothing in it later than what was told: whatever is not the same is its lag, or our fault
                    verdicts.append(BEHIND if at(row) < heard else fault)
                elif n not in ours and n in was and at(was[n]) >= at(row):
                    verdicts.append(WRONG)               # it was there, GitHub has it as it was, and the feed lost it
                else:
                    verdicts.append(LATER if at(row) >= late else UNTOLD if at(row) > at(mine) else fault)
                if verdicts[-1] == BEHIND and behind is not None:
                    behind.add(n or _at(mine, "number"))
                if verdicts[-1] == WRONG and wrong is not None:
                    which = next((one for one in (n, _at(row, "number"), _at(mine, "number"), _at(row, "id"), _at(mine, "id")) if _number(one) and one > 0), None)
                    wrong |= {(place_of(path), which)} if which else set()
                looked += verdicts[-1] in (WRONG, BEHIND) and place_of(path) in WORK and better(mine, row)
            if verdicts == [SAME] and path.partition("?")[0] in ("pulls", "issues"):      # the same rows: in the same order too?
                order = Listed(path).order
                verdicts += [WRONG if path in folded.patched or said_at.keys() & ours.keys() else UNTOLD] if [order(row)[0] for row in said] != [order(row)[0] for row in theirs] else []
            if verdicts == [SAME] and path not in folded.patched:
                continue
            if verdicts == [SAME] and place_of(path) in WORK:      # right: each thing in it is counted by itself below, but for those that would have waited
                if held and first is not None and path in first and not moved(held, folded.answers, path).keys() - moved(held, first, path).keys():
                    continue
                verdicts = [TO_ASK]
        counts = out.setdefault(max(verdicts, key=OUTCOMES.index), {})
        counts[place_of(path)] = counts.get(place_of(path), 0) + 1
    shown_right = right(held, first, asked, said_at.keys()) if held and first else {}
    if shown_right:
        out[SAME] = {**out.get(SAME, {}), **shown_right}
    return out, looked


def saw(fed: Fed, held: dict, at: float, asked: dict, read_at: float) -> dict:
    """{one of SAW: how many} of what this reading's rows, and what GitHub then answered, show to have happened. For counting
    alone: nothing else goes by it."""
    out, view = collections.Counter(), _View(held)
    if at and read_at - at >= DAY:                       # (0: there was no copy, and nobody knows how long it was quiet)
        out["after a quiet day"] = 1
    for n, row in {(row["kind"], row["value"]["number"]): row for row in fed.rows if "value" in row}.items():      # (the last of each)
        new, was = row["value"], view.held("pulls" if row["kind"] == "change" else "issues", n[1])
        out["labels"] += was is not None and labelled(was) != labelled(new)
        out["old"] += was is not None and str(was.get("updated_at") or "") >= new["updated_at"]
        if row["kind"] == "change":
            out["merged"] += bool(new["merged_at"]) and not _at(was, "merged_at")
            out["new version"] += was is not None and _at(was, "head", "sha") != new["head"]["sha"]
            out["branch renamed"] += was is not None and any(_at(was, end, "ref") != new[end]["ref"] for end in ("head", "base"))
            out["from a fork"] += str(_at(new, "head", "repo", "full_name") or fed.of[0]).lower() != fed.of[0]
    out["request deleted"] = len({row["n"] for row in fed.rows if row["kind"] == "gone" and row["what"] == "request"})
    gone = {row["n"] for row in gone_in(held, fed) if row["what"] == "comment"}
    for path, (_, text) in asked.items():
        place, new, was = place_of(path), _things(json.loads(text)), _things(view.get(path))
        if place == "comments" and path not in held or place == "statuses" and not at or place not in ("comments", "statuses", "runs"):
            continue
        if place == "comments":
            out["record deleted"] += len({n for n in gone & was.keys() if n not in new})
            out["record edited"] += len({n for n in gone & was.keys() & new.keys()})
        for n in new.keys() - was.keys():
            if place == "statuses":
                out["sent back"] += _at(new[n], "context") == review_gate.CONTEXT and _at(new[n], "state") == "failure" and str(_at(new[n], "created_at") or "") >= _stamp(at - SETTLING)
            elif path in held and "/workflows/" in path and "branch=" in path:      # (how a line's releases are asked for: events.release_events)
                out["released"] += _at(new[n], "status") == "completed" and _at(new[n], "conclusion") == "success"
    return {word: out[word] for word in SAW if out[word]}


OF_ROWS = " of told rows"        # after `same`: how it has counted since 0.160.16. What a line without it says is the `same` is another count (" of rows": that of 0.160.14)
BEHIND_SAID = 30                 # numbers of what was behind, at most, in one line
WRONG_SAID = 30                  # and of what was different


def line(number: int, fed: Fed, found: dict, looked: int, whole: bool, seen: dict | None = None, behind=(), wrong=()) -> str:
    """The comparison in one line for the log: fixed words and numbers, and nothing else of anything. `behind`: the changes and
    requests that were, by GitHub's numbers for them, so that one that goes on being so is seen (hosting/feed_count.py). `wrong`: what was different, each by what it is of and
    GitHub's number for it, so that its cause can be looked for."""
    def counted(of):
        return f"{sum(of.values())}" + (f" ({', '.join(f'{name} {n}' for name, n in sorted(of.items()))})" if of else "")
    return f"Feed of {number}, {'whole' if whole else 'part'}: told {counted(fed.told)}, rows {len(fed.rows)}, missed {int(fed.missed is not None)}; " \
        + ", ".join(f"{outcome} {counted(found.get(outcome, {}))}{OF_ROWS if outcome == SAME else ''}" for outcome in OUTCOMES) + f"; better {looked}" \
        + (f"; behind {', '.join(str(n) for n in sorted(behind)[:BEHIND_SAID])}" if behind else "") \
        + (f"; different {', '.join(f'{place} {n}' for place, n in sorted(wrong)[:WRONG_SAID])}" if wrong else "") \
        + (f"; saw {', '.join(f'{word} {n}' for word, n in seen.items())}" if seen else "") + "."


def _asked_of(fed: Fed) -> dict:
    """{what: {number: the newest row or need that names it}} for everything in the feed."""
    out = {what: {n: i for n, i in fed.needs.get(what, [])} for what in NEEDS}
    for row in fed.rows:
        if row["kind"] in ("change", "request"):
            n, what = row["value"]["number"], "changes" if row["kind"] == "change" else "requests"
            out[what][n] = max(row["i"], out[what].get(n, 0))
    return out


def _told_apart(rows_: list, folded: Folded) -> list:
    """The rows left to show once those about whatever GitHub is still to be asked are out: everything a row says of a
    change or a request, and that a request is gone. That a record which said "pass" is gone is still taken [S1b]: it adds
    nothing to the page, it takes a pass off it."""
    asked = folded.needs["changes"] | folded.needs["requests"] | folded.needs["comments"]
    lists = {path.partition("?")[0] for path in folded.asked if path.startswith(("pulls?", "issues?"))}      # one that cannot be told is not shown changed, so neither is what would have changed it
    held_back = {"change": lists, "request": lists & {"issues"}}
    return [row for row in rows_ if not ("value" in row and (row["value"]["number"] in asked or held_back[row["kind"]]) or row["kind"] == "gone" and row["what"] == "request" and row["n"] in asked)]


def shown(answers: dict, at: float, fed: Fed, known: frozenset) -> dict:
    """What the page may be drawn with before GitHub is asked: {question: answer}, in place of the held ones.

    `fold` says what may be taken from a delivery at all: only what makes a change look worse, or the same. This holds back
    more: NOTHING a row says is shown of a number GitHub is still to be asked about. That one stays as GitHub last said
    it. Where `fold` forgets an answer, the answer held stands, as it stands on the page now. (So a change just opened, or a new
    version of one, comes with GitHub's first word about it.)"""
    rows_ = fed.rows
    while True:
        folded = fold(answers, at, fed._replace(rows=rows_), known)
        left = _told_apart(rows_, folded)
        if len(left) == len(rows_):
            break
        rows_ = left                                     # (without those rows others may fold otherwise: looked at again, and there are fewer each time)
    return {path: folded.answers[path] for path in folded.patched}


READY = 60                       # numbers about changes shown as ready that one reading asks, over ASKS: two for each of thirty
SECOND_LOOK = 20                 # seconds: GitHub's answer about what carries no time of its own (a status, a check, a comment) counts as knowing of a delivery once it was asked this long after
ASKS = 30                        # numbers one project's deliveries may have GitHub asked about in a minute [S7], but for what is shown as ready (READY); the rest are kept for the next reading (`Seen.dropped`)


def open_still(seen: Seen, held: dict, asked: dict, whole: bool) -> tuple[list, set]:
    """What a reading leaves in the feed because GitHub's answer does not know of it yet: (rows, {(what, number, i)}). GitHub
    may answer "not modified", from before it, a moment after a delivery. So a row goes only when GitHub's own time for the
    thing is as late as the row's; and what has no time, once it was asked SECOND_LOOK after it came. Nothing stays past two
    whole readings' time: what GitHub says then stands. But a number that was not asked about at all (`Seen.dropped` too) stays
    until it is, or everything is."""
    now = _View({**held, **asked})
    age = lambda i: seen.at - i / 1_000_000              # noqa: E731
    paths = {tuple(path.partition("?")[0].split("/")[:3]) for path in asked}

    def was_asked(what, n):
        if what == "commits":
            return any(part[:2] == ("commits", str(n)) for part in paths) or not any(path.startswith(f"commits/{n}/") for path in held)
        return any(part[-1] == "runs" for part in paths) if what == "runs" else any(part[:2] in (("pulls", str(n)), ("issues", str(n))) or part == ("issues",) and what != "comments" for part in paths)      # (GitHub's lists of issues hold the changes too, and no comment)

    def left_out(what, n):
        return (what if what in ("commits", "runs") else "changes", n) in (seen.dropped or ())

    def knows(row):
        said = now.held("pulls" if row["kind"] == "change" else "issues", row["value"]["number"])
        return str(_at(said, "updated_at") or "") >= row["value"]["updated_at"]
    young = [row for row in seen.fed.rows if age(row["i"]) < 600]
    rows_ = [row for row in young if ("value" in row and not knows(row)) or ("value" not in row and age(row["i"]) < SECOND_LOOK)]
    behind = {row["value"]["number"] for row in rows_ if "value" in row}
    return rows_, {(what, n, i) for what, pairs in seen.fed.needs.items() for n, i in pairs if not whole and (left_out(what, n) or not was_asked(what, n)) or age(i) < 600 and (n in behind or age(i) < SECOND_LOOK)}


class Seen(collections.namedtuple("Seen", "number fed at who on share dropped", defaults=(False, None, None))):
    """What the feed held when a reading began, and whose reading it is. `on`: may the page be drawn with it (`Feed.on`)?
    `share`: [when this minute began, how many numbers were asked about in it], for this project on this copy.
    `dropped`: {(what, number)} there was no share left for in this reading (`asks`): the page is not whole while there is any."""

    def known(self, held: dict) -> frozenset:
        return writers(held) | {self.who.lower() if self.who else ""}

    def shown(self, held: dict, at: float) -> dict:
        return shown(held, at, self.fed, self.known(held)) if self.on else {}

    def young(self) -> bool:
        """Did anything here come less than SECOND_LOOK before this reading?"""
        return any(self.at - i / 1_000_000 < SECOND_LOOK for i in [*(row["i"] for row in self.fed.rows), *(i for pairs in self.fed.needs.values() for _, i in pairs)])

    def asks(self, told: dict, before) -> dict | None:
        """The numbers this reading asks GitHub about: those the marks name (`told`, News.numbers_since) and those the feed does.
        Whatever is about a change that stands ready on the page as it is (`before`, its report) is among them, whatever was asked
        before, READY of it at most: it may not go on standing so on an answer from before a delivery. Of the rest the newest first, and ASKS a minute at most;
        those left out are `dropped`. None: ask everything, as it is not known what is shown, or too many were left out to keep."""
        if not isinstance(before, dict):
            return None
        ready = [one for one in before.get("open") or [] if one.get("stands") == "ready"]
        numbers, heads = {one.get("number") for one in ready}, {one.get("head") for one in ready}
        ours, now = _asked_of(self.fed), self.at
        ours = {"changes": {**{n: 0 for n in told["changes"]}, **ours["changes"], **ours["requests"], **ours["comments"]}, "commits": {**{n: 0 for n in told["commits"]}, **ours["commits"]},
                "runs": {**{n: 0 for n in told["runs"]}, **ours["runs"]}}
        for row in self.fed.rows:
            if row["kind"] == "change":
                ours["commits"][row["value"]["head"]["sha"]] = row["i"]
                if row["value"]["number"] in numbers:
                    heads.add(row["value"]["head"]["sha"])
        if self.share is not None and now - self.share[0] >= 60:
            self.share[:] = [now, 0]
        left = max(0, ASKS - self.share[1]) if self.share is not None else ASKS
        first = lambda what, n: what == "changes" and n in numbers or what == "commits" and n in heads      # noqa: E731
        wanted = sorted(((first(what, n), i, what, n) for what, of in ours.items() for n, i in of.items()), key=lambda one: (*one[:3], str(one[3])), reverse=True)
        always = min(READY, sum(one[0] for one in wanted))
        chosen, rest = wanted[:max(left, always)], wanted[max(left, always):]
        if rest and self.dropped is None or any(sum(one[2] == what for one in rest) + len(self.fed.needs.get(what, [])) > MOST for what in ours):
            return None
        if rest:
            self.dropped.update((what, n) for _, _, what, n in rest)
        if self.share is not None:
            self.share[1] += len(chosen)
        return {what: frozenset(n for _, _, of, n in chosen if of == what) for what in ours}


class Feed:
    """The floor's side of the table. Used only by the stored copy (copied.Copies), which asks the door first."""

    def __init__(self, store, clock=time.time, accounts=(), on: bool = False):
        self.on, self.asked = on, {}                     # `on`: is the page drawn with it? Else it is only held against GitHub. `asked`: {project: Seen.share}
        self.store, self.clock, self.accounts = store, clock, frozenset(accounts)      # `accounts`: the list the receiver keeps by (FACTORY_FEED_ACCOUNTS)

    def keeps(self, account) -> bool:
        """Is the feed for the repositories of this account? By GitHub's number for it, as it says who owns the repository now."""
        return _number(account) and account in self.accounts

    def clear(self, number: int) -> None:
        """This repository's account is not on the list: whatever is here is from when it was, or from another account."""
        if any(_get(self.store, name) is not None for name in (watched(number), key(number))):
            remove(self.store, number)

    def stands(self, number: int) -> bool:
        """Is there still somebody's look written down here? Not once the project was taken away; and no when it cannot be told: the
        copy is then not kept long, or not at all, and the next reading asks GitHub more."""
        try:
            return bool(_get(self.store, watched(number)))
        except Exception:  # noqa: BLE001  (whatever it was: no reading fails for it)
            return False

    def look(self, number: int, account: int, project: str) -> None:
        """Somebody let in, who may write, is having the project read: written down at most once a day, and before it that this
        account has something here (removal.begin). An account of too many projects has no feed for one more."""
        now = self.clock()
        at = _at((_get(self.store, watched(number)) or stores.Item({}, None, None)).value, "at")
        if (not _time(at, now) or now - at >= DAY) and removal.begin(self.store, account, number, project, now):
            self.store.put(watched(number), {"at": now}, until=now + DAYS * DAY)
            try:                                         # looked at again once it is written, as in `leave`: it may have been taken away in between,
                stays = removal.stands(self.store, account, number)      # and what is not written down there would never be found again
            except stores.StoreError:
                stays = False
            if not stays:
                self.store.delete(watched(number))

    def read(self, number: int, of: list, who: str | None = None) -> Seen | None:
        """What is there, when it is of this very repository as GitHub names it to this person; None for no feed, but where the page is
        drawn from it (`on`): then that there is nothing. `who`: their login, when GitHub has just said that they may write."""
        now, item = self.clock(), _get(self.store, key(number))
        fed = parsed(item.value, now) if item else None
        if fed is None or fed.of != of:
            return Seen(number, Fed(of, [], {}, {}, None), now, who, True, self.asked.setdefault(number, [now, 0])) if self.on else None      # (`dropped` None: there is nowhere to keep one)
        return Seen(number, fed, now, who, self.on, self.asked.setdefault(number, [now, 0]), set())

    def against(self, seen: Seen, held: dict, at: float, asked: dict, whole: bool) -> str:
        """The rows seen, folded into the copy as it was before a reading (`held`, made at `at`) and held against what GitHub
        then said (`asked`); they are then taken out. -> the log's line."""
        folded = fold(held, at, seen.fed, seen.known(held))
        said_at = {}
        for row in seen.fed.rows:
            if "value" in row:
                said_at[row["value"]["number"]] = max(said_at.get(row["value"]["number"], ""), row["value"]["updated_at"])
        behind, wrong = set(), set()
        told_of = frozenset("branches/" + urllib.parse.quote(row["branch"], safe="") if row["kind"] == "tip" else "final commits/" + commit
                            for row in seen.fed.rows if row["kind"] in ("tip", "merged") for commit, _ in row.get("commits") or [(None, None)])
        found, looked = compare(folded, asked, seen.at, said_at, held, behind, wrong, told_of, shown(held, at, seen.fed, seen.known(held)))
        rows_, needs = open_still(seen, held, asked, whole) if seen.on else ([], set())      # (only held against GitHub: every reading takes out all it has compared, as it always did)
        done = self.taken(seen, [*rows_, *([] if whole else folded.gone)], needs, frozenset() if whole or not seen.on else seen.dropped or frozenset())
        return line(seen.number, seen.fed, found, looked, whole, saw(seen.fed, held, at, asked, seen.at), behind, wrong) + ("" if done else " It could not be taken out, and is folded again.")

    def taken(self, seen: Seen, but=(), still=frozenset(), dropped=frozenset()) -> bool:
        """Take out what was there at `seen`, and only that; `but` these rows, and `still` these numbers. What was dropped and is in no
        need here (only a mark or a row named it) is put with them, for the next reading. When it cannot be, it stays, and is folded again."""
        if not (seen.fed.rows or seen.fed.needs or seen.fed.told or seen.fed.missed or dropped):
            return True                                  # there was nothing
        needs = {(what, *pair) for what, pairs in seen.fed.needs.items() for pair in pairs} - still
        for _ in range(TRIES):
            now, item = self.clock(), _get(self.store, key(seen.number))
            fed = parsed(item.value, now) if item else None
            if fed is None or fed.of != seen.fed.of:
                return False
            left = {what: [pair for pair in pairs if (what, *pair) not in needs] for what, pairs in fed.needs.items()}
            for what, n in sorted(dropped, key=str):
                if not any(pair[0] == n for pair in left.get(what, [])):
                    left[what] = [*left.get(what, []), [n, int(seen.at * 1_000_000)]]
            told = {kind: n - seen.fed.told.get(kind, 0) for kind, n in fed.told.items()}
            value = {**item.value, "rows": [row for row in fed.rows if row in but or row not in seen.fed.rows], "needs": {what: pairs for what, pairs in left.items() if pairs},
                     "told": {kind: n for kind, n in told.items() if n > 0}, "missed": None if fed.missed == seen.fed.missed else fed.missed}
            if self.store.put_if(key(seen.number), value, item.version, until=now + DAYS * DAY) is not None:
                return True
        return False
