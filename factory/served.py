"""Which projects a hosted floor serves: a fixed list given at start, or one small record per project in the store.

    python3 -m factory.served put OWNER/REPO --repo NUMBER --show always|public [--decide] [--days N | --until DATE]
    python3 -m factory.served remove OWNER/REPO [--number NUMBER]
    python3 -m factory.served show OWNER/REPO           (ends 0 for a record that is used, 3 for none that is)

(`remove` also removes what the floor keeps of the project: its stored copy, and what GitHub's deliveries said of it,
where --copy and --feed, or FACTORY_COPY and FACTORY_GITHUB_FEED, name their tables. It says so when it could not, and
ends 1 when something may be left. So does `put` with another repository's number, of what is kept under the old one.)

(The floor's store and address are given as the floor is given them: --store or FACTORY_STORE, --hosted or
FACTORY_HOSTED. Its AWS access is taken as a floor takes it, or else from the `aws` command line you are signed in
to: `command_access`, below. docs/SERVERLESS.md, "Projects kept as records in the store".)

READ ONLY BY A LISTED FLOOR (FACTORY_PROJECTS=store: app.listed). Every other floor serves the projects it is given
at start through `Fixed`. A listed floor asks `Listed.has` in one place for each question (app.Floors.floor,
OnDemand.get, the jobs event), and applies the rules below where GitHub says what a repository is
(app.Floors._reach, app.Projects._still_let_in).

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
    decide    true or false, and read by nothing from 0.160.44: a person may decide where the floor does (its own
              --decide) and GitHub lets them write. Still written, so that an earlier version can read the record
    until     (only when it has a lease) when it lapses: seconds since 1970, the same as the store's own ending

THE STORE'S ENDING IS THE ONE THAT COUNTS. A record put with a lease is given it as the store's `until`, so a lease
that is not renewed simply stops being there (store.py). It is written in the value too, for whoever reads it; if
the value says an ending, it must be the store's exactly, or the record is not used.

FAIL CLOSED. A record that is not there, has lapsed, is of another format, has a field missing, of the wrong kind,
out of range or not known, or whose `id` is not the project it was found under, is not served: the same answer as
no record at all. So is an item the store holds under the record's name that is not a value at all (an attribute
missing or of the wrong type, text that is not JSON, nesting too deep to read: store.Unreachable marked `unusable`):
the store answered, and what it holds cannot be used. That one is said in the log, by the record's name and never
its contents, at most once in SAY_SECONDS for each record on each copy. A store that cannot be asked, or refuses,
is neither a yes nor a no: Unavailable, and the caller says it cannot answer just now.

A SHORT MEMORY. Listed remembers each answer (a yes or a no, never a failure) for CACHE_SECONDS, never past the
record's own ending, so that a floor does not ask the store on every request. A record removed, or put, is seen
by every copy of the floor within that time.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import json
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
SAY_SECONDS = 300                # a record that cannot be used is said in the log at most once in this time, on each copy
ASK_SECONDS = 30                 # the command: how long the `aws` command is given to hand over its access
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


def numbers(text) -> frozenset:
    """A list of GitHub's numbers, with commas between. Anything that is not such a list whole is no list: empty."""
    parts = [p.strip() for p in str(text or "").split(",")]
    return frozenset(int(p) for p in parts) if all(re.fullmatch(r"[1-9][0-9]{0,18}", p) for p in parts) else frozenset()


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
    """May the deciding buttons be offered for this project? Yes, while it is served (its record's `decide` says nothing
    of it from 0.160.44): the floor's own --decide, and what GitHub lets each person do, say the rest."""
    return found is not None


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

    def __init__(self, store, clock=time.time, seconds: float = CACHE_SECONDS, room: int = CACHE_ROOM, say=None):
        self.store, self.clock, self.seconds, self.room = store, clock, seconds, room
        self.say = say or (lambda text: print(text, file=sys.stderr, flush=True))
        self.lock, self.held = threading.Lock(), {}      # key: (when asked, until when it may be used, Entry or None)
        self.told = {}                                   # key: when this copy last said its record cannot be used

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
        except stores.StoreError as e:
            if not getattr(e, "unusable", False):
                raise Unavailable("The list of projects this floor serves could not be read just now.") from None
            item = None                                  # the store answered: what it holds there is not a record. No record
            self._unusable(name, now)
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

    def _unusable(self, name: str, now: float) -> None:
        """Say, in one line and by its name alone, that a record cannot be used: at most once in SAY_SECONDS for
        each record on this copy, so that however often it is asked about, the log is not flooded."""
        with self.lock:
            said = self.told.get(name)
            if said is not None and said <= now < said + SAY_SECONDS:
                return
            if len(self.told) >= self.room:
                self.told = {k: v for k, v in self.told.items() if v <= now < v + SAY_SECONDS}
                if len(self.told) >= self.room:
                    self.told = {}
            self.told[name] = now
        self.say(f"The record {name} cannot be used: what the store holds under that name is not a record this floor can read, so that project is not served "
                 "until the record is put again or removed (python3 -m factory.served).")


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
    ends = f"until {_when(found.until)}, unless it is put again before then" if found.until is not None else "until it is removed"
    return f"{found.id} (GitHub's repository number {found.repo}) is served {shows}, with the deciding buttons offered where the floor itself allows deciding, {ends}."


