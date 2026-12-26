"""Plain words for a channel: one sentence for an event, for a person who does not live in GitHub.

    text(event, repo, server)  -> the sentence, or None when the event says nothing a person in a channel needs
    for_channel(event)         -> is it one a text sink is sent when its entry names no `only` (DEFAULT_TYPES)

A sentence is made of the factory's own words, numbers and links, and nothing else. It never holds other people's
words: no title, no review's summary, no branch name, no account's name, no check's name, no reason text. Those are
not in the event, or are in it as other people chose to write them, and are never fetched to put in a sentence.
What it may hold beside the factory's words:

    numbers           a change's, a request's, a run's: whole numbers, written as digits
    a line's id       from the factory file, shown only when it is letters, digits and `-` (LINE); else "a line"
    a release's id    the line's id and the run's number (`api-212`), on the same terms
    one link          to the project's own pages on GitHub, built here from checked numbers: a change's page, a
                      run's page (only when the event's own link is exactly that), or the project's Actions page

So no character a channel reads as markup or as a mention (`<`, `>`, `&`, `*`, `_`, `~`, `@`, `|`, a backtick) can
appear outside the link, and the link is made of letters, digits and `/:.-` and the project's own name. Slack and
Google Chat turn a plain address into a link; nothing else is formatted.
"""
from __future__ import annotations

import re

LINE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,39}")
SHIPMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,39}-[0-9]{1,9}")
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9][A-Za-z0-9.-]{0,99}")
SERVER = re.compile(r"https://[a-z0-9][a-z0-9.-]{0,251}[a-z0-9]")
LISTED = 10                      # numbers named in one sentence; the rest are counted

# What a text sink is sent when its entry names no `only`: what a person must act on, and what they were waiting
# for. A channel is not sent every status: a wait for a review, a pass, a new commit, a test result.
DEFAULT_TYPES = ("action.needed", "shipment.held", "shipment.landed", "shipment.rolled_back", "change.merged")


def for_channel(event: dict) -> bool:
    """Is this event one a text sink with no `only` is sent? The default types, and a release or watch that went
    wrong on a line (a `station.finished` on a line that failed, or could not tell)."""
    if event.get("type") in DEFAULT_TYPES:
        return True
    return event.get("type") == "station.finished" and isinstance(event.get("line"), str) and event.get("outcome") in ("failed", "error")


def _numbers(values, word: str) -> str:
    """'change #11', 'changes #11 and #12', 'changes #11, #12 and 3 more'."""
    found = [v for v in values if type(v) is int and 0 < v < 10**9] if isinstance(values, list) else []
    found = list(dict.fromkeys(found))
    if not found:
        return ""
    shown = [f"#{n}" for n in found[:LISTED]]
    more = len(found) - len(shown)
    if more:
        listed = ", ".join(shown) + f" and {more} more"
    elif len(shown) > 1:
        listed = ", ".join(shown[:-1]) + " and " + shown[-1]
    else:
        listed = shown[0]
    return f"{word}{'s' if len(found) > 1 else ''} {listed}"


def _line(event: dict) -> str:
    line = event.get("line")
    return f"the {line} line" if isinstance(line, str) and LINE.fullmatch(line) else "a line"


def _release(event: dict) -> str:
    shipment = event.get("shipment")
    return f"release {shipment}" if isinstance(shipment, str) and SHIPMENT.fullmatch(shipment) else "a release"


def _requests(event: dict) -> list[int]:
    found = (((event.get("data") or {}).get("factory") or {}).get("requests")) if isinstance(event.get("data"), dict) else None
    return [n for n in found if type(n) is int and 0 < n < 10**9] if isinstance(found, list) else []


def link(event: dict, repo: str, server: str = "https://github.com") -> str | None:
    """The one link: a change's page, or the run the event names when its own link is exactly a run of this
    project, or the project's Actions page. None when the project's name or the server is not plain."""
    if not isinstance(repo, str) or not REPO.fullmatch(repo) or not isinstance(server, str) or not SERVER.fullmatch(server):
        return None
    base = f"{server}/{repo}"
    number = (event.get("change") or {}).get("number") if isinstance(event.get("change"), dict) else None
    if type(number) is int and 0 < number < 10**9:
        return f"{base}/pull/{number}"
    m = re.fullmatch(re.escape(base) + r"/actions/runs/([0-9]{1,20})", str(event.get("evidence") or ""))
    return f"{base}/actions/runs/{m.group(1)}" if m else f"{base}/actions"


