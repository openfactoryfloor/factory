"""Which projects a hosted floor serves: a fixed list given at start, or one small record per project in the store.

    python3 -m factory.served put OWNER/REPO --repo NUMBER --show always|public [--decide] [--days N | --until DATE]
    python3 -m factory.served remove OWNER/REPO
    python3 -m factory.served show OWNER/REPO           (ends 0 for a record that is used, 3 for none that is)

(The floor's store and address are given as the floor is given them: --store or FACTORY_STORE, --hosted or
FACTORY_HOSTED. docs/SERVERLESS.md, "Projects kept as records in the store".)

READ ONLY BY A LISTED FLOOR (FACTORY_PROJECTS=store: app.listed), which THIS VERSION REFUSES AT START (app.REACH):
so no floor reads the records yet, and every floor serves the projects it is given at start through `Fixed`. A
listed floor asks `Listed.has` in one place for each question (app.Floors.floor, OnDemand.get, the jobs event), and
applies the rules below where GitHub says what a repository is (app.Floors._reach, app.Projects._still_let_in).

ONLY EVER A NO. What a floor serves can only withhold a project, never reveal one: GitHub still decides who may see
what, person by person, as it always has. A project is served only when everything below says yes; anything this
code is not sure of is a no.

TWO KINDS of "what this floor serves", each with one question, `has(project)`: the project's Entry, or None.

    Fixed(names)     the names given at start, as today. Each is matched exactly as given, as today; each is
                     shown whatever its visibility, may be decided on (subject to the floor's own --decide), and
                     has no repository number to compare.
    Listed(store)    one record per project in the store, added and removed while the floor runs by whoever runs
                     it (the command below, or their own tooling writing the same record).

THE RECORD is kept under `project/` and the project's name in small letters (`project/owner/repo`). GitHub takes
capitals and small letters in a name as the same. A name is only ever what app.PROJECT allows (letters, digits,
`_`, `.`, `-`, and one `/`), all of them characters the store's names allow, so the name is used as it is and
nothing needs to be encoded: two projects GitHub tells apart never share a name, and every name has exactly two
`/`, so none can be read as anything the floor keeps under another family (store.py, shared.py). Its value:

    format    1
    id        OWNER/REPO as given when it was put (it must be the key's name, but for capitals)
    repo      GitHub's own number for the repository, a whole number above 0. A repository renamed away, and another
              made later at the old name, is a different number: the newcomer is not served under the old record
    show      "always": served whatever the repository's visibility. "public": served only while GitHub says it is public
    decide    true or false: whether the deciding buttons may be offered for it (and the floor's own --decide as well)
    until     (only when it has a lease) when it lapses: seconds since 1970, the same as the store's own ending

THE STORE'S ENDING IS THE ONE THAT COUNTS. A record put with a lease is given it as the store's `until`, so a lease
that is not renewed simply stops being there (store.py). It is written in the value too, for whoever reads it; if
the value says an ending, it must be the store's exactly, or the record is not used.

FAIL CLOSED. A record that is not there, has lapsed, is of another format, has a field missing, of the wrong kind,
out of range or not known, or whose `id` is not the project it was found under, is not served: the same answer as
no record at all. A store that cannot be asked, or refuses, is neither a yes nor a no: Unavailable, and the caller
says it cannot answer just now.

A SHORT MEMORY. Listed remembers each answer (a yes or a no, never a failure) for CACHE_SECONDS, never past the
record's own ending, so that a floor does not ask the store on every request. A record removed, or put, is seen
by every copy of the floor within that time.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import math
import os
import re
import sys
import threading
import time

# (store.py is loaded only where a store is used, Listed and the command: the app loads this module, and a server
# that was given no table loads nothing of the store. tests/test_shared_start.py.)

# The same pattern as app.PROJECT (tests/test_served.py keeps them equal). Repeated here so that app.py can load this
# module without either loading the other first.
PROJECT = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}")
PREFIX = "project/"
FORMAT = 1
SHOW = ("always", "public")
FIELDS = {"format", "id", "repo", "show", "decide"}
LARGEST_NUMBER = 2 ** 63 - 1     # GitHub's numbers are far smaller; larger is not one of them
CACHE_SECONDS = 5                # how long one copy of the floor goes on with an answer before it asks the store again
CACHE_ROOM = 2000                # how many answers it remembers at most
DAY = 86_400

Entry = collections.namedtuple("Entry", "id repo show decide until")
Entry.__doc__ = """One project a floor serves. `repo` is None for a project given at start (nothing to compare);
`until` is None when it has no lease."""


class Unavailable(Exception):
    """The list could not be read just now: neither served nor not served. The message is safe to show."""


def key(project: str) -> str | None:
    """The store's name for a project's record, or None when it is not a project's name at all."""
    return PREFIX + project.lower() if isinstance(project, str) and PROJECT.fullmatch(project) else None


