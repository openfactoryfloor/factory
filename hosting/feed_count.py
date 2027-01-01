#!/usr/bin/env python3
"""Add up the floor's "Feed of" lines (docs/SERVERLESS.md, "The feed"): read only, from a file or from what is piped in.

    aws logs tail /aws/lambda/factory-floor-NAME --since 7d --format short --filter-pattern '"Feed of"' | python3 hosting/feed_count.py

It asks nobody anything. It prints numbers, dates and its own fixed words: whatever else a line holds is left out, and
only how many such lines there were is said.

WHAT IS PIPED IN IS TRUSTED WITH NOTHING. A line counts only when all of it is the date `aws logs tail` writes (with the
stream's name after it, or not) and then exactly what the floor writes (feed.line): each outcome once, in order, each
number the sum of its parts. Any other that holds "Feed of" is counted as one that could not be read, never as 0."""
from __future__ import annotations

import argparse
import collections
import datetime
import re
import sys

KINDS = ("change", "review", "request", "comment", "push", "status", "suite", "run")
OUTCOMES = ("same", "asked", "later", "behind", "untold", "different")
PLACES = ("change", "changes", "request", "requests", "comments", "labels", "commits", "statuses", "checks", "jobs", "runs", "tip", "merged", "other")
WORK = PLACES[:4]                # of a change or a request, or a list of them
SAW = ("merged", "sent back", "new version", "released", "branch renamed", "record edited", "record deleted", "from a fork", "request deleted", "labels", "old", "after a quiet day")
FOLD = 1                         # feed.FOLD of the version whose lines these are: raised with it, and lines from before are left out with --since
WHEN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?")
BEFORE = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.[0-9]{1,6})?(?:Z|\+00:00)? (?:[0-9]{4}/[0-9]{2}/[0-9]{2}/[A-Za-z0-9_.$\[\]-]{1,200} )?(?=Feed of )")
OF_ROWS = " of told rows"        # after `same`, from 0.160.16 (feed.OF_ROWS). A line without it counted another way: whole answers, or (" of rows", 0.160.14) a merge twice
COUNT = 3                        # feed.COUNT of the version whose `same` these are: raised with it, and with what stands after `same`
WRONG_SAID = 30                  # names of what was different, at most, in one line (feed.WRONG_SAID)
NUMBER = r"(?:0|[1-9][0-9]{0,8})"
COUNTED = rf"({NUMBER})(?: \(([a-z ]+ [0-9]+(?:, [a-z ]+ [0-9]+)*)\))?"
LINE = re.compile(rf"Feed of ([1-9][0-9]{{0,17}}), (whole|part): told {COUNTED}, rows ({NUMBER}), missed ([01]); " + ", ".join(f"{name} {COUNTED}" + (f"(?:{OF_ROWS}| of rows)?" if name == "same" else "") for name in OUTCOMES).replace(f"behind {COUNTED}, ", f"(?:(behind) {COUNTED}, )?")
                  + rf"; better ({NUMBER})(?:; behind ([1-9][0-9]{{0,8}}(?:, [1-9][0-9]{{0,8}})*))?(?:; different ([a-z]+ [1-9][0-9]{{0,17}}(?:, [a-z]+ [1-9][0-9]{{0,17}})*))?(?:; saw ([a-z0-9, ]+))?\.( It could not be taken out, and is folded again\.)?")
FAILED = re.compile(r"Feed of [1-9][0-9]{0,17}: could not be compared \([A-Za-z_][A-Za-z0-9_]{0,99}\)\.")


def pairs(text: str | None, known: tuple, of: str | None = None) -> dict | None:
    """{word: number} of "word 3, other word 1", or None when it is not that: words known here, each once, none of them 0,
    and together `of` when that is given."""
    out = {}
    for one in text.split(", ") if text else ():
        word, _, n = one.rpartition(" ")
        if word not in known or word in out or not re.fullmatch(r"[1-9][0-9]{0,8}", n):
            return None
        out[word] = int(n)
    return out if of is None or sum(out.values()) == int(of) else None


