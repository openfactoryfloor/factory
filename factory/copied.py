"""The stored copy: what GitHub last said of a project, cut to the few fields the floor's page is drawn from, kept for
every copy of a hosted server in a table of its own (`--copy`, with `--projects store`; docs/SERVERLESS.md).

WHAT IT IS FOR. A reading of a busy project asks GitHub well over a hundred questions. With the copy a reading asks
GitHub's own lists, sees from them which changes, requests and runs have moved, and asks again about those; for the
rest it is handed what GitHub said of them last time. A server that has just started has it at once.

GITHUB IS THE TRUTH. Nothing decides from the copy: every deciding press reads GitHub at that moment, through a hub the
copy is never put in (`Projects.hubs`). Nothing leaves the page on its word either: the connector, the status report and
the event sinks read GitHub. It can be thrown away at any time, and the next reading makes it again.

WHAT IS KEPT is one item for each project, `copy/NUMBER`, under GitHub's number for the repository:

    format    1
    of        [the project's name in small letters, whether it is public], as the door last answered for it
    at        when the reading that made it began
    whole     when every question was last asked of GitHub: a WHOLE reading, once WHOLE_SECONDS have gone by (`due`)
    answers   {question: [GitHub's tag for the answer, the answer cut to its fields]}, compressed

THE FIELDS are those named below under FIELDS and nothing else, and tests/test_copied.py holds the list to the letter:

    of the work       numbers, titles, labels, times, states, commit ids, branch and repository names, links to GitHub; the
                      names of jobs, checks and statuses; what started each run, and its workflow file's path; the words of
                      the factory's own statuses and notices
    of people         login, account number, and kind of account (a person or a bot); and, where what somebody wrote counts
                      only if they may write to the repository, the access GitHub says they have

NEVER a description or a comment: of a body only the factory's own marks, the numbers of the requests a change closes, the
change it reverts, and a review record's "In short" lines (the `_bones` below). No code, diff or e-mail address; of a commit's
message, only the number of the change it merged; no file's name but the workflow files' and, as part of the question
asked about it, the lessons file's. What the factory file and the lessons file say is never kept. An answer this module
has no fields for is not kept at all, and is asked of GitHub every time.

WHO IS SHOWN IT. `Copies.read` is the one way to read it, and it asks the door first: it is handed the person's own
floor (shared.Projects), which asks whether GitHub still lets them in, and takes the repository's number from GitHub's
answer to them, never from the copy. Only the readings of people who may write use it, as only theirs are everybody's.
A copy made while the repository had another name, or could be seen by other people, is not used (`of`).

EACH PERSON'S OWN REQUESTS (0.160.42) are beside it, `copy/asks/NUMBER`: the list their Requests page last had from GitHub, cut to
OF_AN_ASK, by their account's number, for ASKS (three days). It is shown to that person alone, through the same door, while GitHub is
read again; it says when it is from, offers nothing to press, and nothing is decided from it. It is removed with the rest.

HOW LONG. While the project is on the floor: whoever takes it off removes this with it (`remove`). And never longer than
ALONE (fourteen days) after it was last written, which only a reading by somebody GitHub lets in does; for a project
whose account is on the feed's list, on a floor that takes the feed, DAYS (twelve months). The end is written with the copy, so
a change of the list, or of the feed, changes a copy's when it is next written. One that has lapsed is not there (store.py). It is one item, so it is written whole or not at all, and removed whole.

WHAT GITHUB'S DELIVERIES SAY is held against it, on a floor that takes the feed (feed.py, `Copies.fed`, `Copies.against`):
only compared and counted, and never shown.

WHAT IS ASKED AGAIN (`Touched`) is worked out in one place, `Reading.look`: from GitHub's own lists, and, for what no list
shows (statuses, checks, whether a change clashes), from the numbers GitHub's deliveries were about (news.py) when those
are known since the copy was made. When they are not, all of that is asked about every open change.
"""
from __future__ import annotations

import base64
import collections
import concurrent.futures
import datetime
import json
import re
import time
import urllib.error
import zlib

from . import kept
from . import store as stores
from .fields import (ALONE, CHANGE, DAYS, FIELDS, FINAL, KIND, NOTICES, OURS, REQUEST, SHA, STEPS, USER, change_bones, comment_bones, commit_status, fields_of, labels, merges, notes,  # noqa: F401
                     pick, record_lines, request_bones, run)

