#!/usr/bin/env python3
"""Merging by itself (docs/MERGING.md): asks GitHub to merge a reviewed pull request by itself, once its required checks
pass, as the factory file's `merge_by_itself` says.

    everything   every change whose review has passed
    ordinary     a change the gate judges ordinary (code); never a high-risk one, which waits for a person to merge
    nothing      none (the default): every change is merged by a person, as before

It never merges, never approves and never bypasses anything. It only asks GitHub's own auto-merge, once for a head
commit, and GitHub then merges only when every check the default branch requires has passed on that commit. So it asks
for nothing where the gate's own status (review_gate.CONTEXT) is not a required check (lesson_check.gate_required):
there an auto-merge would not wait for any review.

It asks with the builder's token (FACTORY_BUILDER_TOKEN) or the builder's pass, never with the workflow's own token: a
merge made with the workflow's token starts no workflow, so the release that follows a merge would not run. Everything
else (reading, the one comment) is the workflow's own token.

For one pull request it asks only when all of these hold, each read now:
  - the setting allows it for this change's level of risk, as the gate judges it (review_gate.evaluate_one);
  - the gate's decision for the head commit is a pass, and the head is still that commit when asked (and GitHub is
    told to expect that commit: `expectedHeadOid`);
  - it is open, not a draft, into the default branch, from a branch of this repository (never a fork), by an author
    who can write to it;
  - it is not set to merge by itself already.
With `ordinary`, a head that is new since it was asked for is taken off auto-merge (once a new head is judged high risk,
or before it is judged), so that a pass of a later, riskier version cannot merge it by itself.

    python3 -m factory.merger --pr 12
    python3 -m factory.merger --from-event        # started by workflow_run: the pull request the finished run was for
    python3 -m factory.merger --sweep [--limit N]
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import urllib.error

from . import config, from_run, lesson_check, review_gate, reviewer, risk

LIMIT = 20                       # pull requests looked at by one sweep, at most
MARK = "<!-- factory-merger {word} sha={sha} -->"
MARKED = re.compile(r"<!-- factory-merger (asked|waiting|refused|unset) sha=([0-9a-f]{40}) -->")
DISABLE = """mutation($id: ID!) { disablePullRequestAutoMerge(input: {pullRequestId: $id}) { pullRequest { number } } }"""
ENABLE = """mutation($id: ID!, $method: PullRequestMergeMethod!, $head: GitObjectID!) {
  enablePullRequestAutoMerge(input: {pullRequestId: $id, mergeMethod: $method, expectedHeadOid: $head}) { pullRequest { number } } }"""
SAID = {
    "asked": "**This will merge by itself** once every required check passes on this version ({short}), as `merge_by_itself: {setting}` in "
             "factory.yml says. A new version takes its place and is judged again.",
    "waiting": "**This waits for a person to merge it.** Its review has passed, but it is a high-risk change ({areas}), and "
               "`merge_by_itself: ordinary` merges only ordinary changes by themselves.",
    "refused": "**This was not set to merge by itself.** GitHub would not switch on auto-merge for it, so a person merges it. GitHub said:\n> {said}",
    "unset": "**No longer set to merge by itself.** A new version ({short}) came after it was set, and `merge_by_itself: ordinary` merges only "
             "a version judged ordinary; it is asked again once this one is.",
}


ACCOUNT = "github-actions[bot]"  # the workflow's own account, which writes this tool's comments


class Merger:
    def __init__(self, gh, asker):
        self.gh, self.asker, self.cfg, self.default, self.setting = gh, asker, None, None, "nothing"

    def marks(self, number: int) -> list[tuple[str, str]]:
        """This tool's own marks on the pull request, oldest first: (word, sha). Only comments of the workflow account."""
        out = []
        for c in self.gh.pages(f"issues/{number}/comments", 1000):
            user = c.get("user") or {}
            if user.get("login") != ACCOUNT or user.get("type") != "Bot":
                continue
            found = MARKED.match(c.get("body") or "")
            if found:
                out.append((found.group(1), found.group(2)))
        return out

    def say(self, number: int, word: str, sha: str, **fill) -> None:
        body = MARK.format(word=word, sha=sha) + "\n" + SAID[word].format(short=sha[:7], setting=self.setting, **fill) + "\n"
        self.gh._request("POST", f"issues/{number}/comments", {"body": body})

    def one(self, number: int) -> str:
        """Looks at one pull request and does at most one thing. -> what it did, in one line."""
        pr = self.gh.get(f"pulls/{number}")
        head = str(((pr.get("head") or {}).get("sha")) or "").lower()
        base_repo, head_repo = ((pr.get("base") or {}).get("repo") or {}), ((pr.get("head") or {}).get("repo") or {})
        if self.cfg is None:                     # the factory file on the default branch, read once a run
            self.default = base_repo.get("default_branch") or "main"
            try:
                self.cfg = review_gate.load_config(self.gh, self.default)
            except config.ConfigError as e:
                return f"#{number}: the factory file cannot be used ({e}): nothing asked"
            self.setting = config.merge_by_itself(self.cfg)
        if self.setting == "nothing":
            return f"#{number}: merge_by_itself is nothing (or not set): nothing is asked"
        if pr.get("state") != "open" or pr.get("draft"):
            return f"#{number}: not open, or a draft: nothing asked"
        if (pr.get("base") or {}).get("ref") != self.default:
            return f"#{number}: not into {self.default}: nothing asked"
        if type(head_repo.get("id")) is not int or head_repo.get("id") != base_repo.get("id"):
            return f"#{number}: from a fork: nothing asked"
        if not re.fullmatch(r"[0-9a-f]{40}", head):
            return f"#{number}: its head commit cannot be read: nothing asked"
        author = ((pr.get("user") or {}).get("login")) or ""
        if not reviewer.can_write(self.gh, author):
            return f"#{number}: its author cannot write to the repository: nothing asked"
        marks = self.marks(number)
        asked = [sha for word, sha in marks if word == "asked"]
        armed = pr.get("auto_merge") is not None
        if armed and asked and asked[-1] != head and self.setting == "ordinary" and ("unset", head) not in marks:
            # set for an earlier version: off, until this one is judged ordinary
            self.asker.graphql(DISABLE, {"id": pr.get("node_id") or ""})
            self.say(number, "unset", head)
            return f"#{number}: a new version since it was set to merge by itself: taken off auto-merge"
        if armed:
            return f"#{number}: set to merge by itself already"
        if not lesson_check.gate_required(self.gh, self.default):
            return (f"#{number}: the review gate's status ({review_gate.CONTEXT}) is not a required check on {self.default}, so an "
                    "auto-merge would not wait for its review: nothing asked")
        decided = review_gate.evaluate_one(self.gh, pr, self.cfg)
        if decided.get("head_sha", "").lower() != head or decided.get("state") != "success":
            return f"#{number}: its review has not passed on this version: nothing asked"
        level = (decided.get("tier") or {}).get("review")
        if self.setting == "ordinary" and level == risk.HIGH:
            if ("waiting", head) not in marks:
                self.say(number, "waiting", head, areas=", ".join((decided.get("tier") or {}).get("areas") or []) or "high risk")
            return f"#{number}: high risk, and merge_by_itself is ordinary: waits for a person to merge it"
        if ("asked", head) in marks or ("refused", head) in marks:
            return f"#{number}: asked once for this version already"
        latest = self.gh.get(f"pulls/{number}")
        if str(((latest.get("head") or {}).get("sha")) or "").lower() != head:
            return f"#{number}: a new version came while it was looked at: nothing asked"
        method = lesson_check.MERGE_METHOD.get(self.cfg.get("merge") or "commit", "MERGE")
        try:
            answer = self.asker.graphql(ENABLE, {"id": pr.get("node_id") or "", "method": method, "head": head})
        except (urllib.error.URLError, OSError, ValueError) as e:
            answer = {"errors": [f"GitHub could not be asked ({type(e).__name__})"]}
        errors = (answer or {}).get("errors") if isinstance(answer, dict) else ["no answer"]
        if errors or not (((answer or {}).get("data") or {}).get("enablePullRequestAutoMerge") or {}).get("pullRequest"):
            said = "; ".join(str((e or {}).get("message") if isinstance(e, dict) else e) for e in (errors or ["no answer"]))[:300]
            self.say(number, "refused", head, said=" ".join(said.split()).replace("@", "@​") or "no reason given")
            return f"#{number}: GitHub would not switch on auto-merge: a person merges it"
        self.say(number, "asked", head)
        return f"#{number}: set to merge by itself once its required checks pass"


