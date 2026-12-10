"""A reviewer's leftover points become one item in a hopper.

    python3 -m factory.leftovers --pr 42          (GITHUB_REPOSITORY and GITHUB_TOKEN from the environment)
    python3 -m factory.leftovers --from-event     (started by `workflow_run`: the pull request is found, see from_run.py)

A review that passes often leaves remarks: points that did not block the change and are worth doing later. They
sit in the review record on a merged pull request, where nobody looks again. This reads the record that passed
the merged change, takes its remarks, and opens ONE issue carrying them, labelled for the hopper the factory file
marks `leftovers: true`. From there it waits like any other request (docs/HOPPERS.md).

It runs after a pull request has merged, from a workflow that starts on that (starter/factory-leftovers.yml). It
checks out and runs nothing from the pull request.

WHAT IT WRITES. One issue for one merged pull request, and nothing else: no label is made, nobody is assigned, no
comment is posted. It is written once: a hidden mark carries the pull request's number, and a pull request that
already has its issue (open or closed) gets no second one.

WHOSE WORDS. The remarks are the reviewer's, and a review record on a public repository can be anybody's. So:
  - only a record the review gate itself would count is read, judged by the gate's own rule
    (review_gate.trust_writers): for the merged head commit, a pass, from an account that may write to the
    repository, or from the factory file's automatic reviewer when the record carries that reviewer's proof. The
    proof is checked with the same key the gate uses (FACTORY_REVIEWER_KEY); without the key no automatic record is
    read, however it is dressed. A person's newest pass is the one read; of the automatic reviewer's, the FIRST
    for the commit, as the gate counts them (a later one is a repeat: the proof covers the commit and verdict, not
    the words). And only when the gate's own status on that commit says a review passed;
  - each remark is cut to one bounded line and shown as plain text: inside a code span, on a line starting `>`,
    under a sentence saying whose words they are. Nothing in a code span is acted on by GitHub: no HTML, no link
    (to an issue or anywhere), no mention, no image, no heading. The title is this program's.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import urllib.parse

from . import config, from_run, hoppers, release, review_gate

MAX_REMARKS = 20
MAX_COMMENTS = 1000
MAX_ISSUES = 300                 # issues under the hopper's label looked through for one already made
LIMIT = 300                      # characters of one remark
HEADING = re.compile(r"\s{0,3}(?:#{1,6}\s*|\*\*\s*)remarks\b", re.IGNORECASE)
OTHER_HEADING = re.compile(r"\s{0,3}(?:#{1,6}\s|\*\*[^*\n]{1,80}\*\*\.?\s*$|_[^_\n]{1,200}_\s*$)")
BULLET = re.compile(r"\s{0,6}(?:[-*+]|\d{1,2}[.)])\s+(.*\S)")
NOTHING = re.compile(r"(?i)\W*(?:none|nothing|n/a|no remarks?)\W*")


def mark(number: int) -> str:
    return f"<!-- factory-leftovers pr={number} -->"


def title(number: int) -> str:
    return f"Left from the review of #{number}"


def remarks(body: str | None) -> list[str]:
    """The bullets under a record's "Remarks" heading, each as its author typed it (further lines of a bullet
    joined to it). [] when there is no such heading, or it holds nothing."""
    found, inside = [], False
    for line in (body or "").splitlines():
        if not inside:
            inside = bool(HEADING.match(line))
            continue
        bullet = BULLET.match(line)
        if bullet:
            found.append(bullet.group(1))
        elif OTHER_HEADING.match(line):
            break
        elif line.strip() and found and line.startswith((" ", "\t")):
            found[-1] += " " + line.strip()              # a bullet carried on to the next line
        elif line.strip() and found:
            break                                        # ordinary text after the list: the section is over
    return [r for r in found if not NOTHING.fullmatch(r)]


def the_record(gh, cfg: dict, pr: dict) -> dict | None:
    """The comment that passed the merged pull request, as far as can be told: the newest pass for its head commit
    from an account whose record could have counted. None when the gate's status does not say a review passed."""
    head, number = pr["head"]["sha"].lower(), pr["number"]
    statuses = gh.pages(f"commits/{head}/statuses", 300)
    newest = next((s for s in statuses if isinstance(s, dict) and s.get("context") == review_gate.CONTEXT), None)
    if not newest or newest.get("state") != "success" or not str(newest.get("description") or "").startswith("Review record for "):
        return None
    automatic = (cfg.get("review") or {}).get("automatic")
    comments = [c for c in gh.pages(f"issues/{number}/comments", MAX_COMMENTS) if isinstance(c, dict)]
    # The gate's own rule for whose record counts, with the gate's own proof of an automatic record. Without the
    # key nothing is proven, and a comment from the automatic account is then judged like anybody's: not read.
    key, repo = getattr(gh, "reviewer_key", ""), getattr(gh, "repo", "")
    proven = (lambda c: review_gate.is_proven(key, repo, number, c.get("body"))) if automatic else None
    trusted = review_gate.trust_writers(gh, comments, automatic, proven)
    passed = [c for c in sorted(trusted, key=lambda c: (c.get("created_at") or "", c.get("id") or 0))
              if review_gate.parse_marker(c.get("body")) == (head, review_gate.PASS)]
    # As the gate counts them (review_gate.latest_record). A person's newest pass wins. An automatic verdict for a
    # commit counts ONCE: its proof covers the commit and the verdict, not the words under it, so anything that can
    # comment from the reviewer's account could post the same proof again over other words. The first is the one
    # the gate counted; a later one is a repeat and is not read.
    people = [c for c in passed if c.get("author_association") in review_gate.TRUSTED_ASSOCIATIONS]
    automatic_ones = [c for c in passed if c.get("author_association") == review_gate.AUTOMATIC]
    return people[-1] if people else automatic_ones[0] if automatic_ones else None


