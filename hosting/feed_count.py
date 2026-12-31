#!/usr/bin/env python3
"""Add up the floor's "Feed of" lines (docs/SERVERLESS.md, "The feed"): read only, from a file or from what is piped in.

    aws logs tail /aws/lambda/factory-floor-NAME --since 7d --format short --filter-pattern '"Feed of"' | python3 hosting/feed_count.py

It asks nobody anything. It prints numbers, dates and its own fixed words: whatever else a line holds is left out, and
only how many such lines there were is said."""
from __future__ import annotations

import argparse
import collections
import datetime
import re
import sys

KINDS = ("change", "review", "request", "comment", "push", "status", "suite", "run")
OUTCOMES = ("same", "asked", "later", "behind", "untold", "different")
PLACES = ("change", "changes", "request", "requests", "comments", "labels", "commits", "statuses", "checks", "jobs", "runs", "tip", "merged", "other")
SAW = ("merged", "sent back", "new version", "released", "branch renamed", "record edited", "record deleted", "from a fork", "request deleted", "labels", "old", "after a quiet day")
WHEN = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d)?")
FOLD = 1                         # feed.FOLD of the version whose lines these are: raised with it, and lines from before are left out with --since
COUNTED = r"(\d+)(?: \(([a-z0-9, ]+)\))?"
LINE = re.compile(rf"Feed of (\d+), (whole|part): told {COUNTED}, rows (\d+), missed ([01]); (.+?); better (\d+)(?:; saw ([a-z0-9, ]+))?\.( It could not be taken out, and is folded again\.)?\s*")
FAILED = re.compile(r"Feed of \d+: could not be compared")


def pairs(text: str | None, known: tuple) -> dict | None:
    """{word: number} of "word 3, other word 1", or None when it is not that, in words known here."""
    out = {}
    for one in text.split(", ") if text else ():
        word, _, n = one.rpartition(" ")
        if word not in known or not n.isdigit():
            return None
        out[word] = out.get(word, 0) + int(n)
    return out


def read(line: str) -> dict | None:
    """One "Feed of" line, or None when it is not exactly one."""
    start = line.find("Feed of ")
    found = LINE.fullmatch(line, start) if start >= 0 else None
    if found is None:
        return None
    number, whole, _, told, rows, missed, outcomes, better, saw, again = found.groups()
    told, saw, by = pairs(told, KINDS), pairs(saw, SAW), {}
    for one in re.finditer(rf"([a-z]+) {COUNTED}(?:, |$)", outcomes):
        if one.group(1) not in OUTCOMES or pairs(one.group(3), PLACES) is None:
            return None
        by[one.group(1)] = {"all": int(one.group(2)), **pairs(one.group(3), PLACES)}
    return None if told is None or saw is None or not by else {"project": number, "whole": whole == "whole", "told": told, "rows": int(rows), "missed": int(missed), "by": by, "better": int(better), "saw": saw, "again": bool(again)}


def total(lines, since: str = "", until: str = "") -> dict:
    out = {"lines": 0, "whole": 0, "with deliveries": 0, "missed": 0, "better": 0, "folded again": 0, "failed": 0, "not read": 0, "first": None, "last": None,
           "projects": set(), "told": collections.Counter(), "by": {name: collections.Counter() for name in OUTCOMES}, "saw": collections.Counter()}
    for line in lines:
        when = WHEN.search(line)
        when = when.group() if when else ""
        if (since or until) and (not when or since and when < since or until and when >= until):
            continue
        one = read(line.rstrip("\n"))
        if one is None:
            out["failed" if FAILED.search(line) else "not read"] += bool(FAILED.search(line)) or "Feed of" in line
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
        for name, found in one["by"].items():
            out["by"][name].update(found)
        if when:
            out["first"], out["last"] = min(out["first"] or when, when), max(out["last"] or when, when)
    return out


def words(found: dict) -> str:
    out = [f"{found['lines']} lines ({found['whole']} whole, {found['with deliveries']} with deliveries), {len(found['projects'])} projects, {found['first'] or 'no date'} to {found['last'] or 'no date'}",
           f"deliveries compared: {sum(found['told'].values())}", *(f"  {kind}: {found['told'][kind]}" for kind in KINDS), "outcomes, in answers:"]
    out += [f"  {name}: {by['all']}" + (f" ({', '.join(f'{place} {by[place]}' for place in PLACES if by[place])})" if by["all"] else "") for name, by in found["by"].items()]
    out += [f"better: {found['better']}", f"missed: {found['missed']}", f"folded again: {found['folded again']}", f"could not be compared: {found['failed']}", f"lines that could not be read: {found['not read']}",
            "seen:", *(f"  {word}: {found['saw'][word]}" for word in SAW),
            "not in these lines: a project renamed, made private, or taken away and put back; and a delivery sent again within a day (GitHub gives it the same number, and it is dropped before the feed: the receiver's log says so)"]
    return "\n".join(out)


def proof(found: dict) -> str:
    """What FACTORY_FEED_PROOF is given (feed.short_of)."""
    hours = 0
    if found["first"]:
        hours = int((datetime.datetime.fromisoformat(found["last"]) - datetime.datetime.fromisoformat(found["first"])).total_seconds() // 3600)
    return " ".join([f"fold={FOLD}", f"lines={found['lines']}", f"whole={found['whole']}", f"hours={hours}", f"better={found['better']}", *(f"{kind}={found['told'][kind]}" for kind in KINDS)])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Add up the floor's \"Feed of\" log lines. Read only; it asks nobody anything.")
    parser.add_argument("file", nargs="?", help="log lines; left out, what is piped in")
    for name in ("--since", "--until"):
        parser.add_argument(name, default="", metavar="2026-01-31T09:00", help="only lines dated " + ("from" if name == "--since" else "before") + " then (UTC, as the log writes it)")
    args = parser.parse_args(argv)
    for given in (args.since, args.until):
        if given and not WHEN.fullmatch(given):
            parser.error("a time is written 2026-01-31T09:00")
    if args.file:
        with open(args.file, encoding="utf-8", errors="replace") as lines:
            found = total(lines, args.since, args.until)
    else:
        found = total(sys.stdin, args.since, args.until)
    print(words(found))
    print("\nFor FACTORY_FEED_PROOF, once a person has read what each difference came of:\n" + proof(found))
    return 0


if __name__ == "__main__":
    sys.exit(main())