def main(argv: list[str] | None = None, env=None, gh=None, asker=None) -> int:
    env = os.environ if env is None else env
    parser = argparse.ArgumentParser(description="Asks GitHub to merge a reviewed pull request by itself, as merge_by_itself says.")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--pr", type=int)
    which.add_argument("--from-event", action="store_true")
    which.add_argument("--sweep", action="store_true")
    parser.add_argument("--limit", type=int, default=LIMIT)
    args = parser.parse_args(argv)
    gh = gh or review_gate.GitHub(env["GITHUB_REPOSITORY"], env["GITHUB_TOKEN"])
    token = env.get("FACTORY_BUILDER_TOKEN") or ""
    if asker is None:
        if not token:
            print("No builder token or pass: merging by itself is asked with the builder's account, never the workflow's own token. Nothing asked.")
            return 0
        asker = review_gate.GitHub(env["GITHUB_REPOSITORY"], token)
    merger = Merger(gh, asker)
    if args.pr is not None:
        numbers = [args.pr]
    elif args.from_event:
        seen = from_run.what_ran(from_run.read_event(env))
        numbers = [p["number"] for p in from_run.pulls(gh, seen)] if seen else []
    else:
        numbers = [p["number"] for p in gh.pages("pulls?state=open", args.limit)][:args.limit]
    for number in numbers:
        print(merger.one(number))
    if not numbers:
        print("No pull request to look at.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
