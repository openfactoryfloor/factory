"""The factory's record as one page a person can read: every change, its journey drawn as a run of marks.

    GITHUB_REPOSITORY=owner/repo GITHUB_TOKEN=... python -m factory.page --out record.html

It reads what `factory.events` reads (pull requests, the gate's statuses, review records) and writes one HTML file
that holds everything it shows: no server, nothing fetched when it is opened but two typefaces. Each change is a
row; opening it lists each step, and a review that sent it back shows its own plain-words summary (the `In short`
block of the review standard) and, on request, the review in full.

The page is a picture taken when it was built. Build it again to bring it up to date.

What a pull request's author or a reviewer wrote (titles, reviews) is put on the page as text, never as markup: the
page's script builds every element itself and sets only text. The data is carried as JSON inside a script element,
with `<` written as an escape so that nothing in it can close that element.

`--fragment` leaves off the outer document (for a host that supplies its own).
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import http.client
import json
import os
import pathlib
import re
import sys
import urllib.error

from . import config, events, review_gate, status

TEMPLATE = pathlib.Path(__file__).with_name("page_template.html")
MAX_REVIEW = 40_000              # characters of one review kept on the page
MAX_CHANGES = 200
MAX_LINK = 2000
AT_ONCE = 6

KIND = {"change.opened": "opened", "change.updated": "updated", "change.merged": "merged", "change.closed": "closed",
        "action.needed": "person"}
OUTCOME = {events.PASSED: "passed", events.SENT_BACK: "sent_back", events.SKIPPED: "no_review", events.ERROR: "error"}


def who(event: dict) -> str | None:
    actor = event.get("actor") or {}
    if actor.get("kind") == "agent":
        return events.agent_words(actor, lambda login: login if isinstance(login, str) else None)
    if actor.get("kind") == "person" and isinstance(actor.get("id"), str):
        return actor["id"]
    return None


def steps(evs: list[dict]) -> dict[int, dict]:
    """Each change's journey, from the events: {number: {"number", "state", "steps": [{"k", "t", ...}]}}."""
    changes: dict[int, dict] = {}
    for e in evs:
        number = e["change"]["number"]
        c = changes.setdefault(number, {"number": number, "title": "", "url": "", "state": "open", "steps": []})
        if e["type"] == "action.cleared":
            continue
        kind = KIND.get(e["type"]) or ("waiting" if e["type"] == "station.entered" else OUTCOME.get(e.get("outcome"), "other"))
        if events.is_checks(e):
            kind = "tests_failed" if e.get("outcome") == "failed" else "tests_passed"
            step = {"k": kind, "t": e["time"]}
            if kind == "tests_failed":
                step["checks"] = [str(n)[:100] for n in e["data"]["factory"]["checks"].get("failed") or []][:10]      # the factory file's own names
            if isinstance(e.get("evidence"), str) and e["evidence"].startswith("https://") and len(e["evidence"]) <= MAX_LINK:
                step["link"] = e["evidence"]
            c["steps"].append(step)
            continue
        odd = bool(((e.get("data") or {}).get("factory") or {}).get("unrecognised_status"))
        before = [s for s in c["steps"] if not s["k"].startswith("tests_")]      # a test result between two waits does not make them two
        if kind == "waiting" and before and before[-1]["k"] == "waiting" and bool(before[-1].get("odd")) == odd:
            continue
        step = {"k": kind, "t": e["time"]}
        if kind in ("passed", "sent_back", "opened", "merged") and who(e):
            step["who"] = who(e)
        if kind in ("passed", "sent_back") and isinstance(e.get("evidence"), str):
            if e["evidence"].startswith("https://") and len(e["evidence"]) <= MAX_LINK:   # only ever https, here and again in the page's script
                step["link"] = e["evidence"]
            # A link that ends like a comment's may be a review record's own, or a status's link that its writer
            # chose to look like one. `gather` reads the comment and keeps it only if it is that record.
            rid = status.comment_id(e["evidence"])
            if rid:
                step["rid"] = rid
                step["_sha"] = (e.get("change") or {}).get("commit")
        if odd:
            step["odd"] = True
        if kind == "passed" and (e.get("reason") or {}).get("code") == "review.pass_unattended":
            step["alone"] = True                         # passed by the automatic review alone: unattended mode is on
        c["steps"].append(step)
        if kind in ("merged", "closed"):
            c["state"] = kind
    return changes


