"""Hoppers and the bin: what is waiting to come into the factory, and what has come out of it unsorted.

A HOPPER is an input: a place where requests wait before anybody works on them (feature requests, bugs, support
requests). A BIN is an output: where work lands when the line could not sort it, for a person to decide what
happens next. Nothing goes from the bin back onto the line directly; a person puts it into a hopper, and it comes
in again from there. The pull requests that are open are a hopper too, the line's own front door, and the status
report already lists them.

This module only READS. It says what is in each hopper and in the bin, from what GitHub already holds:

  - an item in a hopper is an open issue carrying that hopper's label (the factory file says which label);
  - the bin holds, without anybody having to put them there:
      a release that went wrong   an open issue carrying one of the factory's went-wrong marks (the watch's, or
                                  a release that did not finish)
      a hold nobody answered      an open "waiting for a person" issue older than `held_after` hours
      a change that is stuck      an open pull request sent back `sent_back` times, or sent back and left without
                                  a new version for `unanswered` hours
    and any open issue a person has given the bin's own label.

Nothing here starts work, moves an item, or writes to GitHub (leftovers.py writes one issue; builder.py is the
part that starts work). docs/HOPPERS.md.

EACH HOPPER'S RULE. A hopper says who may start on what waits in it: `pick_up: person` (the default: nothing starts
until a person says so) or `pick_up: agent` (the builder may start by itself). With unattended mode on
(docs/UNATTENDED.md), a hopper that does not say is read as `agent`; one that says `person` still waits. `may_start`
is the whole rule, and the report and the builder both ask it:

  - an item goes ahead when a person has given it the go-ahead label (`builder.go`), whatever its hopper;
  - or when its hopper says `agent` AND it was written by someone who may write to the repository, or by the
    factory itself. Anybody can open an issue; only the project's own people can have one built unasked.
  - EXCEPT a request that came in through the request door (DOOR, docs/HOPPERS.md): it is read as written by
    someone who may not write, whoever's account opened it, so it waits for a person's go-ahead, whatever its
    hopper says and with unattended mode on. Its words came from another program, not from the project's people.
  - the hopper marked `lessons: true` waits for a person, with ONE exception: the factory's own request for
    lessons (lessons.py) starts by itself. It is known as the factory's own when all of these hold
    (own_lessons_request): GitHub says its author is the workflow's own account, by numeric id and type, not only
    by name; its body carries one lessons mark, at its end, and its title is exactly the program's title for that
    mark (lessons_mark_of: the daily mark naming the day and the send-backs it covers, or the weekly mark of
    0.108.0 to 0.115.0 naming its week); and GitHub says its title and body were never edited (`lastEditedAt`,
    asked through GraphQL, as `unedited`). Anything that cannot be told waits for a person. What it cannot rule out: another
    workflow of the same repository, which writes as the same account, opening an issue that looks exactly like
    it. Workflows are written by people who may write to the repository.

`builder.at_once` is how many items may be in progress at a time. An item is in progress while a pull request
from its branch (`factory/item-<number>`, in this repository) is open.

WHOSE WORDS. A hopper's id and label are the factory file's own. An issue's title is whatever its author typed:
this module hands titles on untouched and the report gives them a line of their own (status.py).
"""
from __future__ import annotations

import datetime
import re
import statistics
import urllib.parse

from . import config, release

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")
LABEL = re.compile(r"[^\x00-\x1f\x7f,]{1,50}")           # a GitHub label's name: no comma, at most 50 characters
HOLD = re.compile(r"<!-- factory-release-hold line=([A-Za-z0-9_-]{1,40}) -->")
# GitHub's own closing words, for a request in the same repository: "Fixes #12", "closes: #12", "Resolved #12".
CLOSES = re.compile(r"(?i)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)(?:\s*:)?\s+#([0-9]{1,9})\b")
MAX_ISSUES = 1000                # open issues and pull requests read; with more, the report says it may be short
MAX_DONE = 100                   # requests closed in the window, read for each hopper
DEFAULTS = {"held_after": 48, "sent_back": 3, "unanswered": 72}
PICK_UP = ("person", "agent")
AT_ONCE = 1                      # items the builder may have in progress, unless the factory file says otherwise
STUCK_MOST_PROJECT = 10          # across the project: no new item for anybody while this many of the builder's items are in the bin
WAITING_MOST = 5                 # the builder starts no new item while more than this many passed changes wait only for a person to merge
STUCK_MOST = 3                   # the builder starts no new item while this many of its items are in the bin (builder.stuck_most)
COMMENTS_READ = 10_000           # comments read for one binned item (as review_gate reads a pull request's)
BUILDER_BINNED = "<!-- factory-builder-binned -->"     # in the builder's own comment on an item it put in the bin (builder.to_the_bin)
BRANCH = re.compile(r"factory/item-([1-9][0-9]{0,8})")     # the branch a built item's pull request comes from


class HopperError(ValueError):
    """The factory file's `hoppers` or `bin` cannot be used."""


FENCE_MOST = 100                 # patterns in `builder.only` or `builder.keep_off`, each
FENCE_PATTERN = re.compile(r"[A-Za-z0-9._*?/-]{1,200}")


def fence_patterns(builder: dict, key: str) -> list[str] | None:
    """`builder.only` or `builder.keep_off` read strictly (docs/BUILDER.md, "Keeping the builder to some paths"): a list
    of path patterns in the factory file's own pattern language (risk.compile_glob, as risk areas use), plain ASCII,
    never absolute, never `..`. None where the key is not given."""
    if key not in builder:
        return None
    found = builder[key]
    if not (isinstance(found, list) and 1 <= len(found) <= FENCE_MOST and all(isinstance(p, str) and FENCE_PATTERN.fullmatch(p) for p in found)
            and not any(p.startswith("/") or "//" in p or ".." in p.rstrip("/").split("/") or "" in p.rstrip("/").split("/") for p in found)):
        raise HopperError(f"`builder.{key}` is a list of 1 to {FENCE_MOST} path patterns, such as src/** or docs/*.md: letters, digits, "
                          "`.`, `_`, `-`, `/`, `*` and `?`, never starting with / and never with an empty or `..` part or a doubled / (a trailing / names a folder)")
    return list(dict.fromkeys(found))


CHECK_KEYS = ("setup", "run", "minutes", "setup_after_change", "attempts")
CHECK_MINUTES = 10               # `builder.check.minutes` unless said: how long `setup`, and then `run`, may each take
CHECK_ATTEMPTS = 2               # `builder.check.attempts` unless said: further builds in the same run after a failed check (0 to 2)


def checked_settings(check) -> dict:
    """`builder.check` read strictly (docs/BUILDER.md, "Its own check, before the pull request"): the commands are
    run, so anything that is not exactly what is described makes the factory file unusable."""
    if not isinstance(check, dict):
        raise HopperError("`builder.check` is a mapping with `run` (and optionally `setup`, `minutes`, `setup_after_change`, `attempts`)")
    unknown = sorted((k for k in check if k not in CHECK_KEYS), key=str)
    if unknown:
        raise HopperError(f"`builder.check` has a key it does not know: {str(unknown[0])[:40]}")
    command = lambda v: isinstance(v, str) and 0 < len(v.strip()) and len(v) <= 2000 and "\0" not in v      # noqa: E731
    if not command(check.get("run")):
        raise HopperError("`builder.check.run` is the command that checks the project, as one line of text of at most 2,000 characters")
    if "setup" in check and not command(check["setup"]):
        raise HopperError("`builder.check.setup` is the command that installs what the check needs, as text of at most 2,000 characters")
    minutes, attempts, after = check.get("minutes", CHECK_MINUTES), check.get("attempts", CHECK_ATTEMPTS), check.get("setup_after_change", False)
    if type(minutes) is not int or not 1 <= minutes <= 30:
        raise HopperError("`builder.check.minutes` must be a whole number from 1 to 30")
    if type(attempts) is not int or not 0 <= attempts <= 2:
        raise HopperError("`builder.check.attempts` must be a whole number from 0 to 2")
    if type(after) is not bool:
        raise HopperError("`builder.check.setup_after_change` is true or false")
    return {"setup": check.get("setup") or "", "run": check["run"], "minutes": minutes, "attempts": attempts, "setup_after_change": after}


