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

Nothing here starts work, moves an item, or writes to GitHub (leftovers.py is the one part that writes, and
only an issue). docs/HOPPERS.md.

WHOSE WORDS. A hopper's id and label are the factory file's own. An issue's title is whatever its author typed:
this module hands titles on untouched and the report gives them a line of their own (status.py).
"""
from __future__ import annotations

import datetime
import re
import statistics
import urllib.parse

from . import release

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")
LABEL = re.compile(r"[^\x00-\x1f\x7f,]{1,50}")           # a GitHub label's name: no comma, at most 50 characters
HOLD = re.compile(r"<!-- factory-release-hold line=([A-Za-z0-9_-]{1,40}) -->")
# GitHub's own closing words, for a request in the same repository: "Fixes #12", "closes: #12", "Resolved #12".
CLOSES = re.compile(r"(?i)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+#([0-9]{1,9})\b")
MAX_ISSUES = 1000                # open issues and pull requests read; with more, the report says it may be short
MAX_DONE = 100                   # requests closed in the window, read for each hopper
DEFAULTS = {"held_after": 48, "sent_back": 3, "unanswered": 72}


class HopperError(ValueError):
    """The factory file's `hoppers` or `bin` cannot be used."""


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
        if not isinstance(h, dict) or sorted((k for k in h if k != "leftovers"), key=str) != ["id", "label"]:
            raise HopperError("each hopper has an `id` and a `label`, and may say `leftovers: true`")
        if h.get("leftovers", False) not in (True, False):
            raise HopperError("a hopper's `leftovers` is true or false")
        ident, label = h["id"], h["label"]
        if not (isinstance(ident, str) and ID.fullmatch(ident)):
            raise HopperError("a hopper's `id` is letters, digits, - and _")
        if not (isinstance(label, str) and LABEL.fullmatch(label) and label.strip() == label):
            raise HopperError(f"hopper {ident}: `label` is the name of a GitHub label, at most 50 characters with no comma")
        if ident in seen_ids or label.lower() in seen_labels:
            raise HopperError(f"two hoppers share the id or the label of {ident}")
        seen_ids.add(ident)
        seen_labels.add(label.lower())
        out.append({"id": ident, "label": label, "leftovers": h.get("leftovers") is True})
    if sum(1 for h in out if h["leftovers"]) > 1:
        raise HopperError("only one hopper may say `leftovers: true`")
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
    return {"hoppers": out, "bin": the_bin}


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
            found.append(_item(issue, kind="by_hand", why="put in the bin by a person"))
    for change in open_changes:
        times = change.get("sent_back") or 0
        # Sent back many times and still not through: a change that has since passed review is not stuck.
        why = (f"sent back {times} times" if times >= the_bin["sent_back"] and change.get("stands") not in ("ready", "person") else
               "sent back, and no new version since" if change.get("stands") == "sent_back" and hours(change.get("since")) >= the_bin["unanswered"] else None)
        if why and not change.get("draft"):
            found.append({"number": change["number"], "title": change.get("title") or "", "since": change.get("since") or change.get("opened"),
                          "url": change.get("url"), "kind": "stuck", "why": why, "change": True})
    return sorted(found, key=lambda i: str(i.get("since") or ""))


def gather(gh, wanted: dict, now: datetime.datetime, since: str, open_changes: list[dict], merged: list[dict], landed: dict,
           lines: dict | None = None) -> dict:
    """What is waiting in each hopper, what is in the bin, and how long requests took.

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
    for hopper in wanted["hoppers"]:
        label = hopper["label"].lower()
        waiting = sorted((_item(i) for i in issues if label in _labels(i) and i["number"] not in taken), key=lambda i: str(i["since"] or ""))
        taken |= {i["number"] for i in waiting}                     # an issue with two hoppers' labels waits in the first
        closed = gh.get(f"issues?state=closed&labels={urllib.parse.quote(hopper['label'], safe='')}&since={urllib.parse.quote(since, safe='')}&per_page={MAX_DONE}")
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
        out["hoppers"].append({"id": hopper["id"], "label": hopper["label"], "waiting": waiting, "done": done, "dropped": dropped})
    out["times"] = {"done": len(done_minutes), "asked_to_done": round(statistics.median(done_minutes)) if done_minutes else None,
                    "traced": len(live_minutes), "asked_to_live": round(statistics.median(live_minutes)) if live_minutes else None}
    return out