def gather(gh, cfg: dict, limit: int = 60, context: str = review_gate.CONTEXT, recorded: str | None = None) -> tuple[dict, dict]:
    """The page's data and the reviews' text: ({"repo", "recorded", "changes": [...]}, {comment id: text})."""
    limit = max(1, min(limit, MAX_CHANGES))       # main() says so when it changes what was asked for
    evs = events.export(gh, cfg, limit=limit, context=context, recorded=recorded)
    changes = steps(evs)
    wanted = sorted({s["rid"] for c in changes.values() for s in c["steps"] if s.get("rid")})

    def title(number: int):
        pr = gh.get(f"pulls/{number}")
        return number, status.one_line(pr.get("title") or "", 200), pr.get("html_url") if isinstance(pr.get("html_url"), str) else ""

    def review(rid: str):
        try:
            comment = gh.get(f"issues/comments/{rid}")
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):             # the comment has been deleted since
                return rid, None
            raise
        if not isinstance(comment, dict) or not isinstance(comment.get("body"), str):
            return rid, None
        return rid, (comment["body"], comment.get("html_url"))

    with concurrent.futures.ThreadPoolExecutor(AT_ONCE) as pool:
        titles = list(pool.map(title, sorted(changes)))
        bodies = dict(pool.map(review, wanted))
    for number, text, url in titles:
        changes[number].update(title=text, url=url if url.startswith("https://") else "")
    reviews = {}
    for c in changes.values():
        for s in c["steps"]:
            # Kept only when the comment read is the very one the step links to, and is a review record. Otherwise a
            # status whose link was written to end like a comment's could show somebody else's words as the review.
            body, link = bodies.get(s.get("rid")) or (None, None)
            # ...and it must be a comment on this very pull request: a status that links to another one's genuine
            # record must not borrow it.
            here = f"/pull/{c['number']}#issuecomment-{s.get('rid')}"
            # ...and be the record of this step: the gate's own reading of its first line must give this step's
            # commit and this step's verdict.
            wanted = (s.pop("_sha", None), "pass" if s["k"] == "passed" else "findings")
            if body is None or link != s.get("link") or not str(link).endswith(here) or review_gate.parse_marker(body) != wanted:
                s.pop("rid", None)
                s.pop("_sha", None)
                continue
            reviews[s["rid"]] = body if len(body) <= MAX_REVIEW else body[:MAX_REVIEW] + "\n\n(The rest is on GitHub.)"
            if s["k"] == "sent_back":
                s["why"] = status.in_short(body)
    recorded = max((e["recorded"] for e in evs), default=recorded or "")
    data = {"slug": re.sub(r"[^A-Za-z0-9-]", "-", gh.repo), "repo": gh.repo, "note": "The factory's record", "recorded": recorded,
            "changes": sorted(changes.values(), key=lambda c: -c["number"]), "lines": releases(gh, cfg),
            # Unattended mode (docs/UNATTENDED.md): who acknowledged it and when, or None while it is off.
            "unattended": {"acknowledged_by": status.one_line(cfg["unattended"]["acknowledged_by"], 40),
                           "acknowledged_on": status.one_line(cfg["unattended"]["acknowledged_on"], 10)} if cfg.get("unattended") else None}
    return data, reviews


MAX_RELEASES = 30


def releases(gh, cfg: dict) -> list[dict] | None:
    """Each release line's news, newest first, for the lines that name their workflow (docs/EVENTS.md, "Releases").
    Everything in it is the factory's own: a time, a kind, change numbers, a link to the run. None when the
    releases could not be read; the rest of the page does not depend on them."""
    now = datetime.datetime.now(datetime.timezone.utc)
    try:
        found = status.release_lines(gh, cfg, "", now.strftime("%Y-%m-%dT%H:%M:%SZ"), now, batch=False)
    except http.client.HTTPException:
        return None
    if found is None:
        return None
    return [{"line": ln["line"],
             "items": [{"k": i["what"], "t": i["when"], "carries": i["carries"], "hand": bool(i.get("by_hand")), **({"alone": True} if i.get("unattended") else {}),
                        "link": i["url"] if isinstance(i.get("url"), str) and i["url"].startswith("https://") and len(i["url"]) <= MAX_LINK else ""}
                       for i in reversed(ln["recent"][-MAX_RELEASES:])]} for ln in found]