SHOW_KEYS = ("setup", "build", "start", "at", "pages", "minutes")
SHOW_PAGES = 6                   # pages pictured at most, each before and after
SHOW_AT = re.compile(r"http://127\.0\.0\.1:[1-9][0-9]{1,4}")
SHOW_PAGE = re.compile(r"/[A-Za-z0-9._~/?=&%+-]{0,200}")


def shown_settings(show) -> dict:
    """`builder.show` read strictly (docs/BUILDER.md, "Pictures of the change"): the commands are run."""
    if not isinstance(show, dict):
        raise HopperError("`builder.show` is a mapping with `start`, `at` and `pages` (and optionally `setup`, `minutes`)")
    unknown = sorted((k for k in show if k not in SHOW_KEYS), key=str)
    if unknown:
        raise HopperError(f"`builder.show` has a key it does not know: {str(unknown[0])[:40]}")
    command = lambda v: isinstance(v, str) and 0 < len(v.strip()) and len(v) <= 2000 and "\0" not in v      # noqa: E731
    if not command(show.get("start")):
        raise HopperError("`builder.show.start` is the command that serves the app, as text of at most 2,000 characters")
    for key in ("setup", "build"):
        if key in show and not command(show[key]):
            raise HopperError(f"`builder.show.{key}` is a command, as text of at most 2,000 characters")
    if not (isinstance(show.get("at"), str) and SHOW_AT.fullmatch(show["at"])):
        raise HopperError("`builder.show.at` is where the app answers in the sandbox: http://127.0.0.1:PORT")
    pages = show.get("pages")
    if not (isinstance(pages, list) and 1 <= len(pages) <= SHOW_PAGES and all(isinstance(p, str) and SHOW_PAGE.fullmatch(p) for p in pages)):
        raise HopperError(f"`builder.show.pages` is a list of 1 to {SHOW_PAGES} paths, each starting with /")
    minutes = show.get("minutes", 3)
    if type(minutes) is not int or not 1 <= minutes <= 10:
        raise HopperError("`builder.show.minutes` must be a whole number from 1 to 10")
    return {"setup": show.get("setup") or "", "build": show.get("build") or "", "start": show["start"], "at": show["at"], "pages": list(dict.fromkeys(pages)), "minutes": minutes}


def settings(cfg: dict) -> dict | None:
    """{"hoppers": [{"id", "label"}], "bin": {...} or None} from the factory file; None when it names neither.
    Raises HopperError for anything it cannot use: a misspelt key read as absent would hide a hopper."""
    raw = cfg.get("raw") or {}
    hoppers, bin_ = raw.get("hoppers"), raw.get("bin")
    if "hoppers" not in raw and "bin" not in raw:
        return None
    if ("hoppers" in raw and hoppers is None) or ("bin" in raw and bin_ is None):
        raise HopperError("`hoppers` or `bin` is there with nothing under it; write `bin: {}` for a bin with the usual settings, or take the key out")
    out, seen_ids, seen_labels = [], set(), set()
    if hoppers is not None and not isinstance(hoppers, list):
        raise HopperError("`hoppers` must be a list, each with an `id` and a `label`")
    for h in hoppers or []:
        if not isinstance(h, dict) or sorted((k for k in h if k not in ("leftovers", "lessons", "pick_up")), key=str) != ["id", "label"]:
            raise HopperError("each hopper has an `id` and a `label`, and may say `leftovers: true` and `pick_up: agent`"
                              + (" (or `lessons: true`)" if isinstance(h, dict) and "lessons" in h else ""))
        if type(h.get("leftovers", False)) is not bool:
            raise HopperError("a hopper's `leftovers` is true or false")
        if "lessons" in h:
            # The hopper the lessons program (lessons.py) puts its one request into, and the only one whose items
            # the builder may let change the lessons file. Its items always wait for a person: `pick_up: agent` is
            # refused, and unattended mode does not make it an agent's.
            if type(h["lessons"]) is not bool:
                raise HopperError("a hopper's `lessons` is true or false")
            if h["lessons"] and h.get("pick_up") == "agent":
                raise HopperError("a hopper marked `lessons: true` waits for a person: take out `pick_up: agent` "
                                  "(a person gives each request the go-ahead)")
            if h["lessons"] and h.get("leftovers") is True:
                raise HopperError("one hopper cannot take both leftovers and lessons")
            if h["lessons"] and not config.lessons_file(cfg):
                raise HopperError("a hopper marked `lessons: true` needs a lessons file named in the factory file (`lessons.file`)")
        if h.get("pick_up", PICK_UP[0]) not in PICK_UP or not isinstance(h.get("pick_up", ""), str):
            raise HopperError("a hopper's `pick_up` is `person` or `agent`")
        ident, label = h["id"], h["label"]
        if not (isinstance(ident, str) and ID.fullmatch(ident)):
            raise HopperError("a hopper's `id` is letters, digits, - and _")
        if not (isinstance(label, str) and LABEL.fullmatch(label) and label.strip() == label):
            raise HopperError(f"hopper {ident}: `label` is the name of a GitHub label, at most 50 characters with no comma")
        if ident in seen_ids or label.lower() in seen_labels:
            raise HopperError(f"two hoppers share the id or the label of {ident}")
        seen_ids.add(ident)
        seen_labels.add(label.lower())
        # Unattended mode (docs/UNATTENDED.md): a hopper that does not say who picks up lets an agent start, as if it
        # said `agent`, and is marked so. One that says `pick_up: person` in so many words still waits for a person.
        alone = "pick_up" not in h and bool(cfg.get("unattended")) and h.get("lessons") is not True
        out.append({"id": ident, "label": label, "leftovers": h.get("leftovers") is True, "pick_up": "agent" if alone else h.get("pick_up", PICK_UP[0]),
                    **({"unattended": True} if alone else {}), **({"lessons": True} if h.get("lessons") is True else {})})
    if sum(1 for h in out if h["leftovers"]) > 1:
        raise HopperError("only one hopper may say `leftovers: true`")
    if sum(1 for h in out if h.get("lessons")) > 1:
        raise HopperError("only one hopper may say `lessons: true`")
    the_bin = None
    if bin_ is not None:
        if not isinstance(bin_, dict):
            raise HopperError("`bin` must be a mapping")
        unknown = sorted((k for k in bin_ if k not in ("label", *DEFAULTS)), key=str)
        if unknown:
            raise HopperError(f"`bin` has a key it does not know: {str(unknown[0])[:40]}")
        label = bin_.get("label")
        if label is not None and not (isinstance(label, str) and LABEL.fullmatch(label) and label.strip() == label and label.lower() not in seen_labels):
            raise HopperError("`bin.label` is the name of a GitHub label of its own, not a hopper's")
        the_bin = {"label": label}
        for key, default in DEFAULTS.items():
            value = bin_.get(key, default)
            low, high = (2, 20) if key == "sent_back" else (1, 8760)
            if type(value) is not int or not low <= value <= high:
                raise HopperError(f"`bin.{key}` must be a whole number from {low} to {high}")
            the_bin[key] = value
    builder = raw.get("builder")
    if "builder" in raw and not isinstance(builder, dict):
        raise HopperError("`builder` must be a mapping; take the key out if there is nothing to say")
    builder = builder or {}
    unknown = sorted((k for k in builder if k not in ("at_once", "go", "stuck_most", "stuck_most_project", "waiting_most", "agent_files", "failed_output", "check", "show", "only", "keep_off")), key=str)
    if unknown:
        raise HopperError(f"`builder` has a key it does not know: {str(unknown[0])[:40]}")
    at_once, go = builder.get("at_once", AT_ONCE), builder.get("go")
    if type(at_once) is not int or not 1 <= at_once <= 10:
        raise HopperError("`builder.at_once` must be a whole number from 1 to 10")
    stuck_most = builder.get("stuck_most", STUCK_MOST)
    if type(stuck_most) is not int or not 1 <= stuck_most <= 10:
        raise HopperError("`builder.stuck_most` must be a whole number from 1 to 10")
    stuck_most_project = builder.get("stuck_most_project", STUCK_MOST_PROJECT)
    if type(stuck_most_project) is not int or not 1 <= stuck_most_project <= 100:
        raise HopperError("`builder.stuck_most_project` must be a whole number from 1 to 100")
    waiting_most = builder.get("waiting_most", WAITING_MOST)
    if type(waiting_most) is not int or not 1 <= waiting_most <= 20:
        raise HopperError("`builder.waiting_most` must be a whole number from 1 to 20")
    agent_files = builder.get("agent_files", [])
    if not (isinstance(agent_files, list) and len(agent_files) <= AGENT_NAMES_MOST
            and all(isinstance(n, str) and AGENT_NAME.fullmatch(n) and n not in (".", "..") for n in agent_files)):
        raise HopperError(f"`builder.agent_files` is a list of at most {AGENT_NAMES_MOST} file or folder names (letters, digits, `.`, `_`, `-`), "
                          "such as .aider.conf.yml: no paths")
    failed_output = builder.get("failed_output", True)
    if type(failed_output) is not bool:
        raise HopperError("`builder.failed_output` is true or false: whether a failed check's own output is shown to the builder's model")
    only = fence_patterns(builder, "only")
    keep_off = fence_patterns(builder, "keep_off")
    check = checked_settings(builder.get("check")) if "check" in builder else None
    show = shown_settings(builder.get("show")) if "show" in builder else None
    if show and not check:
        raise HopperError("`builder.show` needs `builder.check`: the pictures are taken in the check's own job")
    taken_labels = seen_labels | ({the_bin["label"].lower()} if the_bin and the_bin["label"] else set())
    if go is not None and not (isinstance(go, str) and LABEL.fullmatch(go) and go.strip() == go and go.lower() not in taken_labels):
        raise HopperError("`builder.go` is the name of a GitHub label of its own, not a hopper's or the bin's")
    if (go or any(h["pick_up"] == "agent" for h in out)) and not (the_bin and the_bin["label"]):
        raise HopperError("a hopper an agent picks up from needs `bin.label`: the label the builder gives an item it could not build"
                          + (" (with unattended mode on, a hopper with no `pick_up` is one an agent picks up from: give it `pick_up: person` "
                             "to keep it for people)" if any(h.get("unattended") for h in out) else ""))
    return {"hoppers": out, "bin": the_bin, "builder": {"at_once": at_once, "go": go, "stuck_most": stuck_most, "stuck_most_project": stuck_most_project, "waiting_most": waiting_most,
                                                           "agent_files": [n.lower() for n in agent_files], "failed_output": failed_output,
                                                           "check": check, "show": show, "only": only, "keep_off": keep_off}}