def _number(value) -> bool:
    return type(value) is int and 0 < value <= LARGEST_NUMBER        # (not True or False, not 1.0)


def entry(project: str, item) -> tuple[Entry | None, str]:
    """(The Entry the store's item makes for this project, or None; and why not, in words.) Pure: nothing is asked."""
    if key(project) is None:
        return None, "that is not a project's name (OWNER/REPO)"
    if item is None:
        return None, "there is no record"
    value, ends = item.value, item.until
    if not isinstance(value, dict):
        return None, "the record is not an object"
    unknown = set(value) - FIELDS - {"until"}
    if unknown:
        return None, f"the record has a field this version does not know ({sorted(unknown)[0][:40]!r})"
    if value.get("format") != FORMAT or type(value.get("format")) is not int:
        return None, "the record is of a format this version does not know"
    missing = FIELDS - set(value)
    if missing:
        return None, f"the record has no {sorted(missing)[0]!r}"
    named = value["id"]
    if not isinstance(named, str) or not PROJECT.fullmatch(named):
        return None, "the record's id is not OWNER/REPO"
    if named.lower() != project.lower():
        return None, "the record's id is not the project it is kept under"
    if not _number(value["repo"]):
        return None, "the record's repo is not GitHub's number for a repository (a whole number above 0)"
    if not isinstance(value["show"], str) or value["show"] not in SHOW:
        return None, "the record's show is neither \"always\" nor \"public\""
    if type(value["decide"]) is not bool:
        return None, "the record's decide is neither true nor false"
    if ends is not None and not _number(ends):
        return None, "the store's ending for the record cannot be read"
    if "until" in value and (not _number(value["until"]) or value["until"] != ends):
        return None, "the ending the record says is not the store's own"
    return Entry(named, value["repo"], value["show"], value["decide"], ends), ""


def record(project: str, repo: int, show: str, decide: bool, until: int | None = None) -> dict:
    """The value to keep for a project. ValueError, in words, for anything that is not one."""
    if key(project) is None:
        raise ValueError("A project is given as OWNER/REPO: letters, digits, _, . and -, and one /.")
    if not _number(repo):
        raise ValueError("--repo is GitHub's number for the repository: a whole number above 0.")
    if show not in SHOW:
        raise ValueError("--show is always or public.")
    if type(decide) is not bool:
        raise ValueError("decide is true or false.")
    if until is not None and not _number(until):
        raise ValueError("The ending is a time after 1970, in whole seconds.")
    return {"format": FORMAT, "id": project, "repo": repo, "show": show, "decide": decide, **({"until": until} if until is not None else {})}


# THE RULES THE LATER WIRING APPLIES, with what GitHub says of the repository being asked about. Pure.

def matches(found: Entry | None, repository_id) -> bool:
    """Is the repository GitHub reports (its number) the one this entry was put for? A project given at start has no
    number (Fixed: as today, it is matched by its name). Anything that is not a number is a no."""
    if found is None or not _number(repository_id):
        return False
    return found.repo is None or found.repo == repository_id


def public(repository) -> bool:
    """Does GitHub's own description of a repository (GET /repos/OWNER/REPO) say it is public? Only `private: false`,
    with `visibility` "public" when it is given, is a yes."""
    return isinstance(repository, dict) and repository.get("private") is False and repository.get("visibility", "public") == "public"


def shown(found: Entry | None, is_public) -> bool:
    """May the project be served at the repository's visibility now? `always`: whatever it is. `public`: only while
    GitHub says it is public (`is_public` exactly True)."""
    if found is None:
        return False
    return found.show == "always" or (found.show == "public" and is_public is True)