def carry(value) -> str:
    """JSON that is safe inside a script element: no `<` (so no `</script>` and no `<!--`), and plain ASCII."""
    # ASCII only: every other character is written as an escape, so line separators, and a stray half of a
    # character pair that could not be written to a file, are no trouble.
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True).replace("<", "\\u003c")


def render(data: dict | list[dict], reviews: dict, fragment: bool = False) -> str:
    """The page. `data` is one repository's record, or several (each becomes a tab)."""
    projects = data if isinstance(data, list) else [data]
    template = TEMPLATE.read_text(encoding="utf-8")
    for mark in ("/*DATA*/", "/*REVIEWS*/"):
        if template.count(mark) != 1:
            raise RuntimeError(f"the page template must hold {mark} exactly once")
    head, rest = template.split("/*DATA*/")
    middle, tail = rest.split("/*REVIEWS*/")
    page = head + carry(projects) + middle + carry(reviews) + tail       # joined, not replaced: the data cannot hold a mark
    if fragment:
        return page
    return ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n</head>\n<body style="margin:0">\n' + page + "\n</body>\n</html>\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write the factory's record as one HTML page.")
    parser.add_argument("--out", required=True, help="the file to write")
    parser.add_argument("--changes", type=int, default=60, help=f"how many of the most recently changed pull requests (default 60, at most {MAX_CHANGES})")
    parser.add_argument("--context", default=review_gate.CONTEXT, help="the name of the gate's status (default independent-review)")
    parser.add_argument("--fragment", action="store_true", help="leave off the outer document")
    args = parser.parse_args(argv)
    token = os.environ.get("GITHUB_TOKEN") or ""
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*/[A-Za-z0-9_-][A-Za-z0-9_.-]*", os.environ.get("GITHUB_REPOSITORY") or "") \
            or not re.fullmatch(r"[!-~]+", token):
        print("Set GITHUB_REPOSITORY (OWNER/REPO) and GITHUB_TOKEN (a token that can read it).", file=sys.stderr)
        return 2
    if not 1 <= args.changes <= MAX_CHANGES:
        print(f"--changes must be from 1 to {MAX_CHANGES}.", file=sys.stderr)
        return 2
    gh = review_gate.GitHub(os.environ["GITHUB_REPOSITORY"], token)
    try:
        cfg = config.parse(gh._request("GET", f"contents/{config.FILE}", accept="application/vnd.github.raw+json").decode("utf-8", "replace"))
        data, reviews = gather(gh, cfg, args.changes, context=args.context)
        page = render(data, reviews, args.fragment)
    except urllib.error.HTTPError as e:
        print(f"GitHub could not find something asked for (HTTP 404): is there a {config.FILE} on the default branch, and can this token read the repository?" if e.code == 404
              else f"GitHub failed on a request (HTTP {e.code}); try again later." if e.code >= 500
              else f"GitHub refused a request (HTTP {e.code}): the token may lack access, or have reached its hourly limit.", file=sys.stderr)
        return 2
    except config.ConfigError as e:
        print(str(e), file=sys.stderr)
        return 2
    except (OSError, http.client.HTTPException, json.JSONDecodeError):
        print("GitHub could not be reached, or its answer could not be read.", file=sys.stderr)
        return 2
    try:
        pathlib.Path(args.out).write_text(page, encoding="utf-8")
    except OSError as e:
        print(f"The page could not be written to {args.out}: {e.strerror or e}", file=sys.stderr)
        return 1
    print(f"Wrote {args.out}: {len(data['changes'])} changes, {len(reviews)} reviews, {len(page.encode('utf-8')):,} bytes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