def _labels(issue: dict) -> set[str]:
    return {str(lab.get("name") or "").lower() for lab in issue.get("labels") or [] if isinstance(lab, dict)}


def _when(text) -> datetime.datetime | None:
    try:
        return datetime.datetime.strptime(str(text)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def _minutes(start, end) -> int | None:
    a, b = _when(start), _when(end)
    return max(0, round((b - a).total_seconds() / 60)) if a and b else None


def _item(issue: dict, **more) -> dict:
    link = issue.get("html_url") if str(issue.get("html_url") or "").startswith("https://") else None
    return {"number": issue["number"], "title": issue.get("title") or "", "since": issue.get("created_at"), "url": link, **more}


def own(issue: dict) -> bool:
    """Was this issue written by the workflow's own account? Only its issues are the factory's own (release.py)."""
    user = issue.get("user") or {}
    return user.get("login") == release.OWN_ACCOUNT and user.get("type") == "Bot"


def built_for(pr: dict, repo: str) -> int | None:
    """The number of the item this pull request was built for: its branch is `factory/item-<number>` and is in
    this repository (only someone who may write here can push such a branch). None for any other pull request."""
    head = pr.get("head") or {}
    named = BRANCH.fullmatch(str(head.get("ref") or ""))
    return int(named.group(1)) if named and ((head.get("repo") or {}).get("full_name") or "").lower() == repo.lower() else None


def hopper_of(issue: dict, wanted: dict | None) -> dict | None:
    """The hopper an issue waits in: the first in the factory file whose label it carries (as `gather` places it),
    or None."""
    found = _labels(issue)
    return next((h for h in (wanted or {}).get("hoppers") or [] if h["label"].lower() in found), None)


DOOR = "<!-- factory-request-door -->"
DOOR_SEEN = re.compile(r"<!--\s*factory-request-door\b", re.I)
DOOR_CUT = "<!-- factory-request-cut -->"     # the door's hidden line where it had to cut a request (intake.py): the builder never
                                                # builds an item that carries it. A request's own words cannot make it: the door breaks
                                                # every "<!--" in them
# The rows the door wrote where it cut a request before it had that hidden line (up to 0.125): still read as a cut, but
# only as whole lines, in an issue that came through the door.
DOOR_CUT_BEFORE = re.compile(r"^> `\(the rest was (?:cut: a request shows at most [0-9]+ rows|too long to show here)\)`$", re.M)
BUILDS_SEEN = re.compile(r"<!-- factory-request-builds ([0-9]{1,3}) -->")


KIND_LINE = "<!-- factory-request-kind {kind} -->"                 # in the door's head block: which kind of key filed it
MERGES_ITSELF = "<!-- factory-request-merges itself -->"            # the door's own line: the key lets a built change merge by itself
MERGES_PERSON = "<!-- factory-request-merges person -->"            # the door's own line: a person merges a change built from it
MERGES_SEEN = re.compile(r"factory-request-merges", re.I)


# The instructions agents and a developer's own tools obey, as known today: each name is refused as a file or a folder
# anywhere in a path (agent_file). A project names more under `builder.agent_files` in its factory file.
AGENT_FILES = ("agents.md", "agents.override.md", "claude.md", "claude.local.md", "gemini.md", ".cursorrules", ".mcp.json",
               ".windsurfrules", ".clinerules")
AGENT_FOLDERS = (".claude", ".cursor", ".codex", ".gemini", ".windsurf", ".roo", ".continue", ".clinerules")
AGENT_NAME = re.compile(r"[A-Za-z0-9._-]{1,60}")
AGENT_NAMES_MOST = 20


def standard_path(cfg: dict | None) -> str:
    """The review standard's path as the factory file names it (or docs/REVIEW_STANDARD.md), without a leading ./."""
    named = str((((cfg or {}).get("review")) or {}).get("standard") or "docs/REVIEW_STANDARD.md")
    while named.startswith("./"):
        named = named[2:]
    return named


def _standard(cfg: dict | None) -> str:
    return standard_path(cfg).lower()


def agent_file(path: str, cfg: dict | None = None) -> bool:
    """Is `path` one of the instructions agents and a developer's own tools obey, or the review standard? A change
    built from a request door brief may not touch one (builder.staged): it would steer the next build, or the next
    review, as soon as it is there. In any letter case, every part of the path is asked: a name of AGENT_FILES or
    AGENT_FOLDERS, or one the factory file adds (`builder.agent_files`), whether it is the file itself or a folder
    above it; and the review standard (factory.yml's `review.standard`, or docs/REVIEW_STANDARD.md)."""
    lower = path.lower()
    while lower.startswith("./"):
        lower = lower[2:]
    parts = lower.split("/")
    names = set(AGENT_FILES) | set(AGENT_FOLDERS) | set(agent_names_added(cfg))
    return any(part in names for part in parts) or lower == _standard(cfg)


def agent_names_added(cfg: dict | None) -> list[str]:
    """The names a project adds to the agents' instruction files (`builder.agent_files`), lower case; none where the
    factory file says none (or its hoppers cannot be read: the builder does not run then)."""
    try:
        wanted = settings(cfg or {})
    except HopperError:
        return []
    return list(((wanted or {}).get("builder") or {}).get("agent_files") or [])


def read_by_a_person(path: str) -> bool:
    """Is `path` a README or CONTRIBUTING file: any file whose name begins with README or CONTRIBUTING, in any letter
    case, with any ending, in any folder? A change built from a request door brief may change one (a brief may rightly
    say "and document it"), but such a change always waits for a person to merge it (merger.door_holds): these steer
    later builds only once merged, and a person reads every change to them before that."""
    return path.lower().rpartition("/")[2].startswith(("readme", "contributing"))


KEY_LINE = "<!-- factory-request-key {key} -->"   # in the door's head block: which key filed it, as K (intake.requester_key)
KEY_SEEN = re.compile(r"<!-- factory-request-key ([0-9a-f]{16}) -->")
COMMENT_LINE = re.compile(r"<!--[^\n]*-->")
REQUESTER_MARK = "<!-- factory-requester {who} -->"      # in a built pull request's body: whose request it was built for
REQUESTER_SEEN = re.compile(r"<!-- factory-requester ([a-z0-9][a-z0-9_-]{0,38}(?:#(?:[0-9a-f]{16}|door))?) -->")
LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,38}(?:\[bot\])?")      # as status.LOGIN: an underscore for managed users
NOT_KNOWN = "(not known)"


