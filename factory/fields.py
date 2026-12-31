"""The few fields that are ever kept of what GitHub says of a project, by the question each answers (FIELDS). Used by the
stored copy (copied.py, whose words say what is kept and what never is) and by what is taken from GitHub's deliveries
(feed.py). Only words and shapes: nothing here reads or writes anything. tests/test_copied.py holds the list to the letter.
"""
from __future__ import annotations

import re

from . import cost, hoppers, merger, release, review_gate, sinks, status, watch

ALONE = 14                       # days a stored copy is kept after it was last written: nothing removes one by itself, and anybody's project may be on a floor
DAYS = 365                       # THE CEILING for the feed, and for the stored copy of a project whose account is on the feed's list (feed.Feed.keeps), and no other: kept
                                 # while the factory is connected, and gone twelve months after somebody let in last looked, so that a
                                 # "disconnected" message that was lost leaves nothing for ever
TITLE = 256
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


def fields_of(path: str, table=None):
    return next((fields for shape, fields in (FIELDS if table is None else table) if shape.fullmatch(path)), None)