FORMAT = 1
WHOLE_SECONDS = 300              # a reading made this long after the last whole one is whole: what the lists do not show is mended by then
LATE = 10                        # seconds before the copy was begun that a delivery still counts as since: GitHub's answers can run behind it, and clocks differ
AWAY = 1000                      # seconds with no reading at all after which nobody was looking: past the longest a reading is kept (app.kept_for)
SETTLING = 60                    # seconds: what moved this lately is asked about again, as GitHub's answers can run a little behind its lists
AT_ONCE = 8                      # questions asked side by side
UNPACKED = 12_000_000            # bytes of a copy unpacked, at most
PACKED = stores.LARGEST - 2_000  # characters of one packed: what does not fit is left out, the largest answers first
JSON = "application/vnd.github+json"
JOBS = re.compile(r"actions/runs/(\d+)/jobs\?.*")
BY_IDS = re.compile(rf"compare/{SHA}\.\.\.{SHA}|contents/[^?]+\?ref={SHA}")      # what two commits, or a file at one, are: named by whole ids, it cannot change


def _runs(lists) -> dict:
    """{a run's number: {(its status, its attempt)}} as these lists of runs have it."""
    found = {}
    for one in [one for said in lists for one in json.loads(said).get("workflow_runs") or []]:
        found.setdefault(one.get("id"), set()).add((one.get("status"), one.get("run_attempt")))
    return found


def due(now: float, whole: float, at: float, told: bool = False) -> tuple[bool, bool]:
    """(whether a reading may ask only what moved, whether it is one that puts the whole one off). A whole one is due
    WHOLE_SECONDS after the last. But the first after a while waits for the lists alone, as somebody is waiting for
    it, and the next is whole: never two put off in a row while the page is being read. `told`: a delivery has come since
    the copy was made. What it was about is then read first, not kept waiting for all the rest, until the last whole one
    is twice as old as that."""
    if not 0 <= now - whole:
        return False, False
    if told and at > 0 and now - whole < 2 * WHOLE_SECONDS:
        return True, False
    late = now - whole >= WHOLE_SECONDS
    return not late or at <= whole or now - at >= AWAY, late


# ── what is asked again ───────────────────────────────────────────────────────────────────────────────────────────
class Touched(collections.namedtuple("Touched", "numbers commits runs told still", defaults=(False, frozenset()))):
    """What may have moved since the copy was made: the numbers of the changes and requests, the commits, the runs (sets).
    `told`: GitHub's deliveries said so, and what they did not name has not moved. `still`: the questions they show to have
    the answer they had. THE ONE RULE for what is asked of GitHub again, whatever said what moved."""

    def asks(self, path: str) -> bool:
        part = path.split("?", 1)[0].split("/")
        if path in self.still:
            return False
        if path.startswith(("pulls?", "issues?", "commits?", "branches/")) or part[-1] == "runs":
            return True                                  # a list, or a branch's tip
        if part[0] == "pulls" and len(part) == 2:
            return not self.told or int(part[1]) in self.numbers      # whether a passed change clashes: any merge can alter it
        if part[0] in ("pulls", "issues") and part[1].isdigit():
            return int(part[1]) in self.numbers
        if part[0] == "issues":
            return not self.told or bool(self.numbers)   # one record, by a number of its own: whose is not known (`still` has those of which it is)
        if part[0] == "commits":
            return part[1] in self.commits
        if part[:2] == ["actions", "runs"]:
            return int(part[2]) in self.runs
        return False                                     # a finished job's notes, who may write: until the next whole reading


def runs_pages(held: dict, ran: frozenset) -> frozenset:
    """The pages of all the project's runs that have not moved when the runs that ended are `ran`. The floor counts only
    ended ones from them, and is told of every one that ends. One begun today may be on no page yet; one of the days
    before is on the page it was on."""
    def moved(path):
        return ran and (".." not in path or any(r.get("id") in ran for r in json.loads(held[path][1]).get("workflow_runs") or []))
    return frozenset(path for path in held if path.startswith("actions/runs?") and not moved(path))


def records_of_others(held: dict, numbers: frozenset) -> frozenset:
    """The questions about one review record each whose change is known, and is none of `numbers`."""
    found = ((re.match(r"issues/(\d+)/comments\?", path), said) for path, said in held.items())
    return frozenset(f"issues/comments/{c['id']}" for of, said in found if of and int(of.group(1)) not in numbers for c in json.loads(said[1]) if "id" in c)