def head_block(body: str) -> list[str]:
    """The door's head block: the leading run of comment lines of a body, before the first other line (the mark,
    the token, the kind, the builds where there are any, who merges, the key)."""
    lines = []
    for line in str(body or "").replace("\r\n", "\n").split("\n"):
        if not COMMENT_LINE.fullmatch(line):
            break
        lines.append(line)
    return lines


def requester(issue: dict | None) -> str:
    """Whose request this is, for the builder's limits and its turns (docs/HOPPERS.md, "Whose request it is"), from
    what nobody can fake: the account that opened the issue, lower case. For an issue that came through the door, also
    the key that filed it: its key line, exactly once in the head block, K sixteen hex characters, as "login#K";
    anything else reads as "login#door", except a request sent from the Request page (its head block says kind
    `person` once, and has no key line), which reads as the opener alone, as their own issues do: the person opened it
    with their own access. (So a renamed person is a new requester, for the page as for their issues.) The server's account opens every key's door issue, so the opener is the same for
    all of them and the key line alone tells keys apart; the opener only separates the door's issues from copies, so
    a typed key line is charged to whoever typed it. An issue that cannot be read: NOT_KNOWN."""
    if not isinstance(issue, dict) or not isinstance(issue.get("body", ""), (str, type(None))):
        return NOT_KNOWN
    login = str(((issue.get("user") or {}).get("login")) or "")
    if not LOGIN.fullmatch(login):
        return NOT_KNOWN
    login = login.lower().removesuffix("[bot]")
    if not came_through_door(issue):
        return login
    block = head_block(issue.get("body") or "")
    keys = [m.group(1) for line in block for m in [KEY_SEEN.fullmatch(line)] if m]
    if not keys and block.count(KIND_LINE.format(kind="person")) == 1:
        return login                 # sent from the Request page by a person, with their own access: the opener is the person
    return f"{login}#{keys[0]}" if len(keys) == 1 else f"{login}#door"


DOOR_RECORD = "<!-- factory-door-request merges={how} -->"     # in a built pull request's body: it was built from a door request, and who merges it
DOOR_RECORD_SEEN = re.compile(r"<!-- factory-door-request merges=(person|itself) -->")


def door_recorded(pr: dict | None) -> str | None:
    """What the builder recorded in a built pull request's body when it opened it (builder.describe): "person" or
    "itself" for a change built from a door request, from its fixed place only: the line just before the requester
    mark at the end, or the last line where there is no requester mark. None otherwise (not a door request, or a
    change built before 0.127.0). The issue's opener cannot edit the pull request, so this holds whatever they edit."""
    lines = [line for line in str((pr or {}).get("body") or "").replace("\r\n", "\n").split("\n") if line.strip()]
    if lines and REQUESTER_SEEN.fullmatch(lines[-1]):
        lines = lines[:-1]
    found = DOOR_RECORD_SEEN.fullmatch(lines[-1]) if lines else None
    return found.group(1) if found else None


def requester_marked(pr: dict | None) -> str | None:
    """The requester the builder's record step wrote into a built pull request's body when it opened it
    (REQUESTER_MARK), read from its fixed place only: the body's last line (builder.describe writes it last, after
    everything quoted from the model), exactly the mark. Anything elsewhere in the body is never read. None otherwise."""
    lines = [line for line in str((pr or {}).get("body") or "").replace("\r\n", "\n").split("\n") if line.strip()]
    found = REQUESTER_SEEN.fullmatch(lines[-1]) if lines else None
    return found.group(1) if found else None


def requester_in_binning(body: str) -> str | None:
    """The requester the builder recorded in its own binning comment (builder.to_the_bin), read from its fixed place
    only: the line directly after its mark line (BUILDER_BINNED), which comes straight after its own first line and
    before anything quoted from the model. None otherwise."""
    lines = str(body or "").replace("\r\n", "\n").split("\n")
    if len(lines) < 3 or lines[1] != BUILDER_BINNED:
        return None
    found = REQUESTER_SEEN.fullmatch(lines[2])
    return found.group(1) if found else None


def requester_words(who: str, example: int | None = None) -> str:
    """A requester in plain words, never a key's label or K."""
    if who == NOT_KNOWN:
        return "changes whose request could not be read"
    login, _, key = who.partition("#")
    if key == "door":
        return "requests filed through the request door before keys were told apart"
    if key:
        return f"requests filed with one door key (the same key as #{example})" if example else "requests filed with one door key"
    return f"requests opened by {login}"


def merges_itself(issue: dict | None) -> bool:
    """May a change built from this issue merge by itself, as far as the request door says? Only an issue that came
    through the door is asked about; for it, yes ONLY where its body carries exactly the door's "merges itself" line,
    and nothing else that names merging (the door's "person" line, a line in other words or case, two lines): anything
    but exactly that one line holds the change for a person. A missing line holds it too: a door issue filed before
    the line, or one whose body was cut, waits. Taking a "person" line out, or typing an "itself" line in, needs
    leave to edit the issue's body: the door's account, or somebody who may write to the repository."""
    if not isinstance(issue, dict) or not came_through_door(issue):
        return True
    body = str(issue.get("body") or "").replace("\r\n", "\n")
    named = [line for line in body.split("\n") if MERGES_SEEN.search(line)]
    return named == [MERGES_ITSELF]