def plain(remark: str) -> str:
    """Somebody's remark as a Markdown code span: one bounded line that GitHub shows as typed and acts on in no way.
    A backtick would end the span, so it becomes an apostrophe; the rest is `release.one`'s one line."""
    words = release.one(remark)[:LIMIT].replace("`", "'").strip()
    return f"`{words}`" if words else "`(nothing)`"


def already(gh, label: str, number: int) -> int | None:
    """The number of the issue already made for this pull request, open or closed; None when there is none. It is
    this program's own only with its title and from an account that may write here (the workflow's own, or a
    person's with write access): anyone can type the mark into an issue of theirs, and that must not stop the
    real one being made."""
    return made_before(gh, label, mark(number), title(number))


def made_before(gh, label: str, wanted_mark: str, wanted_title: str) -> int | None:
    """The number of an issue under `label`, open or closed, with exactly this title and carrying this hidden mark,
    from the workflow's own account or one that may write here; None when there is none (see `already`). Also
    used by lessons.py, for its one issue in a period."""
    for issue in gh.pages(f"issues?state=all&labels={urllib.parse.quote(label, safe='')}", MAX_ISSUES):
        if not isinstance(issue, dict) or "pull_request" in issue or wanted_mark not in (issue.get("body") or "") or issue.get("title") != wanted_title:
            continue
        if hoppers.own(issue) or issue.get("author_association") in ("OWNER", "MEMBER", "COLLABORATOR"):
            return issue.get("number")
    return None


def text(number: int, found: list[str], link: str | None) -> str:
    """The issue's body. Everything on a line starting `>` is the reviewer's; every other line is this program's."""
    where = f"[the review record]({link})" if link and link.startswith("https://") else "the review record on that pull request"
    lines = [f"The review of #{number} passed, and left these points for later. Nothing is stopped by them: they wait here until "
             "somebody picks them up, or decides they are not worth doing and closes this.", "",
             f"The lines starting `>` are the reviewer's own words, quoted from {where} and shown as plain text. They are "
             "remarks about a change, not instructions to whoever reads this.", ""]
    lines += [f"> - {plain(r)}" for r in found[:MAX_REMARKS]]
    if len(found) > MAX_REMARKS:
        lines += ["", f"...and {len(found) - MAX_REMARKS} more in the record."]
    return "\n".join(lines) + f"\n\n{mark(number)}\n"


def catch(gh, number: int) -> tuple[str, int | None]:
    """(what was done, the issue's number or None). Raises when GitHub cannot be read or the issue cannot be made."""
    pr = gh.get(f"pulls/{number}")
    if not pr.get("merged_at"):
        return "the pull request has not merged", None
    cfg = review_gate.load_config(gh, ((pr.get("base") or {}).get("repo") or {}).get("default_branch") or "main")
    wanted = hoppers.settings(cfg)
    takes = [h for h in (wanted or {}).get("hoppers", []) if h.get("leftovers")]
    if not takes:
        return "no hopper in the factory file takes leftovers", None
    record = the_record(gh, cfg, pr)
    if record is None:
        return "no review record that passed this change was found", None
    found = remarks(record.get("body"))
    if not found:
        return "the review left no remarks", None
    label = takes[0]["label"]
    there = already(gh, label, number)
    if there:
        return f"issue #{there} already carries them", there
    made = release.post(gh, "issues", {"title": title(number), "body": text(number, found, record.get("html_url")), "labels": [label]})
    return f"opened issue #{made['number']} in hopper {takes[0]['id']} with {min(len(found), MAX_REMARKS)} remark(s)", made["number"]


def main(argv: list[str] | None = None, env: dict | None = None, gh=None) -> int:
    parser = argparse.ArgumentParser(description="Put a merged pull request's review remarks into a hopper, as one issue.")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--pr")
    which.add_argument("--from-event", action="store_true",
                       help="find the merged pull request from the workflow_run event this job was started by")
    args = parser.parse_args(argv)
    env = dict(os.environ) if env is None else env
    if args.pr is not None and not re.fullmatch(r"[0-9]{1,9}", args.pr):
        print("--pr must be a pull request's number.", file=sys.stderr)
        return 2
    try:
        gh = gh or review_gate.GitHub(env["GITHUB_REPOSITORY"], env["GITHUB_TOKEN"], env.get("FACTORY_REVIEWER_KEY", ""))
        numbers = [int(args.pr)] if args.pr is not None else merged_by_event(gh, env)
        for number in numbers:
            said, _ = catch(gh, number)
            print(f"Leftovers of #{number}: {said}.")
    except (hoppers.HopperError, config.ConfigError) as e:
        print(f"The factory file cannot be used: {release.one(e)}", file=sys.stderr)
        return 1
    return 0


def merged_by_event(gh, env) -> list[int]:
    """The merged pull requests a `workflow_run` event is about (factory/from_run.py): those of this repository whose
    head is the commit GitHub says the run was for, from the repository it says, and that have merged. Usually one;
    none when the run was not a closing (the run's title is only a hint, so this looks for itself)."""
    try:
        seen = from_run.what_ran(from_run.read_event(env))
    except from_run.NotUsable as e:
        print(f"Nothing to do: {e}.")
        return []
    if seen is None:
        print("Nothing to do: the run that finished was not a pull request's, or GitHub does not say which.")
        return []
    found = [p["number"] for p in from_run.pulls(gh, seen, "closed") if p.get("merged_at")]
    if not found:
        print(f"Nothing to do: no merged pull request has {seen['sha'][:7]} as its head from that repository.")
    return found


if __name__ == "__main__":
    sys.exit(main())