def read(line: str) -> dict | None:
    """What the floor wrote, without the date before it; None when it is not exactly that. `old`: one of before 0.160.0."""
    found = LINE.fullmatch(line)
    if found is None:
        return None
    number, whole, *told, rows, missed = found.groups()[:6]
    *rest, better, late, wrong, saw, again = found.groups()[6:]
    old = rest[6] is None                                # (`behind` is not there)
    counts = {name: rest[2 * k + (k >= 3):][:2] for k, name in enumerate(OUTCOMES)}
    told, saw, by = pairs(told[1], KINDS, told[0]), pairs(saw, SAW), {name: pairs(parts, PLACES, n) for name, (n, parts) in counts.items() if n is not None}
    late = [int(n) for n in late.split(", ")] if late else []
    which = [(place, int(n)) for place, n in (one.split(" ") for one in wrong.split(", "))] if wrong else []
    if told is None or saw is None or None in by.values() or old and (saw or late) or late != sorted(set(late)) or by.get("behind") and not late \
            or which != sorted(set(which)) or len(which) > WRONG_SAID or not {place for place, _ in which} <= set(by.get("different") or {}) \
            or late and not any(by[name] for name in ("behind", "untold", "different")):      # (an answer counts once, by the worst in it: what was behind may be counted in a later one)
        return None
    things = f"{OF_ROWS}, asked " in line
    if old and (things or " of rows, asked " in line):   # (none was ever written so)
        return None
    return {"things": things, "project": number, "whole": whole == "whole", "told": told, "rows": int(rows), "missed": int(missed), "by": {name: {"all": sum(of.values()), **of} for name, of in by.items()},
            "better": int(better), "saw": saw, "again": bool(again), "old": old, "late": late, "which": wrong or ""}


def dated(line: str) -> tuple[str, str]:
    """(when, what the floor wrote) of a line as `aws logs tail` writes it; ("", "") when it is not one."""
    found = BEFORE.match(line)
    try:
        return (found.group(1), line[found.end():]) if found and datetime.datetime.fromisoformat(found.group(1)) else ("", "")
    except ValueError:
        return "", ""


def total(lines, since: str = "", until: str = "", project: str = "") -> dict:
    out = {"lines": 0, "whole": 0, "with deliveries": 0, "missed": 0, "better": 0, "folded again": 0, "failed": 0, "not read": 0, "twice": 0, "old": 0, "same before": 0, "first": None, "last": None,
           "projects": set(), "late": {}, "which": {}, "each": [], "told": collections.Counter(), "by": {name: collections.Counter() for name in OUTCOMES}, "saw": collections.Counter()}
    before = set()
    for line in lines:
        line = line.rstrip("\r\n")
        if "Feed of" not in line:
            continue
        when, said = dated(line)
        if not when:                                     # with or without dates asked for: it cannot be told when it was, or what stands before it
            out["not read"] += 1
            continue
        if since and when < since or until and when >= until:
            continue
        of = re.match(r"Feed of ([1-9][0-9]{0,17})[,:]", said)
        if project and of and of.group(1) != project:    # (one that does not say whose it is stays, as one that could not be read)
            continue
        if (when, said) in before:
            out["twice"] += 1
            continue
        before.add((when, said))
        one = read(said)
        if one is None:
            out["failed" if FAILED.fullmatch(said) else "not read"] += 1
            continue
        if one["old"]:
            out["old"] += 1
            continue
        out["lines"] += 1
        out["whole"] += one["whole"]
        out["with deliveries"] += bool(one["told"])
        out["missed"] += one["missed"]
        out["better"] += one["better"]
        out["folded again"] += one["again"]
        out["projects"].add(one["project"])
        out["told"].update(one["told"])
        out["saw"].update(one["saw"])
        out["each"].append((one["project"], when, one["by"]["different"]["all"], one["better"], one["missed"], one["told"], one["saw"].get("old", 0)))
        out["which"][one["project"], when] = one["which"]
        for n in one["late"]:
            out["late"].setdefault((one["project"], n), []).append(when)
        for name, found in one["by"].items():
            if name == "same" and not one["things"]:
                out["same before"] += bool(found["all"])
            else:
                out["by"][name].update(found)
        out["first"], out["last"] = min(out["first"] or when, when), max(out["last"] or when, when)
    return out


def repeats(found: dict) -> list[tuple]:
    """[(project, number, first, last)] of what was `behind` in two readings more than a minute apart: GitHub's lag is
    seconds, so each needs a cause as a `different` does."""
    far = lambda whens: (datetime.datetime.fromisoformat(max(whens)) - datetime.datetime.fromisoformat(min(whens))).total_seconds() > 60      # noqa: E731
    return [(*of, min(whens), max(whens)) for of, whens in sorted(found["late"].items(), key=lambda one: (int(one[0][0]), one[0][1])) if far(whens)]