def builds_line(builds: int) -> str:
    """The door's hidden line saying how many builds the key that filed a request allows it (intake.py)."""
    return f"<!-- factory-request-builds {int(builds)} -->"


def builds_allowed(issue: dict | None, most: int) -> int:
    """How many builds this item may use: the project's `most` (bin.sent_back), or fewer where a request that came
    through the door says fewer. Every such line anywhere in its body is read, digits only, and the smallest counts,
    so a line typed or edited in can only stop builds sooner; one asking for more than `most` gives `most`."""
    if not isinstance(issue, dict) or not came_through_door(issue):
        return most
    said = [int(n) for n in BUILDS_SEEN.findall(str(issue.get("body") or ""))]
    return min([most, *said])


def came_through_door(issue: dict) -> bool:
    """Does this issue carry the request door's mark, anywhere in its body? Read broadly on purpose: the mark only
    ever makes an item wait for a person, so a mark anybody types into their own issue does no harm. Taking it
    out needs leave to edit the issue's body: its author (the account the door opened it with) or someone who may
    write to the repository, who could give the go-ahead anyway (docs/HOPPERS.md)."""
    return bool(DOOR_SEEN.search(str(issue.get("body") or "")))


OWN_ACCOUNT_ID = 41898282       # GitHub's numeric id of release.OWN_ACCOUNT (github-actions[bot]) on github.com
LESSONS_TITLE = "Lessons from the changes sent back in week {}"            # the weekly request of 0.108.0 to 0.115.0
LESSONS_MARK = re.compile(r"<!-- factory-lessons period=([0-9]{4}-W[0-9]{2}) -->")
# The daily request (0.116.0): the day it was asked, and the send-backs it covers, each as pull request.comment.
DAILY_TITLE = "Lessons from {} send-backs, up to {}"
DAILY_MARK = re.compile(r"<!-- factory-lessons upto=([0-9]{4}-[0-9]{2}-[0-9]{2}) "
                        r"covered=([1-9][0-9]{0,8}\.[1-9][0-9]{0,14}(?:,[1-9][0-9]{0,8}\.[1-9][0-9]{0,14}){1,29}) -->")
OWN_LESSONS = "the factory's own request for lessons, unedited: it needs no go-ahead"
EDITED = '''query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) { issue(number: $number) { lastEditedAt author { __typename login } } } }'''


def lessons_mark(period: str) -> str:
    return f"<!-- factory-lessons period={period} -->"


def lessons_title(period: str) -> str:
    return LESSONS_TITLE.format(period)


def daily_mark(day: str, covered: list[str]) -> str:
    return f"<!-- factory-lessons upto={day} covered={','.join(covered)} -->"


def daily_title(day: str, covered: list[str]) -> str:
    return DAILY_TITLE.format(len(covered), day)


def lessons_mark_of(body) -> dict | None:
    """The one lessons mark an issue's body carries, as {"mark", "title", "covered" or "week"}; None when it carries
    none, more than one, one that is not exactly the program's, or text after it. `covered` is the set of
    send-backs ("12.345": pull request 12, comment 345) a daily request quoted; `week` the ISO week a weekly one
    (0.108.0 to 0.115.0) was for."""
    body = str(body or "").rstrip("\n")
    if body.count("<!-- factory-lessons") != 1:
        return None
    daily, weekly = DAILY_MARK.search(body), LESSONS_MARK.search(body)
    if daily:
        covered = daily[2].split(",")
        if len(set(covered)) != len(covered) or not body.endswith(daily[0]):
            return None
        try:                             # a day that cannot be (2026-02-31) is no mark of the program's
            datetime.date.fromisoformat(daily[1])
        except ValueError:
            return None
        return {"mark": daily[0], "title": daily_title(daily[1], covered), "covered": set(covered), "day": daily[1]}
    if weekly and body.endswith(weekly[0]):
        try:                             # a week that cannot be (2026-W99) is no mark of the program's
            start = datetime.datetime.strptime(weekly[1] + "-1", "%G-W%V-%u")
        except ValueError:
            return None
        if start.strftime("%G-W%V") != weekly[1]:
            return None
        return {"mark": weekly[0], "title": lessons_title(weekly[1]), "week": weekly[1]}
    return None


def own_lessons_request(issue: dict, unedited) -> bool:
    """Is this the factory's own request for lessons, as the lessons program opened it and unedited since (see the
    module's notes)? `unedited(number)` asks GitHub whether the issue's title and body were ever edited
    by anyone; without it, or when it cannot tell, the answer is no."""
    user = issue.get("user") or {}
    if user.get("login") != release.OWN_ACCOUNT or user.get("type") != "Bot" or user.get("id") != OWN_ACCOUNT_ID:
        return False
    found = lessons_mark_of(issue.get("body"))
    if found is None or issue.get("title") != found["title"] or type(issue.get("number")) is not int:
        return False
    try:
        return unedited is not None and unedited(issue["number"]) is True
    except Exception:                 # noqa: BLE001  whatever went wrong, it was not shown to be unedited
        return False


def unedited_by(gh):
    """`unedited(number)` for own_lessons_request: True only when GitHub's GraphQL API answers that the issue was
    never edited (`lastEditedAt` is null) and that its author is the workflow's own bot. None when this client cannot
    ask GraphQL. Each number is asked once."""
    ask = getattr(gh, "graphql", None)
    owner, _, name = str(getattr(gh, "repo", "")).partition("/")
    if ask is None or not owner or not name:
        return None
    seen: dict = {}

    def unedited(number: int) -> bool:
        if number not in seen:
            found = ask(EDITED, {"owner": owner, "name": name, "number": number})
            issue = (((found or {}).get("data") or {}).get("repository") or {}).get("issue") if isinstance(found, dict) else None
            author = (issue or {}).get("author") or {}
            seen[number] = bool(isinstance(issue, dict) and not (found or {}).get("errors") and "lastEditedAt" in issue
                                and issue["lastEditedAt"] is None and author.get("__typename") == "Bot"
                                and author.get("login") in (release.OWN_ACCOUNT, release.OWN_ACCOUNT.removesuffix("[bot]")))
        return seen[number]
    return unedited


EVENTS_READ = 1000              # an issue's events read at most, to find who last gave it the go-ahead (label_giver)


def label_giver(gh):
    """`gave(number, label)`: the login that last put `label` on issue `number`, from the issue's own events (GitHub's
    record, which nobody can edit), or None when there is none, they cannot be read, or there are EVENTS_READ or more
    (the newest might not be among those read)."""
    def gave(number: int, label: str) -> str | None:
        try:
            events = gh.pages(f"issues/{int(number)}/events", EVENTS_READ)
        except Exception:                                # noqa: BLE001  not known: nobody is taken to have given it
            return None
        if not isinstance(events, list) or len(events) >= EVENTS_READ:
            return None                                  # read to the end of what is read: the newest may be past it, so nobody is taken to have given it
        last = None
        for e in events:
            if isinstance(e, dict) and e.get("event") == "labeled" and str(((e.get("label") or {}).get("name")) or "").lower() == label.lower():
                last = (e.get("actor") or {}).get("login")
        return last if isinstance(last, str) and LOGIN.fullmatch(last) else None
    return gave