def serves(found: Entry | None, repository) -> bool:
    """Both rules at once, given GitHub's description of the repository: its number is the entry's, and its
    visibility lets it be shown."""
    return isinstance(repository, dict) and serves_as(found, repository.get("id"), public(repository))


def serves_as(found: Entry | None, repository_id, is_public) -> bool:
    """Both rules at once, given only the repository's number and whether it is public (`is_public` exactly True),
    as worked out already from what GitHub said of it elsewhere (reach.py: a list of repositories, not one's own
    description). The same rules as `serves`, which asks this."""
    return matches(found, repository_id) and shown(found, is_public)


def may_decide(found: Entry | None) -> bool:
    """May the deciding buttons be offered for this project? (The floor's own --decide must say so as well.)"""
    return found is not None and found.decide is True


class Fixed:
    """The projects given at start: today's floor. Matched exactly as given."""

    def __init__(self, names):
        names = tuple(names)
        bad = [name for name in names if not isinstance(name, str) or not PROJECT.fullmatch(name)]
        if bad:
            raise ValueError("Each project is given as OWNER/REPO.")
        self.names = names

    def has(self, project: str) -> Entry | None:
        return Entry(project, None, "always", True, None) if isinstance(project, str) and project in self.names else None


class Listed:
    """One record per project in the store (`store`: store.Memory or store.Dynamo, under the floor's own address).
    It cannot list them: the store finds a record only by its name."""

    def __init__(self, store, clock=time.time, seconds: float = CACHE_SECONDS, room: int = CACHE_ROOM):
        self.store, self.clock, self.seconds, self.room = store, clock, seconds, room
        self.lock, self.held = threading.Lock(), {}      # key: (when asked, until when it may be used, Entry or None)

    def has(self, project: str) -> Entry | None:
        """The project's Entry, or None when it is not served. Unavailable when the store cannot say."""
        name = key(project)
        if name is None:
            return None
        now = self.clock()
        with self.lock:
            held = self.held.get(name)
            if held is not None and held[0] <= now < held[1]:
                return held[2]                           # (the same record, whichever capitals it is asked in)
        from . import store as stores                    # noqa: PLC0415  (above)
        try:
            item = self.store.get(name)
        except stores.StoreError:
            raise Unavailable("The list of projects this floor serves could not be read just now.") from None
        found, _ = entry(project, item)
        if found is not None and found.until is not None and found.until <= now:
            found = None                                 # (the store says so too: this is the same rule, here)
        ends = now + self.seconds if found is None or found.until is None else min(now + self.seconds, found.until)
        with self.lock:
            if len(self.held) >= self.room:
                self.held = {k: v for k, v in self.held.items() if v[0] <= now < v[1]}
                if len(self.held) >= self.room:
                    self.held = {}
            self.held[name] = (now, ends, found)
        return found


# THE COMMAND.

def _until(args, now: float) -> int | None:
    """When a record put now lapses, in whole seconds, or None. ValueError, in words."""
    if args.days is not None:
        if not 1 <= args.days <= 3650:
            raise ValueError("--days is a whole number of days from 1 to 3650.")
        return int(math.ceil(now)) + args.days * DAY
    if args.until is None:
        return None
    text = args.until.strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            when = datetime.datetime.fromisoformat(text).replace(tzinfo=datetime.timezone.utc)
        else:
            when = datetime.datetime.fromisoformat(text.replace("Z", "+00:00") if text.endswith("Z") else text)
            if when.tzinfo is None:
                raise ValueError
    except ValueError:
        raise ValueError("--until is a date (2027-01-31, the start of that day in UTC) or a time with its offset (2027-01-31T12:00:00Z).") from None
    ends = int(math.ceil(when.timestamp()))
    if ends <= now:
        raise ValueError("--until is already past.")
    return ends


def _when(seconds: int) -> str:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def said(found: Entry) -> str:
    """An entry in plain words."""
    shows = "whatever its visibility" if found.show == "always" else "only while GitHub says it is public"
    decides = "the deciding buttons offered where the floor itself allows deciding" if found.decide else "no deciding buttons"
    ends = f"until {_when(found.until)}, unless it is put again before then" if found.until is not None else "until it is removed"
    return f"{found.id} (GitHub's repository number {found.repo}) is served {shows}, with {decides}, {ends}."


