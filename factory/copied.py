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

HOW LONG. DAYS after it was last written, and only a reading by somebody GitHub lets in writes it. One that has lapsed
is not there (store.py). It is one item, so it is written whole or not at all, and removed whole.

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

from . import cost, hoppers, kept, merger, release, review_gate, sinks, status, watch
from . import store as stores

FORMAT = 1
DAYS = 14
WHOLE_SECONDS = 300              # a reading made this long after the last whole one is whole: what the lists do not show is mended by then
LATE = 10                        # seconds before the copy was begun that a delivery still counts as since: GitHub's answers can run behind it, and clocks differ
AWAY = 1000                      # seconds with no reading at all after which nobody was looking: past the longest a reading is kept (app.kept_for)
SETTLING = 60                    # seconds: what moved this lately is asked about again, as GitHub's answers can run a little behind its lists
AT_ONCE = 8                      # questions asked side by side
UNPACKED = 12_000_000            # bytes of a copy unpacked, at most
PACKED = stores.LARGEST - 2_000  # characters of one packed: what does not fit is left out, the largest answers first
JSON = "application/vnd.github+json"
TITLE = 256


# ── the fields ────────────────────────────────────────────────────────────────────────────────────────────────────
KIND = hoppers.KIND_LINE.format(kind="person")
HELD = re.compile(r"<!-- factory-release-hold line=[A-Za-z0-9_-]{1,40} -->")
TIMED = re.compile(r"<!-- factory-timer line=[A-Za-z0-9_-]{1,40} -->")
OTHER = "·"                      # stands where words were, and says none of them
STEPS = (release.NOTHING_STEP, release.WAIT_STEP, release.UNATTENDED_STEP, release.BATCH_STEP)
NOTICES = (watch.NOTICE, watch.UNDOING, sinks.NOTICE)
OURS = (review_gate.CONTEXT, "factory-builder/pushed")      # the statuses whose words are read


def _text(body) -> str:
    return str(body or "").replace("\r\n", "\n")


def change_bones(body):
    """Of a change's description: what it reverts, the requests it closes, and whose request it was built for."""
    if not isinstance(body, str) or not body:
        return "" if body == "" else None                # (what is not text is not kept at all)
    text = _text(body)
    out = [m.group(0) for m in status.REVERTS.finditer(str(body)[:2000])]
    out += [f"closes #{n}" for n in dict.fromkeys(hoppers.CLOSES.findall(str(body)))][:100]
    last = next((line for line in reversed(text.split("\n")) if line.strip()), "")
    return "\n".join([*out, last if hoppers.REQUESTER_SEEN.fullmatch(last) else OTHER])


def request_bones(body):
    """Of a request's or a notice's description: the factory's own marks, each where it counts (the door's in its head
    block, the gate's and the lessons program's on the last line)."""
    if not isinstance(body, str) or not body:
        return "" if body == "" else None
    head = [line for line in hoppers.head_block(body) if hoppers.KEY_SEEN.fullmatch(line) or line == KIND][:20]
    marks = [hoppers.DOOR] if hoppers.DOOR_SEEN.search(body) else []
    builds = [int(n) for n in hoppers.BUILDS_SEEN.findall(body)]
    marks += [hoppers.builds_line(min(builds))] if builds else []
    held = HELD.findall(body)[:5]
    wrong = [m.group(0) for m in release.WRONG.finditer(body)][:50]
    last = body.replace("\r", "").rstrip().split("\n")[-1]
    ends = []
    if release.WRONG.fullmatch(last):
        wrong, ends = wrong[:-1], [last]
    elif HELD.fullmatch(last):
        held, ends = held[:-1], [last]
    else:
        lessons = hoppers.lessons_mark_of(body)
        ends = [lessons["mark"]] if lessons else []
    return "\n".join([*head, OTHER, *(f"{OTHER} {mark}" for mark in marks + held + TIMED.findall(body)[:20] + wrong), *ends])


def comment_bones(comment: dict) -> dict:
    """A comment that is one of the factory's records, by its mark alone; {} for any other."""
    body = _text(comment.get("body"))
    first = body.lstrip().split("\n", 1)[0].strip()
    said = next((m.group(0) for m in (review_gate.MARKER.match(first), merger.MARKED.match(body)) if m), None)
    if said is None and (comment.get("user") or {}).get("login") == merger.ACCOUNT \
            and (hoppers.BUILDER_BINNED in body or body.startswith(hoppers.BINNED_BEFORE)):
        lines = body.split("\n")
        whose = hoppers.requester_in_binning(body) is not None
        said = "\n".join([OTHER, *([hoppers.BUILDER_BINNED, lines[2]] if whose else [OTHER, hoppers.BUILDER_BINNED])])
    return {} if said is None else {**pick(comment, {"id": 1, "html_url": 1, "created_at": 1, "updated_at": 1, "user": USER}), "body": said}