def followed(found: dict) -> list[tuple]:
    """[(a line, the next one or None)] for every line that said `different` or `better`: `next` is that project's next that told of a
    delivery, by its date. For whoever judges whether a delivery was only late (docs/SERVERLESS.md). It is no cause by itself: the next
    is as clean after a fault of the fold, for each reading takes out what it has compared."""
    lines = sorted(found["each"], key=lambda one: (int(one[0]), one[1]))
    return [(one, next((other for other in lines[at + 1:] if other[0] == one[0] and other[1] > one[1] and other[5]), None)) for at, one in enumerate(lines) if one[2] or one[3]]


def words(found: dict) -> str:
    says = lambda one: f"{one[1]} different {one[2]}, better {one[3]}, missed {one[4]}, told " + (", ".join(f"{kind} {one[5][kind]}" for kind in KINDS if kind in one[5]) or "0") + (f", old {one[6]}" if one[6] else "")      # noqa: E731
    out = [f"{found['lines']} lines ({found['whole']} whole, {found['with deliveries']} with deliveries), {len(found['projects'])} projects, {found['first'] or 'no date'} to {found['last'] or 'no date'}",
           f"deliveries compared: {sum(found['told'].values())}", *(f"  {kind}: {found['told'][kind]}" for kind in KINDS), "outcomes, in answers (but `same`, which counts each change and request once):"]
    out += [f"  {name}: {by['all']}" + (f" ({', '.join(f'{place} {by[place]}' for place in PLACES if by[place])})" if by["all"] else "") for name, by in found["by"].items()]
    out += [f"better: {found['better']}", f"missed: {found['missed']}", f"folded again: {found['folded again']}", f"could not be compared: {found['failed']}", f"lines that could not be read: {found['not read']}",
            f"behind in two readings more than a minute apart: {len(repeats(found))}", *(f"  number {n} of project {project}: {first} to {last}" for project, n, first, last in repeats(found)),
            f"lines with `different` or `better`: {len(followed(found))}", *(f"  project {one[0]}: {says(one)}; next: {says(after) if after else 'none yet'}" for one, after in followed(found)),
            "what was different, by GitHub's numbers:", *(f"  project {project}: {when} {which}" for (project, when), which in sorted(found["which"].items()) if which),
            f"lines given twice, counted once: {found['twice']}", f"lines of before 0.160.0, left out: {found['old']} (they count another way: what is `behind` was `different`, and less was found)",
            f"lines of before 0.160.16 whose `same` is left out: {found['same before']} (it counted whole answers, or a merge twice; all else in them is counted)",
            "seen:", *(f"  {word}: {found['saw'][word]}" for word in SAW),
            "not in these lines: a project renamed, made private, or taken away and put back; and a delivery sent again within a day (GitHub gives it the same number, and it is dropped before the feed: the receiver's log says so)"]
    return "\n".join(out)


def same_day(found: dict) -> int:
    """How many lines with `better` came within a day after another of the same project."""
    whens = {}
    for (project, when, *_), _ in (one for one in followed(found) if one[0][3]):
        whens.setdefault(project, []).append(datetime.datetime.fromisoformat(when))
    return sum(after - before < datetime.timedelta(days=1) for of in whens.values() for before, after in zip(of, of[1:]))