def words(event: dict) -> str | None:
    """The sentence without its link. None: nothing a person in a channel needs (deliberate silence)."""
    kind = event.get("type")
    change = (event.get("change") or {}).get("number") if isinstance(event.get("change"), dict) else None
    one = f"change #{change}" if type(change) is int and 0 < change < 10**9 else "a change"
    One = one[0].upper() + one[1:]
    code = str((event.get("reason") or {}).get("code") or "") if isinstance(event.get("reason"), dict) else ""
    outcome = event.get("outcome")
    on_line = isinstance(event.get("line"), str)
    if kind == "change.opened":
        return f"{One} was opened."
    if kind == "change.updated":
        return None
    if kind == "change.closed":
        return f"{One} was closed without being merged."
    if kind == "change.merged":
        asked = _requests(event)
        if asked:
            return f"{One} was merged. It closes {_numbers(asked, 'request')}, which will be live once it is released."
        return f"{One} was merged."
    if kind == "change.sorted":
        return None
    if kind == "action.needed":
        if code == "review.person_needed":
            return f"{One} needs a person's review before it can be merged. Please review it."
        return f"{One} is waiting for a person before it can go on."
    if kind == "action.cleared":
        return None
    if kind == "station.entered":
        return None
    if kind == "shipment.held":
        carried = _numbers(event.get("carries"), "change")
        return f"A release on {_line(event)} is waiting for a person to release it" + (f": it carries {carried}." if carried else ".")
    if kind == "shipment.started":
        return None
    if kind == "shipment.landed":
        asked = _requests(event)
        live = (f" {_numbers(asked, 'Request')} {'are' if len(asked) > 1 else 'is'} live." if asked else "")
        Release = _release(event)
        return f"{Release[0].upper() + Release[1:]} is live on {_line(event)}.{live}"
    if kind == "shipment.rolled_back":
        return f"{_release(event)[0].upper() + _release(event)[1:]} on {_line(event)} was undone: the live system was unwell after it, so the version before it is back."
    if kind == "station.finished" and on_line:
        Release = _release(event)
        if code == "release.before-gate":
            return f"A release on {_line(event)} stopped before the gate, so nothing was released. Someone should look at the run."
        if code == "watch.undo_failed":
            return f"The live system was unwell after {Release} on {_line(event)}, and the undo did not finish. Someone must act now."
        if code == "watch.not_undone":
            return f"The live system was unwell after {Release} on {_line(event)}, and there is no undo, so it is still live. Someone must act now."
        if code == "watch.undo_held":
            return (f"The live system was unwell after {Release} on {_line(event)}, but the watch could not tell whether it was still the release "
                    "live, so nothing was undone. Someone must decide now.")
        if code == "watch.superseded":
            return f"The live system was unwell after {Release} on {_line(event)}, but the line had been released again, so nothing was undone. Someone should look."
        if code == "watch.lost":
            return f"The watch could not look at the live system after {Release} on {_line(event)}. Someone should check it."
        if outcome in ("failed", "error"):
            return f"{Release[0].upper() + Release[1:]} on {_line(event)} did not finish. Someone should look at the run."
        return None
    if kind == "station.finished":
        if code == "checks.pass":
            return None
        if code == "checks.failed":
            return f"The required checks failed on {one}."
        if outcome == "sent_back":
            return f"{One} was sent back by its review: it needs a new version."
        if code == "review.pass_unattended":
            return f"{One} passed review by the automatic reviewer alone, because unattended mode is on."
        if outcome == "pass" and code == "review.status_unrecognised":
            return f"A status that is not the review gate's let {one} pass. Someone should check who set it."
        if outcome == "pass":
            return f"{One} passed review."
        if outcome == "skipped":
            return None
        if outcome == "error":
            return f"The review check could not decide on {one}. Someone should look at its run."
        return None
    return None


def text(event: dict, repo: str, server: str = "https://github.com") -> str | None:
    """The sentence with its link, or None."""
    said = words(event)
    if said is None:
        return None
    where = link(event, repo, server)
    return f"{said} {where}" if where else said