def _repo(text: str) -> int:
    """--repo: GitHub's number for a repository as plain digits, 0 to 9 alone, with no sign, space or leading zero."""
    if not re.fullmatch(r"[1-9][0-9]{0,18}", text) or not _number(int(text)):
        raise argparse.ArgumentTypeError("GitHub's number for the repository is plain digits (0 to 9), a whole number above 0 with no sign, space or leading zero.")
    return int(text)


def main(argv: list[str] | None = None, environ=None, make=None, clock=time.time) -> int:
    """`make(where, environ, space)`: the store (store.named, unless the tests give another). Ends with 0 when it
    did what was asked (for `show`: a record that is used was shown), 1 when the store could not be asked or refused,
    2 when what it was given cannot be used, and 3 when `show` finds no record that is used for the project (none,
    lapsed, or one that cannot be used)."""
    from . import store as stores                        # noqa: PLC0415  (above)
    environ = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(prog="python3 -m factory.served",
                                     description="Keep the record of one project a hosted floor serves, in the floor's store. This version of the app does not read it yet.")
    parser.add_argument("--store", metavar="WHERE", default=environ.get("FACTORY_STORE", ""), help="the floor's store: dynamodb://TABLE (default: FACTORY_STORE)")
    parser.add_argument("--hosted", metavar="ADDRESS", default=environ.get("FACTORY_HOSTED", ""), help="the floor's address, https://NAME, under which its "
                        "records are kept (default: FACTORY_HOSTED)")
    steps = parser.add_subparsers(dest="step", required=True)
    put = steps.add_parser("put", help="serve a project: write its record, in place of any there")
    put.add_argument("project", metavar="OWNER/REPO")
    put.add_argument("--repo", type=_repo, required=True, metavar="NUMBER", help="GitHub's number for the repository (its `id`)")
    put.add_argument("--show", choices=SHOW, required=True, help="always: whatever its visibility; public: only while it is public")
    put.add_argument("--decide", action=argparse.BooleanOptionalAction, default=False, help="whether the deciding buttons may be offered (default: no)")
    lease = put.add_mutually_exclusive_group()
    lease.add_argument("--days", type=int, metavar="N", help="lapse N days from now unless put again (default: no lapse)")
    lease.add_argument("--until", metavar="DATE", help="lapse at this date (UTC) or time (with its offset)")
    steps.add_parser("remove", help="stop serving a project: remove its record").add_argument("project", metavar="OWNER/REPO")
    steps.add_parser("show", help="say what the record for a project says").add_argument("project", metavar="OWNER/REPO")
    args = parser.parse_args(argv)
    if key(args.project) is None:
        print("A project is given as OWNER/REPO: letters, digits, _, . and -, and one /.", file=sys.stderr)
        return 2
    from . import app                                    # noqa: PLC0415  the floor's own reading of its address, so the records are under the name it reads
    try:
        site = app.Site(args.hosted)
    except ValueError:
        site = None
    if site is None or not site.hosted:
        print("--hosted (or FACTORY_HOSTED) takes the floor's address, such as https://floor.example.com: its records are kept under it.", file=sys.stderr)
        return 2
    try:
        table = (make or stores.named)(args.store, environ, space=site.host)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    name = key(args.project)
    try:
        if args.step == "put":
            try:
                until = _until(args, clock())
                value = record(args.project, args.repo, args.show, args.decide, until)
            except ValueError as e:
                print(str(e), file=sys.stderr)
                return 2
            table.put(name, value, until=until)
            print(f"Put. {said(Entry(args.project, args.repo, args.show, args.decide, until))} This version of the app does not read the list yet.")
            return 0
        if args.step == "remove":
            there = table.get(name) is not None
            table.delete(name)
            print(f"Removed the record for {args.project}." if there else f"There was no record for {args.project}: nothing to remove.")
            return 0
        item = table.get(name)
        found, why = entry(args.project, item)
        if found is not None and found.until is not None and found.until <= clock():
            found, why = None, "the record has lapsed"
        if found is not None:
            print(said(found))
            return 0
        if item is None:
            print(f"There is no record for {args.project}: it is not served.")
        else:
            print(f"There is a record for {args.project}, but it cannot be used, so it is not served: {why}.")
        return 3
    except stores.StoreError as e:
        print(f"The store: {e}" + (f" Whether it was changed is not known: `show {args.project}` says what it holds." if args.step != "show" else ""), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