def pick(value, fields):
    """`value` cut to `fields`: {name: 1 (as it is), a dict (the same, inside it), [a dict] (of each in a list), or a
    function of the field}. What is not named is left out; what is not of the kind named is kept only where it is nothing."""
    if callable(fields):
        return fields(value)
    if isinstance(fields, list):
        return [pick(one, fields[0]) for one in value] if isinstance(value, list) else None
    if isinstance(fields, dict):
        return {k: pick(value[k], how) for k, how in fields.items() if k in value} if isinstance(value, dict) else None
    return value if isinstance(value, (str, int, float, bool)) or value is None else None


def title(text):
    return text[:TITLE] if isinstance(text, str) else None


def there(value):                # only whether there is one
    return None if value is None else {}


def link(value):
    return value if isinstance(value, str) and value.startswith("https://github.com/") else None


def labels(value):
    return [{"name": title(lb.get("name"))} for lb in value if isinstance(lb, dict)][:100] if isinstance(value, list) else []


def record_lines(body):
    """Of a review record: its "In short" lines."""
    return "\n".join([status.SHORT_HEADING, *(f"- {line}" for line in status.in_short(body if isinstance(body, str) else None))])


def steps(value):
    """The factory's own steps by name; of the rest, whether any ran."""
    found = [s for s in value if isinstance(s, dict)] if isinstance(value, list) else []
    ran = any(s.get("conclusion") not in (None, "skipped") for s in found if s.get("name") not in STEPS)
    return [{"name": s["name"], "conclusion": s.get("conclusion")} for s in found if s.get("name") in STEPS] + ([{"conclusion": "success"}] if ran else [])


def run(value):
    out = pick(value, {"id": 1, "run_number": 1, "run_attempt": 1, "status": 1, "conclusion": 1, "event": 1, "head_branch": 1, "head_sha": 1, "created_at": 1, "run_started_at": 1,
                       "updated_at": 1, "path": 1, "html_url": link, "triggering_actor": {"login": 1}, "actor": {"login": 1}, "pull_requests": [{"number": 1}],
                       "repository": {"full_name": 1}, "head_repository": {"full_name": 1}})
    said = value.get("display_title") if isinstance(value, dict) else None      # (of a push it is a commit's message)
    if isinstance(said, str) and (value.get("event") in cost.BY_A_COMMENT or cost.BUILD_ITEM.fullmatch(said)):
        out["display_title"] = said[:TITLE]
    return out


def commit_status(value):
    out = pick(value, {"id": 1, "context": 1, "state": 1, "created_at": 1, "updated_at": 1, "target_url": link, "creator": USER})
    if isinstance(value, dict) and value.get("context") in OURS:
        out["description"] = title(value.get("description"))
    return out


def notes(value):
    return [{"title": n["title"], "message": n.get("message")} for n in value if isinstance(n, dict) and n.get("title") in NOTICES][:50] if isinstance(value, list) else []


def merges(value):
    """Of a commit's message: the number of the change it merged, as GitHub writes it."""
    first = str(value or "").split("\n", 1)[0].strip()
    found = re.match(r"Merge pull request #([0-9]{1,9}) |.*\(#([0-9]{1,9})\)\Z", first)
    return f"(#{found.group(1) or found.group(2)})" if found else ""


USER = {"login": 1, "type": 1, "id": 1}
CHANGE = {"number": 1, "state": 1, "title": title, "html_url": 1, "created_at": 1, "updated_at": 1, "merged_at": 1, "closed_at": 1, "draft": 1, "merge_commit_sha": 1, "commits": 1,
          "mergeable": 1, "mergeable_state": 1, "auto_merge": there, "labels": labels, "user": USER, "merged_by": USER, "body": change_bones,
          "head": {"sha": 1, "ref": 1, "repo": {"full_name": 1}}, "base": {"ref": 1}}
REQUEST = {"number": 1, "state": 1, "state_reason": 1, "title": title, "html_url": 1, "created_at": 1, "updated_at": 1, "closed_at": 1, "labels": labels, "user": USER,
           "pull_request": there, "body": request_bones}