def _repo(text: str) -> int:
    """--repo: GitHub's number for a repository as plain digits, 0 to 9 alone, with no sign, space or leading zero."""
    if not re.fullmatch(r"[1-9][0-9]{0,18}", text) or not _number(int(text)):
        raise argparse.ArgumentTypeError("GitHub's number for the repository is plain digits (0 to 9), a whole number above 0 with no sign, space or leading zero.")
    return int(text)


# THE COMMAND'S AWS ACCESS. A floor takes its access where a container is given it (keep.container_access: keys in
# the environment, or the address AWS hands a running container), and so does the command, first. Run on a person's
# own machine with neither, signed in to the `aws` command line with a named profile or single sign-on
# (AWS_PROFILE), the command asks `aws` for the access it signs in with: one fixed command, no shell, with a timeout,
# in the command's own environment (so AWS_PROFILE and AWS_REGION count as they do for `aws` itself). What it hands
# over is held in memory alone, as the container's own is: never printed, logged or written, never put in the
# environment or on a command line, and nothing `aws` says is repeated, since it could hold a secret. Only this
# command does this: a running floor never asks `aws` for anything.

AWS_COMMAND = ("aws", "configure", "export-credentials", "--format", "process")
NO_AWS = ("No AWS access was given in the environment (AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY), and the AWS command line (aws) could not be run here to ask for "
          "yours. Install the AWS CLI version 2, sign in with it (aws sso login, or aws configure), and run this again with AWS_PROFILE naming the profile that may write the table.")
OLD_AWS = ("The AWS command line here (aws) is too old to hand on the access it signs in with: it does not know `aws configure export-credentials`. Update it to a recent "
           "AWS CLI version 2, or give AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY in the environment, and run this again.")
NO_LOGIN = ("The AWS command line (aws) has no AWS access to hand on: it is not signed in, its sign-in has lapsed, or AWS_PROFILE names no profile it knows. "
            "Sign in (aws sso login, with AWS_PROFILE naming your profile), or set AWS_PROFILE to a profile that has access, and run this again. "
            "(What aws said is not repeated here; `aws sts get-caller-identity` shows whether it is signed in.)")
SLOW_AWS = (f"The AWS command line (aws) did not hand over its access within {ASK_SECONDS} seconds. Sign in again (aws sso login, with AWS_PROFILE naming your profile) "
            "and run this again.")
ODD_AWS = ("The AWS command line (aws) answered with something that is not AWS access this command can read. Check that aws is the AWS CLI version 2 and signed in "
           "(aws sts get-caller-identity), and run this again.")


def _ending(text):
    """`Expiration` as `aws` writes it (2026-12-07T12:00:00+00:00, or with Z), as a time; ValueError otherwise."""
    if not isinstance(text, str):
        raise ValueError
    when = datetime.datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
    return when if when.tzinfo is not None else when.replace(tzinfo=datetime.timezone.utc)