def proof(found: dict) -> str:
    """What FACTORY_FEED_PROOF is given (feed.short_of). `doubts`: what needs a cause written down and read, each `different`,
    each line with `missed`, each that could not be compared or read, and each number `behind` in two readings a minute apart. Whoever has read the causes writes as many after
    `explained`: this says 0, and never anything else. `better` is said as counted, with how many lines had any (`betterlines`) and
    how many of those within a day of another of the same project (`sameday`); `late` is the same: 0 here. `same`: the changes and requests a delivery would have shown rightly before GitHub was asked, with the tips and the like that were right, and `samework`, the changes and requests alone:
    with none, nothing was shown wrong, and nothing would have been shown sooner."""
    same = found["by"]["same"]
    doubts = found["by"]["different"]["all"] + found["missed"] + found["failed"] + found["not read"] + len(repeats(found))
    hours = 0
    if found["first"]:
        hours = int((datetime.datetime.fromisoformat(found["last"]) - datetime.datetime.fromisoformat(found["first"])).total_seconds() // 3600)
    return " ".join([f"fold={FOLD}", f"count={COUNT}", f"lines={found['lines']}", f"whole={found['whole']}", f"hours={hours}", f"same={same['all']}", f"samework={sum(same[place] for place in WORK)}", f"better={found['better']}", "late=0", f"betterlines={sum(bool(one[3]) for one in found['each'])}", f"sameday={same_day(found)}", f"doubts={doubts}", "explained=0", *(f"{kind}={found['told'][kind]}" for kind in KINDS)])


# THE RECEIVER'S LINES, when its log is given too: those that say why a `missed` was written (feed.leave), and no others.
CAUSES = ("kept, begun afresh", "past the minute's share", "past the hour's share", "full")
CAUSE = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.[0-9]{1,6})?(?:Z|\+00:00)? (?:[0-9]{4}/[0-9]{2}/[0-9]{2}/[A-Za-z0-9_.$\[\]-]{1,200} )?"
                   rf"(feed: (?:{'|'.join(KINDS)}): (?:{'|'.join(CAUSES)})(?: \([0-9]{{1,4}} rows, [0-9]{{1,4}} numbers\))?(?: [0-9a-f]{{8}}(?:-[0-9a-f]{{4}}){{3}}-[0-9a-f]{{12}})?)")
BEFORE_IT = datetime.timedelta(seconds=60)      # a reading takes what had come when it began, and writes its line when it is done


def missed(lines, since: str = "", until: str = "", only: str = "") -> list[tuple]:
    """[(project, when, [the receiver's lines that may be its cause])] for every line of the floor with `missed`: those of the causes since
    a minute before that project's line before it. The receiver names no project, so it is a person who says which of them it was."""
    found, causes = set(), set()
    for line in (line.rstrip("\r\n") for line in lines):
        said, cause = dated(line), CAUSE.fullmatch(line)
        one = read(said[1]) if said[0] else None
        try:
            if one is not None and not one["old"]:
                found.add((one["project"], datetime.datetime.fromisoformat(said[0]), one["missed"]))
            elif cause:
                causes.add((datetime.datetime.fromisoformat(cause.group(1)), cause.group(2)))
        except ValueError:                               # a day there is not
            continue
    out = []
    for project, when, was in sorted(found, key=lambda one: (int(one[0]), one[1])):
        if was and only in ("", project) and not (since and when.isoformat() < since or until and when.isoformat() >= until):
            last = max((other for of, other, _ in found if of == project and other < when), default=None)
            out.append((project, when.isoformat(), [f"{at.isoformat()} {words_}" for at, words_ in sorted(causes) if at <= when and (last is None or at >= last - BEFORE_IT)]))
    return out


def why(found: list[tuple]) -> str:
    out = ["what may explain each `missed`, from the receiver's log where it was given (it names no project: find the delivery by its id in the App's list before you write it down):"]
    for project, when, causes in found:
        out.append(f"  project {project}: {when}" + ("" if causes else ": nothing"))
        out += [f"    {cause}" for cause in causes]
    return "\n".join(out)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Add up the floor's \"Feed of\" log lines. Read only; it asks nobody anything.")
    parser.add_argument("file", nargs="?", help="log lines; left out, what is piped in")
    for name in ("--since", "--until"):
        parser.add_argument(name, default="", metavar="2026-01-31T09:00", help="only lines dated " + ("from" if name == "--since" else "before") + " then (UTC, as the log writes it)")
    parser.add_argument("--project", default="", metavar="NUMBER", help="only this project's lines, by GitHub's number for it")
    args = parser.parse_args(argv)
    if args.project and not re.fullmatch(r"[1-9][0-9]{0,17}", args.project):
        parser.error("a project is given by its number, as in the lines")
    for given in (args.since, args.until):
        if given and not WHEN.fullmatch(given):
            parser.error("a time is written 2026-01-31T09:00")
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(errors="replace")
    if args.file:
        with open(args.file, encoding="utf-8", errors="replace") as lines:
            given = list(lines)
    else:
        given = list(sys.stdin)
    found, gaps = total(given, args.since, args.until, args.project), missed(given, args.since, args.until, args.project)
    print(words(found))
    if gaps:
        print(why(gaps))
    print("\nFor FACTORY_FEED_PROOF, once somebody has read a cause for each of the `doubts` and written how many after `explained` (and after `late`, how much of `better` was proved to be a late delivery):\n" + proof(found))
    return 0


if __name__ == "__main__":
    sys.exit(main())