DATED = {"commit": {"committer": {"date": 1}}}
MERGED = {"commit": {"message": merges}}
SHA = "[0-9a-f]{40}"
# THE QUESTIONS THAT ARE KEPT, by the shape of each, and the fields of each answer. Anything else is never kept.
FIELDS = [(re.compile(shape), fields) for shape, fields in (
    (r"pulls\?.*", [CHANGE]), (r"pulls/\d+", CHANGE), (r"pulls/\d+/commits\?.*", [{"sha": 1, **DATED, "author": USER}]),
    (r"issues\?.*", [REQUEST]), (r"issues/\d+", REQUEST), (r"issues/\d+/comments\?.*", [comment_bones]),
    (r"issues/\d+/events\?.*", [lambda e: pick(e, {"event": 1, "label": {"name": 1}, "actor": {"login": 1}}) if isinstance(e, dict) and e.get("event") == "labeled" else {}]),
    (r"issues/comments/\d+", {"body": record_lines}),
    (rf"commits/{SHA}/statuses\?.*", [commit_status]),
    (rf"commits/{SHA}/check-runs\?.*", {"check_runs": [{"id": 1, "name": 1, "status": 1, "conclusion": 1, "started_at": 1, "completed_at": 1, "html_url": link, "check_suite": {"id": 1}}]}),
    (r"actions/(workflows/[^/?]+/)?runs\?.*", {"workflow_runs": [run]}),
    (r"actions/runs/\d+/jobs\?.*", {"jobs": [{"id": 1, "name": 1, "status": 1, "conclusion": 1, "run_attempt": 1, "completed_at": 1, "steps": steps}]}),
    (r"check-runs/\d+/annotations\?.*", notes),
    (r"collaborators/[^/]+/permission", {"permission": 1}), (r"branches/[^/]+", {"commit": {"sha": 1}}), (r"commits\?path=.*", [DATED]),
)]
# (What two commits compared, and one commit, are asked for only to name the changes a release carried: `Reading.final`.)
FINAL = [(re.compile(rf"compare/{SHA}\.\.\.{SHA}"), {"commits": [MERGED]}), (re.compile(rf"commits/{SHA}"), MERGED)]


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


def fields_of(path: str, table=None):
    return next((fields for shape, fields in (FIELDS if table is None else table) if shape.fullmatch(path)), None)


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

    OWN = (*kept.Reading.OWN, "held", "touched", "got", "used")

    def __init__(self, hub, held: dict):
        super().__init__(hub)
        self.held, self.touched, self.got, self.used = held, None, {}, set()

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

    def look(self, now: float, told: dict | None = None, lately: dict | None = None) -> None:
        """Ask the lists, and from here on only what they show to have moved. `told`: the numbers GitHub's deliveries were about since the copy was
        made (News.numbers_since), None when that is not known. `lately`: the same since SETTLING before it, as GitHub's lists can run behind."""
        with concurrent.futures.ThreadPoolExecutor(max_workers=AT_ONCE) as pool:
            still = runs_pages(self.held, lately["runs"]) if told is not None and lately is not None else frozenset()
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

    def _request(self, method: str, path: str, body: dict | None = None, accept: str = JSON) -> bytes:
        fields = fields_of(path) if method == "GET" and accept == JSON else None
        if fields is None:
            return super()._request(method, path, body, accept)
        return self._once((accept, path), lambda: self._asked(path, path, fields, self.touched is None or self.touched.asks(path)))

    def final(self, path: str, still=None):
        """As kept.Reading.final: what cannot change is not asked again once it is held, in a whole reading either."""
        fields, name = fields_of(path, FINAL), "final " + path
        if fields is not None:
            return json.loads(self._once((JSON, name), lambda: self._asked(name, path, fields, False)))
        have = self.held.get(path)
        found = json.loads(have[1]) if have is not None else None
        if found is not None and (still is None or still(found)):
            return json.loads(self._once((JSON, path), lambda: self._asked(path, path, None, False)))
        return self.get(path)


# ── where it is kept ──────────────────────────────────────────────────────────────────────────────────────────────
def pack(answers: dict) -> str:
    """The answers as text the store takes; the largest are left out until it fits, and are then asked every time."""
    answers = dict(answers)
    while True:
        text = base64.b64encode(zlib.compress(json.dumps(answers, separators=(",", ":")).encode(), 6)).decode("ascii")
        if len(text) <= PACKED or not answers:
            return text
        for name in sorted(answers, key=lambda n: len(answers[n][1]), reverse=True)[:max(1, len(answers) // 20)]:
            del answers[name]


def unpack(text: str) -> dict:
    """The answers again. ValueError for anything that is not them."""
    try:
        opened = zlib.decompressobj()
        raw = opened.decompress(base64.b64decode(text, validate=True), UNPACKED)
        found = json.loads(raw) if opened.eof else None
    except (zlib.error, TypeError, RecursionError) as e:
        raise ValueError("not a copy") from e
    if not isinstance(found, dict) or not all(isinstance(v, list) and len(v) == 2 and all(isinstance(one, str) for one in v) for v in found.values()):
        raise ValueError("not a copy")
    return found


def key(number: int) -> str:
    return f"copy/{number}"


class Copies:
    """The table of copies. Read and written only through a person's own floor, which the door answers for each time."""

    def __init__(self, store, clock=time.time):
        self.store, self.clock = store, clock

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

    def write(self, floor, project: str, answers: dict, whole: float, at: float) -> None:
        door = self._door(floor, project)
        if door is not None:
            self.store.put(key(door[0]), {"format": FORMAT, "of": door[1], "at": at, "whole": whole, "answers": pack(answers)}, until=self.clock() + DAYS * 86_400)


def remove(store, number: int) -> None:
    """Remove a repository's copy whole: its project has been taken off the floor (served.py)."""
    store.delete(key(number))