def by_lists(reading, held: dict, now: float, pool, still: frozenset = frozenset()) -> Touched:
    """What GitHub's own lists show to have moved: every row that is not as it was when the copy was made, or that moved
    within SETTLING of now. The lists are asked first, and are then answers this reading has. The commits: the present
    version of every open change, since no list says when a status or a check was set. `still`: lists not asked."""
    lists = [path for path in held if path not in still and (path.startswith(("pulls?", "issues?")) or path.split("?", 1)[0].endswith("/runs"))]
    late = datetime.datetime.fromtimestamp(now - SETTLING, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    found, heads = {True: set(), False: set()}, set()    # runs, and changes or requests

    def rows(said):
        said = said.get("workflow_runs") if isinstance(said, dict) else said
        return [r for r in said if isinstance(r, dict)] if isinstance(said, list) else []

    def look(path):
        ran = "runs" in path.split("?", 1)[0]
        named = "id" if ran else "number"
        before = {r.get(named): r for r in rows(json.loads(held[path][1]))}
        try:
            after = {r.get(named): r for r in rows(reading.get(path))}
        except urllib.error.HTTPError as e:
            if e.code != 404 or not ran:             # (a workflow taken away; anything else GitHub will not show is not shown)
                raise
            after = {}
        heads.update((r.get("head") or {}).get("sha") for r in after.values() if not ran and r.get("state") == "open")
        return ran, {n for n, r in after.items() if before.get(n) != r or str(r.get("updated_at") or "") >= late} | (before.keys() - after.keys())
    for ran, moved in pool.map(look, lists):
        found[ran] |= moved
    return Touched(frozenset(found[False]), frozenset(heads), frozenset(found[True]))


class Reading(kept.Reading):
    """One reading of a project through the copy (kept.Reading says what a reading is). Every answer there are fields
    for is handed on cut to them, whether GitHub gave it just now or before, so that a page is the same either way.
    `held`: the copy's answers. `touched`: what is asked again; None while everything is, as in a whole reading."""

    OWN = (*kept.Reading.OWN, "held", "touched", "got", "used", "listed", "ended_then")

    def __init__(self, hub, held: dict):
        super().__init__(hub)
        self.held, self.touched, self.got, self.used, self.listed, self.ended_then = held, None, {}, set(), ((), {}), None

    def ask_again(self, pool) -> None:
        """Ask what was held and is to be asked again, side by side, so that the reading finds it answered."""
        def ask(path):
            try:
                self.get(path)
            except Exception:  # noqa: BLE001              (if the reading does want it, it asks again, and what is wrong is said there)
                pass
        list(pool.map(ask, [path for path in self.held if fields_of(path) is not None and (self.touched.asks(path) if self.touched is not None
                                                                                           else not path.startswith(("actions/runs/", "check-runs/")))]))      # (those are asked by `final`)
        self.used.clear()                                # what the reading does not want again (yesterday's list) is not kept for having been asked

    def look_whole(self) -> None:
        with concurrent.futures.ThreadPoolExecutor(max_workers=AT_ONCE) as pool:
            self.ask_again(pool)

    def look(self, now: float, told: dict | None = None, lately: dict | None = None, only: bool = False) -> None:
        """Ask the lists, and from here on only what they show to have moved. `told`: the numbers GitHub's deliveries were about since the copy was
        made (News.numbers_since), None when that is not known. `lately`: the same since SETTLING before it, as GitHub's lists can run behind.
        `only`: a list is asked only when what they were about could be on it (feed.py, `on`)."""
        with concurrent.futures.ThreadPoolExecutor(max_workers=AT_ONCE) as pool:
            still = runs_pages(self.held, lately["runs"]) if told is not None and lately is not None else frozenset()
            if only and told is not None and lately is not None:
                still |= frozenset(path for path in self.held if (path.startswith("actions/workflows/") and not lately["runs"] | told["runs"]) or (path.startswith(("pulls?", "issues?")) and not lately["changes"] | told["changes"]))
            touched = by_lists(self, self.held, now, pool, still)
            if told is not None:
                numbers = touched.numbers | told["changes"] | self.unsettled()
                touched = Touched(numbers, told["commits"], touched.runs | told["runs"], True, still | records_of_others(self.held, numbers))
            self.touched = touched
            self.ask_again(pool)

    def unsettled(self) -> frozenset:
        """The changes GitHub had not yet worked out whether they clash: it says nothing when it has."""
        held = (json.loads(said[1]) for path, said in self.held.items() if re.fullmatch(r"pulls/\d+", path))
        return frozenset(pr.get("number") for pr in held if pr.get("state") == "open" and pr.get("mergeable") is None)

    def next_copy(self) -> dict:
        """The next copy: the answers a whole reading used; after any other, what was held with what it asked again."""
        return {**(self.held if self.touched is not None else {}), **{name: self.got[name] for name in sorted(self.used) if name in self.got}}

    def _note(self, key, changed: bool) -> None:
        self.used.add(key[1])
        super()._note(key, changed)

    def _asked(self, name: str, path: str, fields, ask: bool) -> tuple:
        have = self.held.get(name)
        if have is not None and not ask:
            self.got[name] = have
            return have[1].encode(), False, have[0]
        key = JSON + " " + path
        if have is not None:
            self.hub.store.put(key, have[0], have[1])    # so that GitHub is asked only whether it is still that
        raw, new, tag = self.hub.conditional(path, JSON)
        text = json.dumps(pick(json.loads(raw), fields), separators=(",", ":"))
        if tag:
            self.got[name] = [tag, text]
        return text.encode(), new, tag

    def graphql(self, query: str, variables: dict) -> dict:
        """As the hub's. What it said is remembered in this server's memory, for `Drawn` alone."""
        said = self.hub.graphql(query, variables)
        self.hub.store.put(_graphql(query, variables), "", json.dumps(said))
        return said

    def put(self, answers: dict) -> None:
        """From here on this reading is given these in place of what GitHub said: what deliveries later than its answers say
        (feed.shown), as GitHub may say "not modified", from before it, a moment after a delivery. The next copy keeps GitHub's own."""
        with self.lock:
            for path, (_, text) in answers.items():
                self.answers[(JSON, path)] = (text.encode(), True, None)

    def _request(self, method: str, path: str, body: dict | None = None, accept: str = JSON) -> bytes:
        fields = fields_of(path) if method == "GET" and accept == JSON else None
        if fields is None:
            if method == "GET" and BY_IDS.fullmatch(path):      # (never in the copy, which has no fields for it: what this hub itself was told, in this server's memory)
                have = self.hub.store.get(accept + " " + path)
                if have is not None:
                    return self._once((accept, path), lambda: (have[1].encode(), False, have[0]))
            return super()._request(method, path, body, accept)
        return self._once((accept, path), lambda: self._asked(path, path, fields, (self.touched is None or self.touched.asks(path)) and not self.ended(path)))

    def ended(self, path: str) -> bool:
        """Are these the jobs held of a run that has ended, in the attempt GitHub's own list says, in THIS reading, that it is
        in, and that the last reading had it in too (`had_ended`)? An attempt that has ended never changes (events.run_jobs). A line's last release is looked for in the jobs of
        up to a hundred such runs (release.last_release_and_since), and a whole reading asked for each one again."""
        named = JOBS.fullmatch(path)
        if named is None or path not in self.held or not self.had_ended(path):
            return False
        lists = tuple(name for name, said in list(self.got.items()) if name.partition("?")[0].endswith("/runs") and said is not self.held.get(name))      # (GitHub's answers of now, new or "not modified")
        if self.listed[0] != lists:
            self.listed = (lists, _runs(self.got[name][1] for name in lists))
        said, jobs = self.listed[1].get(int(named.group(1)), ()), json.loads(self.held[path][1]).get("jobs")
        return isinstance(jobs, list) and bool(jobs) and all(job.get("status") == "completed" for job in jobs) and said == {("completed", max(job.get("run_attempt") or 0 for job in jobs))}

    def had_ended(self, path: str) -> bool:
        """Did GitHub's lists, as the last reading left them, already have the run of these jobs ended in the attempt held? If not,
        what is held may be from while it was going, when one job had ended and the next was not there yet: it is asked once more."""
        if self.ended_then is None:
            self.ended_then = _runs(said[1] for name, said in list(self.held.items()) if name.partition("?")[0].endswith("/runs"))
        jobs = json.loads(self.held[path][1]).get("jobs") or []
        return self.ended_then.get(int(JOBS.fullmatch(path).group(1)), ()) == {("completed", max((job.get("run_attempt") or 0 for job in jobs), default=0))}

    def final(self, path: str, still=None):
        """As kept.Reading.final: what cannot change is not asked again once it is held, in a whole reading either."""
        fields, name = fields_of(path, FINAL), "final " + path
        if fields is not None:
            return json.loads(self._once((JSON, name), lambda: self._asked(name, path, fields, False)))
        have = self.held.get(path)
        found = json.loads(have[1]) if have is not None else None
        if found is not None and (still is None or still(found)) and (JOBS.fullmatch(path) is None or self.had_ended(path)):
            return json.loads(self._once((JSON, path), lambda: self._asked(path, path, None, False)))
        return self.get(path)


# ── the page before GitHub is asked ───────────────────────────────────────────────────────────────────────────────
def _graphql(query: str, variables: dict) -> str:
    return "graphql " + json.dumps([query, variables], sort_keys=True)


class NotHeld(Exception):
    """Something the page needs is not held: it cannot be drawn without asking."""


class Drawn(Reading):
    """A reading that asks nobody. What has no fields, and so is never in the copy (the factory file at a commit, what two
    commits differ in, the lessons file, GraphQL's word), is as this server was last told it, or is not held."""

    OWN = (*Reading.OWN, "lacks")

    def __init__(self, hub, held: dict):
        super().__init__(hub, held)
        self.lacks = set()

    def _lacking(self, path: str):
        self.lacks.add(path)
        raise NotHeld(path.partition("/")[0])

    def graphql(self, query: str, variables: dict) -> dict:
        have = self.hub.store.get(_graphql(query, variables))
        return json.loads(have[1]) if have is not None else self._lacking("graphql")

    def _asked(self, name: str, path: str, fields, ask: bool) -> tuple:
        have = self.held.get(name)
        return (have[1].encode(), False, have[0] or None) if have is not None else self._lacking(path)

    def _request(self, method: str, path: str, body: dict | None = None, accept: str = JSON) -> bytes:
        if method != "GET":
            return self._lacking(path)
        fields = fields_of(path) if accept == JSON else None
        if fields is not None:
            return self._once((accept, path), lambda: self._asked(path, path, fields, False))
        have = self.hub.store.get(accept + " " + path)
        return have[1].encode() if have is not None else self._lacking(path)


def draw(hub, held: dict, shown: dict, gather, before: dict | None):
    """gather(reading), from the copy's answers with `shown` (feed.shown) in their place, and GitHub not asked. None when that
    changes nothing, or it cannot be done. `before`: the page as it is, from which come the batches of the release lines when
    what one is worked out from (what two commits differ in) has not been asked yet."""
    if not shown:
        return None
    reading = Drawn(hub, {**held, **shown})
    try:
        report = gather(reading)
    except NotHeld:
        return None
    if reading.lacks:
        was = {line.get("line"): line for line in (before or {}).get("lines") or []}
        if not all(BY_IDS.fullmatch(path) for path in reading.lacks) or not all(line["line"] in was for line in report.get("lines") or []):
            return None
        report["lines"] = [{**line, "batch": was[line["line"]]["batch"]} if "batch" in was[line["line"]] else line for line in report["lines"]]
    return report


# ── where it is kept ──────────────────────────────────────────────────────────────────────────────────────────────
def pack(answers: dict) -> str:
    return fitted(answers)[0]


def fitted(answers: dict) -> tuple[str, int]:
    """(the answers as text the store takes, how many were left out). The largest are left out until it fits, and are then asked every
    time: the lists of changes and requests last of all, as every reading needs them and waits for them."""
    left = dict(answers)
    while True:
        text = _packed(left)
        if len(text) <= PACKED or not left:
            return text, len(answers) - len(left)
        for name in sorted(left, key=lambda n: (not n.startswith(("pulls?", "issues?")), len(left[n][1])), reverse=True)[:max(1, len(left) // 20)]:
            del left[name]


def _packed(found: dict) -> str:
    return base64.b64encode(zlib.compress(json.dumps(found, separators=(",", ":")).encode(), 6)).decode("ascii")


def _opened(text: str) -> dict:
    try:
        opened = zlib.decompressobj()
        raw = opened.decompress(base64.b64decode(text, validate=True), UNPACKED)
        found = json.loads(raw) if opened.eof else None
    except (zlib.error, TypeError, RecursionError) as e:
        raise ValueError("not a copy") from e
    if not isinstance(found, dict):
        raise ValueError("not a copy")
    return found


def unpack(text: str) -> dict:
    """The answers again. ValueError for anything that is not them."""
    found = _opened(text)
    if not all(isinstance(v, list) and len(v) == 2 and all(isinstance(one, str) for one in v) for v in found.values()):
        raise ValueError("not a copy")
    return found


def key(number: int) -> str:
    return f"copy/{number}"


def readers(number: int) -> list[str]:
    """The names of all the reader keeps of a project (`Readings`): its turn first, so that a reading under way when they are deleted keeps nothing either (`keep`)."""
    return [f"reader/{kind}/{number}" for kind in ("turn", "reading", "copy", "again")]


# ── each person's own requests, as last listed (the Requests page) ────────────────────────────────────────────────
ASKS = 3 * 86_400                # seconds a list is kept after it was last read from GitHub
ASKERS = 50                      # people it is kept for in one project: those who looked last
OF_AN_ASK = ("number", "title", "url", "status", "stage", "why", "pr", "pr_url", "review")      # of each request. Never what was written in it, nor the builder's words


def asks_of(number: int) -> str:
    return f"copy/asks/{number}"


# ── what the reader keeps (reader.py) ─────────────────────────────────────────────────────────────────────────────
# THE PARTS OF A READING THAT ARE KEPT, and of each change in one. docs/READER.md has the same list, with who sees each on GitHub.
PARTS = ("repository", "as_of", "days", "rules", "note", "open", "accepted", "closed", "open_cut_short", "closed_cut_short", "review_station", "unattended", "lines", "hoppers", "lessons",
         "sending", "numbers", "summary")
READINGS = 2                     # the form of the reader's items. (1, of 0.160.20 alone, had `of` the other way about)
OPENED = 2                       # seconds an opened reading is used again in a floor's memory: an open page asks that often
OF_A_CHANGE = ("number", "title", "url", "draft", "labels", "opened", "updated", "head", "author", "events", "review_skipped", "sent_back", "item", "requester", "commit_authors", "builder_pushed",
               "lessons_alone", "switches_on", "tests", "tests_failed", "test_failures", "versions", "last", "stands", "since", "waited", "by", "in_short", "passed_alone", "clashes", "merges_by_itself",
               "ended", "took", "minutes")


def parts_of(report: dict) -> dict:
    """The reading cut to those parts."""
    return {part: [{name: change[name] for name in OF_A_CHANGE if name in change} for change in report[part]] if part in ("open", "accepted", "closed") else report[part]
            for part in PARTS if part in report}


class Readings:
    """What the reader keeps of a project, under GitHub's number for it, in the table of copies: THE ONLY WAY IT WRITES. Four kinds of item, all its own:

        reader/reading/N    the last whole reading, as the page is drawn from        {"format", "of", "at", "report"}
        reader/copy/N       GitHub's answers it was made from, as the floor's copy    {"format", "of", "at", "whole", "answers"}
        reader/turn/N       whose turn it is to read: one at a time for a project
        reader/again/N      somebody asked for a reading while one was going on

    `of`: [the project's name, whether it is public], as the floor's door has it (`Copies._door`) and as GitHub said in the answers themselves."""

    def __init__(self, store, clock=time.time):
        self.store, self.clock = store, clock

    @classmethod
    def at(cls, environ):
        """FACTORY_COPY's table, under the floor's own address (FACTORY_HOSTED), as the floor and what hears from GitHub have it. ValueError without both."""
        host = re.fullmatch(r"https://([a-z0-9.-]{1,253})", environ.get("FACTORY_HOSTED") or "")
        if host is None:
            raise ValueError("FACTORY_HOSTED")
        return cls(stores.named(environ.get("FACTORY_COPY", ""), environ, space=host.group(1)))

    def take_turn(self, number: int, owner: str, seconds: float) -> bool:
        if self.store.lease(f"reader/turn/{number}", owner, seconds):
            return True
        self.store.put(f"reader/again/{number}", {}, until=self.clock() + seconds)
        return False

    def end_turn(self, number: int, owner: str) -> None:
        self.store.release(f"reader/turn/{number}", owner)

    def asked_again(self, number: int) -> bool:
        """Did somebody ask meanwhile? Said once."""
        found = self.store.get(f"reader/again/{number}") is not None
        if found:
            self.store.delete(f"reader/again/{number}")
        return found

    def copy(self, number: int, name: str) -> tuple[dict, list | None, float, float]:
        """(the answers, whose, when last made whole, when last made) of the project while it has that name; ({}, None, 0, 0) for none."""
        said = self._get(f"reader/copy/{number}")
        try:
            if said["of"][0] == name.lower():
                return unpack(said["answers"]), said["of"], float(said["whole"]), float(said["at"])
        except (KeyError, TypeError, ValueError, IndexError):
            pass
        return {}, None, 0.0, 0.0

    def reading(self, number: int, of: list) -> dict | None:
        """The last reading, of the project by that number, that name and that audience; None for any other."""
        return self.last(number, of)[0]

    def last(self, number: int, of: list) -> tuple[dict | None, float]:
        """(that reading, when it was made), or (None, 0)."""
        said = self._get(f"reader/reading/{number}")
        try:
            if said["of"] == of:
                return _opened(said["report"]), float(said["at"])
        except (KeyError, TypeError, ValueError):
            pass
        return None, 0.0

    def _get(self, name: str) -> dict:
        item = self.store.get(name)
        return item.value if item is not None and item.value.get("format") == READINGS else {}

    def keep(self, number: int, of: list, report: dict, answers: dict, whole: float, at: float) -> bool:
        """False, and nothing is kept, when the reading is too large, or the project was forgotten while it was read."""
        text, until, turn = _packed(parts_of(report)), self.clock() + ALONE * 86_400, f"reader/turn/{number}"
        if len(text) > PACKED or not self.store.leased(turn):
            return False
        self.store.put(f"reader/copy/{number}", {"format": READINGS, "of": of, "at": at, "whole": whole, "answers": pack(answers)}, until=until)
        self.store.put(f"reader/reading/{number}", {"format": READINGS, "of": of, "at": at, "report": text}, until=until)
        if self.store.leased(turn):
            return True
        self.forget(number)
        return False

    def forget(self, number: int, floors_too: bool = False) -> None:
        """Delete what the reader kept. `floors_too`: the floor's own copy
        as well, when GitHub has said that the App is gone from the project, by the request that can do no more than that (store.wipe)."""
        for name in readers(number):
            self.store.delete(name)
        if floors_too:
            self.store.wipe([key(number), asks_of(number)])


class Copies:
    """The table of copies. Read and written only through a person's own floor, which the door answers for each time."""

    def __init__(self, store, clock=time.time, feed=None, wake=None):
        self.store, self.clock, self.feed = store, clock, feed      # `feed`: feed.Feed, on a floor that takes it
        self.wake, self.opened = wake, {}                # wake.Wake, on a floor with a reader; and {number: (when, whose, what was opened)}, for OPENED seconds

    @staticmethod
    def _door(floor, project: str) -> tuple | None:
        """(GitHub's number for the repository, what the copy must be `of`), when GitHub lets this person in now and
        they may write; None when they may only read. app.CannotAnswer when they are not let in, or it cannot be known."""
        floor._still_let_in(project)
        if floor.standing not in ("admin", "write") or not floor.repository or type(floor.repository[0]) is not int:
            return None
        return floor.repository[0], [project.lower(), floor.repository[1] is True]

    def read(self, floor, project: str) -> tuple[dict, float, float]:
        """(the copy's answers, when it was last made whole, when it was last made) for the person whose floor this is;
        ({}, 0, 0) for none."""
        door = self._door(floor, project)
        if door is None:
            return {}, 0.0, 0.0
        try:
            item = self.store.get(key(door[0]))
            said = item.value if item is not None else {}
            if said.get("format") == FORMAT and said.get("of") == door[1] and all(type(said.get(when)) in (int, float) for when in ("whole", "at")):
                return unpack(said.get("answers")), float(said["whole"]), float(said["at"])
        except (stores.StoreError, ValueError):          # it cannot be read: as if there were none, and GitHub is asked everything
            pass
        return {}, 0.0, 0.0

    def write(self, floor, project: str, answers: dict, whole: float, at: float) -> tuple[int, int] | None:
        """-> (the project's number, how many answers were left out as there was no room), None when nothing is kept. Kept DAYS only for a project the feed is for, while a look at it stands (`fed`): taking the project away removes that first,
        so a copy written meanwhile is taken back out here. (As feed.leave does with a row.)"""
        door = self._door(floor, project)
        if door is not None:
            long = self.feed is not None and self.feed.keeps(floor.owner) and self.feed.stands(door[0])
            text, out = fitted(answers)
            self.store.put(key(door[0]), {"format": FORMAT, "of": door[1], "at": at, "whole": whole, "answers": text}, until=self.clock() + (DAYS if long else ALONE) * 86_400)
            if long and not self.feed.stands(door[0]):
                self.store.delete(key(door[0]))
            return door[0], out
        return None

    def behind(self, floor, project: str) -> tuple | None:
        """(the last reading the reader kept or None, when it was made, what starts another), for the person whose floor this is. None when
        they may not write, or the reader is not switched on for the project. The number is the one GitHub gave at the door, now."""
        door = self._door(floor, project) if self.wake is not None else None
        if door is None or not self.wake.on(door[0]):
            return None
        (number, of), now = door, self.clock()
        when, whose, found = self.opened.get(number) or (0, None, None)
        if whose != of or not 0 <= now - when < OPENED:
            found = Readings(self.store, self.clock).last(number, of)
            self.opened = {**{n: one for n, one in self.opened.items() if 0 <= now - one[0] < OPENED}, number: (now, of, found)}
        return (*found, lambda: self.wake([number]))

    def last_asked(self, floor, project: str, person: int) -> dict | None:
        """The person's own requests as they were last listed, with `as_of`; None for none. To show while GitHub is read, and for nothing else."""
        door = self._door(floor, project)
        item = self.store.get(asks_of(door[0])) if door is not None else None
        said = item.value if item is not None else {}
        one = (said.get("people") or {}).get(str(person)) if said.get("format") == FORMAT and said.get("of") == door[1] else None
        return one if one and 0 <= self.clock() - one["at"] < ASKS else None

    def keep_asks(self, floor, project: str, person: int, listed: dict) -> None:
        door, now = self._door(floor, project), self.clock()
        if door is None or not listed.get("ready"):
            return
        mine = {"at": now, **{k: listed[k] for k in ("ready", "may", "why", "most") if k in listed},
                "requests": [{k: one[k] for k in OF_AN_ASK if k in one and not (k == "why" and one.get("status") == "stuck")} for one in listed["requests"]]}      # (why one is stuck can name a file)
        for _ in range(3):                               # (two people at the same moment: read again, and written again)
            item = self.store.get(asks_of(door[0]))
            said = item.value if item is not None else {}
            people = {**(said.get("people") or {} if said.get("of") == door[1] else {}), str(person): mine}
            people = dict(sorted(((who, one) for who, one in people.items() if now - one["at"] < ASKS), key=lambda one: -one[1]["at"])[:ASKERS])
            new = (asks_of(door[0]), {"format": FORMAT, "of": door[1], "people": people})
            if self.store.put_new(*new, now + ASKS) if item is None else self.store.put_if(*new, item.version, now + ASKS):
                return

    def fed(self, floor, project: str):
        """What GitHub's deliveries have said of the project (feed.Seen), for somebody who may have its copy, and that they looked;
        None where there is nothing, or no feed. For a project whose account is not on the feed's list there is none, and what is
        there from when it was goes."""
        door = self._door(floor, project) if self.feed is not None else None
        if door is None:
            return None
        if not self.feed.keeps(floor.owner):
            self.feed.clear(door[0])
            return None
        self.feed.look(door[0], floor.owner, project)
        return self.feed.read(*door, (floor.login() or {}).get("login"))

    def against(self, seen, held: dict, at: float, asked: dict, whole: bool) -> str:
        return self.feed.against(seen, held, at, asked, whole)


def wipe(store, numbers: list) -> None:
    """Delete these repositories' copies, and what the reader kept of them, some at a time, by a request that can neither look at one nor be told of it (store.wipe):
    for what may do no more than that. Every one is tried; it raises when any could not be."""
    names = [name for n in numbers for name in (key(n), *readers(n), asks_of(n))]
    parts = [names[i:i + stores.WIPED] for i in range(0, len(names), stores.WIPED)]
    with concurrent.futures.ThreadPoolExecutor(8) as several:
        for one in [several.submit(store.wipe, part) for part in parts]:
            one.result()                                 # (leaving the block waits for the rest)


def remove(store, number: int, feed=None) -> None:
    """Remove everything kept of a repository: its copy, and with `feed` (the feed's table) what is there. Its project has been
    taken off the floor (served.py). `store` may be None: then only the feed's."""
    if store is not None:
        Readings(store).forget(number, floors_too=True)
    if feed is not None:
        from .feed import remove as unfeed               # (loaded only where there is a feed)
        unfeed(feed, number)