def vouched(issue: dict, go: str, writes, gave=None) -> bool:
    """Does somebody who may write stand behind this issue now? Its opener (the factory's own account, or one who may
    still write); or, when it carries the go-ahead label `go`, somebody else who may write, who put that label on
    last (`gave`, asked only in that case). Read from GitHub's own record alone: nothing in the issue's body, which
    its opener can edit, decides it. A person who lost the right to write cannot have their words built, whatever
    they edit; a stranger's issue a person gave the go-ahead stands as it did."""
    opener = (issue.get("user") or {}).get("login")
    if own(issue) or (writes and writes(opener)):
        return True
    if not (go and go.lower() in _labels(issue)) or gave is None or type(issue.get("number")) is not int:
        return False
    giver = gave(issue["number"], go)
    return bool(giver) and giver.lower() != str(opener or "").lower() and bool(writes and writes(giver))


def may_start(issue: dict, hopper: dict, builder: dict, writes, unedited=None, gave=None) -> tuple[bool, str]:
    """May the builder start on this item without anybody handing it over? (yes or no, why). The whole rule is in
    the module's notes. `writes(login)` says whether that account may write to the repository; `unedited(number)`
    whether an issue was never edited (unedited_by), asked only for what looks like the factory's own request for
    lessons; `gave(number, label)` who last put a label on (label_giver), asked only for an issue with the go-ahead
    whose opener may not write."""
    if builder["go"] and builder["go"].lower() in _labels(issue):
        # The go-ahead counts only while somebody who may write stands behind it (vouched): the opener, or whoever
        # else put the label on. Never by anything in the body, which the opener can edit.
        if not vouched(issue, builder["go"], writes, gave):
            return False, "its go-ahead label was put on by whoever opened it, who may not write to this repository, so it waits for a person"
        return True, "a person gave it the go-ahead"
    if came_through_door(issue):
        return False, "it came in through the request door, so it waits for a person's go-ahead"
    if hopper.get("lessons"):
        if own_lessons_request(issue, unedited):
            return True, OWN_LESSONS
        return False, "its hopper waits for a person, except for the factory's own request for lessons, unedited"
    if hopper["pick_up"] != "agent":
        return False, "its hopper waits for a person"
    if own(issue) or writes((issue.get("user") or {}).get("login")):
        return True, "its hopper lets an agent start: unattended mode is on" if hopper.get("unattended") else "its hopper lets an agent start"
    return False, "it was not written by someone who may write to this repository"


def in_the_bin(the_bin: dict, issues: list[dict], open_changes: list[dict], now: datetime.datetime, lines: dict | None = None) -> list[dict]:
    """What is in the bin now, oldest first. Each has `kind` (went_wrong, held, stuck or by_hand) and `why`, the
    module's own words for it.

    WHO WROTE THE MARK. Anyone who can open an issue can type one of the factory's marks into it. The release gate
    holds a line on a went-wrong mark whoever wrote it (that errs on the side of holding), so such an issue is in
    the bin: the line is stopped, and a person has to look. But the report says "a release went wrong" in its own
    voice only when the factory's own account wrote the issue. A mark typed by anybody else counts only when it
    really holds something: it names a line the factory file has (`lines`: {line id: the kinds its gate holds
    for}) and a kind that line's gate holds for. Then the report says so, naming the line by the factory file's
    own id and nothing else from the mark; any other such mark is passed over. A hold mark counts only on the
    factory's own issue: the gate treats no other as its hold."""
    lines = lines or {}
    found, hours = [], lambda since: (_minutes(since, now.strftime("%Y-%m-%dT%H:%M:%SZ")) or 0) / 60      # noqa: E731
    for issue in issues:
        body = issue.get("body") or ""
        wrong = release.WRONG.findall(body)
        holding = [line for line, kind in wrong if kind in lines.get(line, ())]
        if wrong and own(issue):
            line, kind = wrong[0]
            found.append(_item(issue, kind="went_wrong", own=True,
                               why=f"a release on line {line} went wrong ({kind})" if line in lines else "a release went wrong, on a line the factory file does not name"))
        elif holding:
            found.append(_item(issue, kind="went_wrong", own=False,
                               why=f"an issue not written by the factory carries a went-wrong mark, and the gate holds line {holding[0]} for it"))
        elif own(issue) and HOLD.search(body) and hours(issue.get("created_at")) >= the_bin["held_after"]:
            found.append(_item(issue, kind="held", why=f"a release on line {HOLD.search(body).group(1)} has waited for a person, unanswered"))
        elif the_bin["label"] and the_bin["label"].lower() in _labels(issue):
            found.append(_item(issue, kind="by_hand", why="given the bin's label"))
    for change in open_changes:
        if the_bin["label"] and the_bin["label"].lower() in (change.get("labels") or []):
            # A person rejected it outright: given the bin's label, like a request. It is in the bin whatever its standing.
            found.append({"number": change["number"], "title": change.get("title") or "", "since": change.get("since") or change.get("opened"),
                          "url": change.get("url"), "kind": "by_hand", "why": "given the bin's label", "change": True, "rule": "label"})
            continue
        times = change.get("sent_back") or 0
        # Sent back many times and still not through: a change that has since passed review is not stuck.
        why, rule = ((f"sent back {times} times", "sent_back") if times >= the_bin["sent_back"] and change.get("stands") not in ("ready", "person") else
                     (f"its tests failed on its last allowed version ({change.get('versions')} of {the_bin['sent_back']})", "tests")
                     if change.get("tests") == "failed" and (change.get("versions") or 0) >= the_bin["sent_back"] else
                     ("sent back, and no new version since", "unanswered")
                     if change.get("stands") == "sent_back" and hours(change.get("since")) >= the_bin["unanswered"] else (None, None))
        if why and not change.get("draft"):
            found.append({"number": change["number"], "title": change.get("title") or "", "since": change.get("since") or change.get("opened"),
                          "url": change.get("url"), "kind": "stuck", "why": why, "change": True, "rule": rule})
    return sorted(found, key=lambda i: str(i.get("since") or ""))


BINNED_BEFORE = ("**The builder could not build this**", "**The builder took this up again after it was sent back, and could not put it right**",
                 "**This change has had every build its request allows.**", "**In the bin, for a person:**")    # its words before the mark


def _binned_by_builder(gh, number: int, now: str = "") -> tuple[str, str | None] | None:
    """Did the builder put this item, or this pull request, in the bin itself (its own comment)? When it did: (when,
    the newest such comment's `created_at`, or `now` where its comments could not all be read; the requester it
    recorded there, by the exact-line rule, or None). None when it did not. The builder writes it with the workflow's
    own token always, whether or not it has an account of its own, so only github-actions[bot]'s comments count.
    Every comment is read, as other callers read them; where they cannot all be read (refused, or more than
    COMMENTS_READ), it counts: the breaker errs on the side of stopping new work, and no padding hides it."""
    try:
        comments = gh.pages(f"issues/{number}/comments", COMMENTS_READ)
    except Exception:                                    # noqa: BLE001
        return now, None
    if not isinstance(comments, list) or len(comments) >= COMMENTS_READ:
        return now, None
    said = [c for c in comments if isinstance(c, dict) and str(((c.get("user") or {}).get("login")) or "") == "github-actions[bot]"
            and (BUILDER_BINNED in str(c.get("body") or "") or str(c.get("body") or "").startswith(BINNED_BEFORE))]
    if not said:
        return None
    newest = max(said, key=lambda c: str(c.get("created_at") or ""))
    return str(newest.get("created_at") or now), requester_in_binning(str(newest.get("body") or ""))