def from_aws_command(environ, run=None) -> dict:
    """The access the `aws` command line signs in with: {"id", "secret", "token", "until"}, as keep.container_access
    gives. keep.KeepError, in plain words that hold nothing `aws` said, when it cannot be had."""
    import subprocess                                    # noqa: PLC0415  only the command runs anything: the floor never loads it here
    from . import keep                                   # noqa: PLC0415  (above)
    problem, answer, run = "", None, run or subprocess.run
    try:
        done = run(list(AWS_COMMAND), stdin=subprocess.DEVNULL, capture_output=True, timeout=ASK_SECONDS, env=dict(environ), check=False)
    except FileNotFoundError:
        problem = NO_AWS
    except subprocess.TimeoutExpired:
        problem = SLOW_AWS
    except OSError:
        problem = NO_AWS
    else:
        if done.returncode != 0:
            # Only whether aws knows the command at all is looked for in what it said, and nothing of it is kept.
            problem = OLD_AWS if b"invalid choice" in bytes(done.stderr or b"").lower() else NO_LOGIN
        else:
            try:
                found = json.loads(done.stdout)
                if not isinstance(found, dict) or found.get("Version", 1) != 1:
                    raise ValueError
                given = [found.get("AccessKeyId"), found.get("SecretAccessKey"), found.get("SessionToken") or ""]
                if not all(isinstance(one, str) for one in given) or not given[0] or not given[1]:
                    raise ValueError
                answer = {"id": given[0], "secret": given[1], "token": given[2], "until": _ending(found["Expiration"]) if found.get("Expiration") else None}
            except Exception:  # noqa: BLE001  whatever it was, nothing of it is repeated
                problem = ODD_AWS
        done = None
    if answer is None:
        raise keep.KeepError(problem or ODD_AWS)        # (raised here, outside the handlers: no error of aws's is carried along with it)
    return answer


def command_access(environ, run=None):
    """The command's AWS access (keep.Access): the container's, where the environment gives it as a container is
    given it (keys, or the container's own address), and otherwise the `aws` command line's (`from_aws_command`)."""
    from . import keep                                   # noqa: PLC0415  (above)
    return keep.Access(lambda: keep.container_access(environ) if keep.given_access(environ) else from_aws_command(environ, run))


def _let_go(remove, project: str, number, copy, feed, sleep) -> int:
    """Remove what the floor keeps of a repository, by its number, once no record serves it. `copy`, `feed`: (the table as it
    was given, its store), or None where none was given. Each by itself: what is wrong with one leaves the other to go. `remove`:
    copied.remove. -> how the command ends: 0 only when every table given holds nothing of it any more."""
    lines = {"stored copy": ("--copy or FACTORY_COPY", copy), "record of GitHub's deliveries": ("--feed or FACTORY_GITHUB_FEED", feed)}
    known, again = _number(number), f"`remove {project} --number {number if _number(number) else 'NUMBER'}`"
    how = "" if known else " `gh api repos/OWNER/REPO --jq .id` says the number."
    kept = "(titles, labels, usernames) is still kept, shown to nobody, for up to 14 days, or twelve months where its account is on the feed's list"
    for what, (setting, given) in lines.items():
        if given is None:
            print(f"No table was given for its {what} ({setting}), so none was looked in. If this floor has one, what GitHub said of the project {kept}: run {again} with that table.{how}", file=sys.stderr)
    given = {what: one for what, (_, one) in lines.items() if one is not None}
    if not given:
        return 0                                         # (a floor may keep neither: then nothing is left)
    if not known:
        for what, (where, _) in given.items():
            print(f"ITS {what.upper()} WAS NOT REMOVED from {where}: it is kept under GitHub's number for the repository, and no record here says it. If there is one, "
                  f"what GitHub said of the project {kept}: run {again}.{how}", file=sys.stderr)
        return 1
    from . import store as stores                        # noqa: PLC0415  (above)
    sleep(CACHE_SECONDS + 1)                             # a reading under way on the floor may still write the copy, until every copy of the floor has seen the record gone
    left = 0
    for what, (where, store) in given.items():
        try:
            remove(*((store, number) if given[what] is copy else (None, number, store)))
        except stores.StoreError as e:
            left = 1
            print(f"The store: {e} The project is no longer served, BUT ITS {what.upper()} MAY STILL BE IN {where}: run {again} again.", file=sys.stderr)
        else:
            print(f"Removed its {what} from {where}.")
    return left