STILL_HOURS = 3                  # a built change with nothing happening on it for longer than this holds no `at_once` place
BACKSTOP_HOURS = 24              # only what became stuck within this long counts towards stuck_most_project


def on_machines(change: dict, review: str, tested: bool = True, can_take_up: bool = True, now: datetime.datetime | None = None) -> bool:
    """Is a built change being worked on by machines (and so holds an `at_once` place), rather than waiting on a
    person? From the status report's own reading of it (status.as_open: `stands`, `tests`, `draft`, `last`).

    Machines, and only while all of this holds: something happened on it within STILL_HOURS (`last`); the builder may
    still take it up (`can_take_up`: its request open and versions left); and one of: its review not yet given where
    an automatic reviewer gives it (`review` "machine"); its review given, or no review station, and its tests not yet
    reported where there is a tests station (`tested`); sent back by a review, or its tests failed, awaiting the
    builder's own new version. Everything else waits on a person: a draft; the gate saying a person must review it, or
    that it could not decide; its review waiting where a person gives it (`review` "person"); passed, with its tests
    passed or with no tests station, waiting to be merged; one the builder may no longer take up; one that has stood
    with nothing happening for longer than STILL_HOURS. A change in the bin is a person's too, counted before this."""
    stands, tests = change.get("stands"), change.get("tests")
    if change.get("draft") or stands in ("person", "error") or not can_take_up:
        return False
    if now is not None:
        quiet = _minutes(change.get("last") or change.get("since") or change.get("opened"), now.strftime("%Y-%m-%dT%H:%M:%SZ"))
        if quiet is None or quiet > STILL_HOURS * 60:
            return False
    if stands == "sent_back" or tests == "failed":
        return True
    if stands in (None, "quiet", "waiting") and review != "none":
        return review == "machine"
    return tests is None and tested                    # its tests still to come, where there are tests


def tested_by(cfg: dict | None) -> bool:
    """Has the project a tests station (a `uses: checks` station in intake)? Without one no test result ever comes."""
    return any(isinstance(st, dict) and st.get("uses") == "checks" for st in (((cfg or {}).get("raw") or {}).get("intake") or []))


def reviewed_by(cfg: dict | None) -> str:
    """Who gives a change its review, for `on_machines`: "machine" (an automatic reviewer is named), "person" (a review
    station with no automatic reviewer), or "none" (no review station)."""
    review = (cfg or {}).get("review")
    return "none" if not review else "machine" if review.get("automatic") else "person"


SERVED_READ = 100                 # recent pull requests read to tell who was served least recently (one read a run)


def last_served(gh, repo: str) -> dict[str, str]:
    """{requester: when the newest pull request built for one of their requests was opened}, from the newest
    SERVED_READ pull requests, open or closed, in one read. A built pull request says whose request it was built for
    in its body (REQUESTER_MARK, written by the builder). Where it cannot be read: {} (everybody equal; ties go to
    the oldest waiting item)."""
    try:
        listed = gh.get(f"pulls?state=all&sort=created&direction=desc&per_page={SERVED_READ}")
    except Exception:                                    # noqa: BLE001
        return {}
    out: dict[str, str] = {}
    for p in listed if isinstance(listed, list) else []:
        if not isinstance(p, dict) or built_for(p, repo) is None:
            continue
        seen = requester_marked(p)                   # by the same exact whole-line rule the counts use
        when = str(p.get("created_at") or "")
        if seen and when > out.get(seen, ""):
            out[seen] = when
    return out


def gather(gh, wanted: dict, now: datetime.datetime, since: str, open_changes: list[dict], merged: list[dict], landed: dict,
           lines: dict | None = None, writes=None, unedited=None, review: str = "none", tested: bool = False, gave=None) -> dict:
    """What is waiting in each hopper, what is in the bin, and how long requests took.

    Each waiting item says whether the builder may start on it (`start`: True or False, and `why`), or that it
    is being built (`building`: the pull request's number, from `open_changes`' `item`). `writes(login)` is asked
    only for an item whose hopper lets an agent start; without it nobody is taken to be able to write.

    `open_changes` are the status report's open changes (with `sent_back`, `stands`, `since`); `merged` the pull
    requests merged in the window (with `body` and `merged_at`); `landed` {pull request number: when a release
    carrying it finished}. A request is traced to the pull request whose description closes it in GitHub's own
    words ("Fixes #12"), which is as far as this can see: a request closed by hand, or from another repository,
    is counted as done and not traced."""
    listed = gh.pages("issues?state=open", MAX_ISSUES)
    issues = [i for i in listed if isinstance(i, dict) and "pull_request" not in i and type(i.get("number")) is int]
    the_bin = wanted["bin"]
    binned = in_the_bin(the_bin, issues, open_changes, now, lines) if the_bin else []
    taken = {i["number"] for i in binned if not i.get("change")}
    out = {"hoppers": [], "bin": {"items": binned} if the_bin else None, "cut_short": len(listed) >= MAX_ISSUES}
    closers: dict[int, dict] = {}
    for pr in sorted(merged, key=lambda p: str(p.get("merged_at") or "")):
        for number in CLOSES.findall(pr.get("body") or ""):
            closers.setdefault(int(number), pr)                     # the first pull request merged that closes it
    done_minutes, live_minutes, counted = [], [], set()
    builder = {"at_once": AT_ONCE, "go": None, "stuck_most": STUCK_MOST, "stuck_most_project": STUCK_MOST_PROJECT, "waiting_most": WAITING_MOST,
               **(wanted.get("builder") or {})}
    being_built = {c["item"]: c["number"] for c in open_changes if c.get("item")}
    # Whose each built change is (`requester` of its issue): from the open issues just read, or one read of its own
    # where its issue is not among them. One that cannot be read is NOT_KNOWN for this run: it leaves its real
    # requester's count for the run, and the project-wide backstop still counts it.
    by_number = {i["number"]: i for i in issues}

    def whose(item: int, marked: str | None = None) -> str:
        """A built change's requester: what its pull request recorded when it was opened (`marked`), where its issue
        agrees or cannot be read; its issue's where there is no mark. Where the two disagree only in the key part (the
        same opener), still the recorded one: every door issue has the server's account for its opener, so the key
        recorded when the pull request was opened is what tells it apart, and a door line added or edited in the issue
        later cannot move it (where the record is the plain login, the plain login). Where they disagree in the opener, NOT_KNOWN: an edit never puts a change into somebody
        else's count, and every NOT_KNOWN change counts towards the backstop in full."""
        found = by_number.get(item)
        if found is None:
            try:
                found = gh.get(f"issues/{item}")
            except Exception:                            # noqa: BLE001
                found = None
            by_number[item] = found
        now_says = requester(found)
        if marked is None:
            return now_says
        if now_says in (marked, NOT_KNOWN):
            return marked
        if now_says.partition("#")[0] == marked.partition("#")[0]:
            return marked                                    # the same opener: what was recorded (a key, or the plain login)
        return NOT_KNOWN
    in_bin = {i["number"] for i in binned if i.get("change")}
    rules = {i["number"]: i.get("rule") for i in binned if i.get("change")}
    stuck_of: dict[str, list] = {}
    waiting_of: dict[str, list] = {}
    holding, next_run = [], []
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    recent: set = set()                                  # what became stuck within BACKSTOP_HOURS: only that counts towards the backstop

    def lately(when) -> bool:
        took = _minutes(when, stamp)
        return took is None or took <= BACKSTOP_HOURS * 60
    for change in sorted((c for c in open_changes if c.get("item")), key=lambda c: c["number"]):
        who = whose(change["item"], change.get("requester"))
        issue = by_number.get(change["item"])
        # The builder may still take it up: its request open, and versions left (bin.sent_back, or fewer by its key).
        can_take_up = isinstance(issue, dict) and issue.get("state", "open") == "open" \
            and (change.get("versions") or 1) < builds_allowed(issue, (the_bin or {}).get("sent_back") or DEFAULTS["sent_back"])
        if change["number"] in in_bin:
            stuck_of.setdefault(who, []).append(change["number"])
            # When it became stuck, from what only the factory or somebody who may write can move: by a rule, the
            # change's own newest event (commits, statuses, test results; a comment makes none); given the bin's label,
            # the builder's own binning comment (a person's label is a decision on one change, not a sign the project
            # is broken, and never counts); "sent back, and no new version since" never counts as fresh.
            rule = rules.get(change["number"])
            when = change.get("last") if rule in ("sent_back", "tests") else \
                (lambda b: b[0] if b else None)(_binned_by_builder(gh, change["number"], stamp)) if rule == "label" else None
            if when is not None and lately(when):
                recent.add(change["number"])
        elif on_machines(change, review, tested, can_take_up, now):
            holding.append(change["number"])                   # machines are working on it: it holds a slot
        else:
            waiting_of.setdefault(who, []).append(change["number"])     # it holds no slot: its requester's waiting brake
            if can_take_up and (change.get("stands") == "sent_back" or change.get("tests") == "failed") and not change.get("draft"):
                next_run.append(change["number"])              # (in truth it waits for the builder's next run, not for a person)
    # The items the builder put in the bin itself, with no pull request, by its own comment.
    for item in binned:
        found = _binned_by_builder(gh, item["number"], stamp) if not item.get("change") else None
        if found is not None:
            when, marked = found                              # (the builder's binning comment: its created_at, and whose it recorded)
            stuck_of.setdefault(whose(item["number"], marked), []).append(item["number"])
            if lately(when):
                recent.add(item["number"])
    stuck = sorted(n for ns in stuck_of.values() for n in ns)
    # Towards the backstop each requester counts at most stuck_most, so it is only reached by several being stuck; what
    # is NOT_KNOWN counts in full (no edit can hide stuck changes from the backstop there).
    stuck_across = sum(len(fresh) if who == NOT_KNOWN else min(len(fresh), builder["stuck_most"])
                       for who, ns in stuck_of.items() for fresh in [[n for n in ns if n in recent]])
    held = {}
    for who in set(stuck_of) | set(waiting_of):
        if who == NOT_KNOWN:
            continue                                         # nobody's own limit: only the backstop counts these
        if len(stuck_of.get(who, [])) >= builder["stuck_most"]:
            held[who] = {"why": "stuck", "changes": sorted(stuck_of[who])}
        elif len(waiting_of.get(who, [])) > builder["waiting_most"]:
            held[who] = {"why": "waiting", "changes": sorted(waiting_of[who])}
    known: dict = {}

    def writer(login) -> bool:
        if login not in known:
            known[login] = bool(login and writes and writes(login))
        return known[login]

    def waits(issue: dict, hopper: dict) -> dict:
        start, why = may_start(issue, hopper, builder, writer, unedited, gave)
        who = requester(issue)
        return _item(issue, start=start, why=why, building=being_built.get(issue["number"]), requester=who,
                     updated=issue.get("updated_at"),        # (0.145.0) GitHub's own time for it, as read: a go-ahead is given only while it is still this
                     **({"held": held[who]["why"]} if who in held else {}), **({"door": True} if came_through_door(issue) else {}))

    for hopper in wanted["hoppers"]:
        label = hopper["label"].lower()
        waiting = sorted((waits(i, hopper) for i in issues if label in _labels(i) and i["number"] not in taken), key=lambda i: str(i["since"] or ""))
        taken |= {i["number"] for i in waiting}                     # an issue with two hoppers' labels waits in the first
        # (0.145.0) Asked from the start of `since`'s day (0.145.2; its hour before, which turned every hour), not its second: the same address all day, so that GitHub can
        # answer "not modified", which costs nothing. The issues closed before `since` itself are passed over below.
        closed = gh.get(f"issues?state=closed&labels={urllib.parse.quote(hopper['label'], safe='')}&since={urllib.parse.quote(since[:10] + 'T00:00:00Z' if len(since) >= 10 else since, safe='')}&per_page={MAX_DONE}")
        done = dropped = 0
        for issue in closed if isinstance(closed, list) else []:
            if not isinstance(issue, dict) or "pull_request" in issue or str(issue.get("closed_at") or "") < since or issue.get("number") in counted:
                continue                 # (a request carrying two hoppers' labels is counted in the first)
            counted.add(issue.get("number"))
            if issue.get("state_reason") in ("not_planned", "duplicate"):
                dropped += 1
                continue
            done += 1
            took = _minutes(issue.get("created_at"), issue.get("closed_at"))
            if took is not None:
                done_minutes.append(took)
            pr = closers.get(issue.get("number"))
            live = _minutes(issue.get("created_at"), landed.get(pr["number"])) if pr and landed.get(pr.get("number")) else None
            if live is not None:
                live_minutes.append(live)
        out["hoppers"].append({"id": hopper["id"], "label": hopper["label"], "pick_up": hopper.get("pick_up", PICK_UP[0]),
                               **({"unattended": True} if hopper.get("unattended") else {}), **({"lessons": True} if hopper.get("lessons") else {}),
                               "waiting": waiting, "done": done, "dropped": dropped})
    ready = sorted((i for h in out["hoppers"] for i in h["waiting"] if i["start"] and not i["building"] and not i.get("held")),
                   key=lambda i: (str(i["since"] or ""), i["number"]))
    stopped = stuck_across >= builder["stuck_most_project"]
    # Fair turns: among the requesters with an item ready, the one served least recently (the newest pull request built
    # for them is the oldest, or there is none) goes first; then that requester's oldest item. Read from GitHub only
    # when more than one requester is waiting (one read: last_served). Nothing is remembered between runs.
    nxt = None
    if ready and len(holding) < builder["at_once"] and not stopped:
        first = {}
        for i in ready:
            first.setdefault(i["requester"], i)
        if len(first) > 1:
            served = last_served(gh, gh.repo) if hasattr(gh, "repo") else {}
            for change in open_changes:                          # what is open now counts as served when it was opened
                if change.get("item"):
                    who = whose(change["item"], change.get("requester"))
                    if str(change.get("opened") or "") > served.get(who, ""):
                        served[who] = str(change.get("opened") or "")
            nxt = min(first.values(), key=lambda i: (served.get(i["requester"], ""), str(i["since"] or ""), i["number"]))["number"]
        else:
            nxt = ready[0]["number"]
    out["builder"] = {"at_once": builder["at_once"], "in_progress": sorted(holding), "next_run": sorted(next_run),
                      "waiting": sorted(n for ns in waiting_of.values() for n in ns if n not in next_run),
                      "stuck": stuck, "stuck_most": builder["stuck_most"], "stuck_most_project": builder["stuck_most_project"], "stopped": stopped,
                      "waiting_most": builder["waiting_most"], "held": held,
                      "next": nxt,
                      "used": bool(builder["go"] or any(h.get("pick_up") == "agent" for h in wanted["hoppers"]))}
    out["times"] = {"done": len(done_minutes), "asked_to_done": round(statistics.median(done_minutes)) if done_minutes else None,
                    "traced": len(live_minutes), "asked_to_live": round(statistics.median(live_minutes)) if live_minutes else None}
    return out