def main(argv: list[str] | None = None, environ=None, make=None, clock=time.time, run=None, sleep=time.sleep) -> int:
    """`make(where, environ, space)`: the store (store.named with `command_access`, unless the tests give another).
    `run`: how the `aws` command is run (subprocess.run, unless the tests give another). Ends with 0 when it did
    what was asked (for `show`: a record that is used was shown), 1 when its AWS access could not be had, or the
    store could not be asked or refused, 2 when what it was given cannot be used, and 3 when `show` finds no record
    that is used for the project (none, lapsed, or one that cannot be used)."""
    from . import store as stores                        # noqa: PLC0415  (above)
    environ = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(prog="python3 -m factory.served",
                                     description="Keep the record of one project a hosted floor serves, in the floor's store. A floor started with FACTORY_PROJECTS=store reads it.")
    parser.add_argument("--store", metavar="WHERE", default=environ.get("FACTORY_STORE", ""), help="the floor's store: dynamodb://TABLE (default: FACTORY_STORE)")
    parser.add_argument("--hosted", metavar="ADDRESS", default=environ.get("FACTORY_HOSTED", ""), help="the floor's address, https://NAME, under which its "
                        "records are kept (default: FACTORY_HOSTED)")
    parser.add_argument("--copy", metavar="WHERE", default=environ.get("FACTORY_COPY", ""), help="with remove and put: dynamodb://TABLE, the table of stored copies, so that the project's goes too "
                        "(default: FACTORY_COPY). Without it the copy can no longer be reached, but is kept until 14 days after somebody last looked, or twelve months where the project's account is on the feed's list")
    parser.add_argument("--feed", metavar="WHERE", default=environ.get("FACTORY_GITHUB_FEED", ""), help="with remove and put: dynamodb://TABLE, the table of what GitHub's deliveries said, so that "
                        "the project's goes too (default: FACTORY_GITHUB_FEED)")
    steps = parser.add_subparsers(dest="step", required=True)
    put = steps.add_parser("put", help="serve a project: write its record, in place of any there")
    put.add_argument("project", metavar="OWNER/REPO")
    put.add_argument("--repo", type=_repo, required=True, metavar="NUMBER", help="GitHub's number for the repository (its `id`)")
    put.add_argument("--show", choices=SHOW, required=True, help="always: whatever its visibility; public: only while it is public")
    put.add_argument("--decide", action=argparse.BooleanOptionalAction, default=False, help="no longer needed, and changes nothing: each person may do what GitHub lets them do on the project")
    lease = put.add_mutually_exclusive_group()
    lease.add_argument("--days", type=int, metavar="N", help="lapse N days from now unless put again (default: no lapse)")
    lease.add_argument("--until", metavar="DATE", help="lapse at this date (UTC) or time (with its offset)")
    take = steps.add_parser("remove", help="stop serving a project: remove its record, its stored copy and what GitHub's deliveries said of it")
    take.add_argument("project", metavar="OWNER/REPO")
    take.add_argument("--number", type=_repo, metavar="NUMBER", help="GitHub's number for the repository, where its record no longer says it")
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
    access = None if make is not None else command_access(environ, run)
    try:
        def named(where):
            return make(where, environ, space=site.host) if make is not None else stores.named(where, environ, space=site.host, access=access)
        table, copy, feed = named(args.store), *((where, named(where)) if where and args.step != "show" else None for where in (args.copy, args.feed))
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    remove = None
    if copy is not None or feed is not None:
        from . import copied                             # noqa: PLC0415  (as the store above)
        remove = copied.remove
    name = key(args.project)
    if args.step == "put":
        try:
            until = _until(args, clock())
            value = record(args.project, args.repo, args.show, args.decide, until)
        except ValueError as e:
            print(str(e), file=sys.stderr)
            return 2
    if access is not None:
        from . import keep                               # noqa: PLC0415  (above)
        try:
            access()                                     # asked once, here, and held (keep.Access): the store's requests use what is held
        except keep.KeepError as e:
            print(f"{e} Nothing was asked of the store, and nothing was changed.", file=sys.stderr)
            return 1
    try:
        if args.step == "put":
            old = None
            try:
                old = table.get(name)
            except stores.Unreachable as e:
                if not e.unusable:
                    raise
            table.put(name, value, until=until)
            print(f"Put. {said(Entry(args.project, args.repo, args.show, args.decide, until))} A floor started with FACTORY_PROJECTS=store reads it: docs/SERVERLESS.md says how soon each copy does.")
            was = old.value.get("repo") if old is not None and isinstance(old.value, dict) else None
            if _number(was) and was != args.repo:        # another repository at the same name: the one before is taken off the floor by this
                print(f"The record was for another repository before (GitHub's number {was}).")
                return _let_go(remove, args.project, was, copy, feed, sleep)
            return 0
        if args.step == "remove":
            item = None
            try:
                item = table.get(name)
                there = item is not None
            except stores.Unreachable as e:
                if not e.unusable:
                    raise
                there = True                             # something is there that is not a record: removed all the same
            table.delete(name)                           # first: from here on nobody is shown the project, or its copy
            print(f"Removed the record for {args.project}." if there else f"There was no record for {args.project}: nothing to remove.")
            number = args.number or (item.value.get("repo") if item is not None and isinstance(item.value, dict) else None)
            return _let_go(remove, args.project, number, copy, feed, sleep)
        try:
            item = table.get(name)
            found, why = entry(args.project, item)
        except stores.Unreachable as e:
            if not e.unusable:
                raise
            item, found, why = True, None, "what the store holds under its name is not a record this version can read (`remove` takes it away)"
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
