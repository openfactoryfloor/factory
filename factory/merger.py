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
A pull request it set never stays set unless it would set it now, for that head (class Merger): a new version, a
finding, the setting lowered, the gate no longer required, all take it off auto-merge, confirmed, on the next run.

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
MARK = "<!-- factory-merger {word} sha={sha}{by} -->"
MARKED = re.compile(r"<!-- factory-merger (asked|waiting|refused|unset) sha=([0-9a-f]{40})(?: by=([A-Za-z0-9][A-Za-z0-9_.\[\]-]{0,60}))? -->")
DISABLE = """mutation($id: ID!) { disablePullRequestAutoMerge(input: {pullRequestId: $id}) { pullRequest { number } } }"""
ENABLE = """mutation($id: ID!, $method: PullRequestMergeMethod!, $head: GitObjectID!) {
  enablePullRequestAutoMerge(input: {pullRequestId: $id, mergeMethod: $method, expectedHeadOid: $head}) { pullRequest { number } } }"""
SAID = {
    "asked": "**This will merge by itself** once every required check passes on this version ({short}), as `merge_by_itself: {setting}` in "
             "factory.yml says. A new version is judged again before it may merge by itself.",
    "waiting": "**This waits for a person to merge it.** Its review has passed, but it is a high-risk change ({areas}), and "
               "`merge_by_itself: ordinary` merges only ordinary changes by themselves.",
    "refused": "**This was not set to merge by itself.** GitHub would not switch on auto-merge for it, so a person merges it. GitHub said:\n> {said}",
    "unset": "**No longer set to merge by itself**, at {short}: {why}. It is asked again only once it may merge by itself.",
}
VIEWER = "query { viewer { login } }"
ACCOUNT = "github-actions[bot]"  # the workflow's own account, which writes this tool's comments


class Merger:
    """THE RULE, on every run and for every pull request looked at: a pull request this tool set to merge by itself (its
    auto-merge enabled by the builder's account) never stays so unless the setting and the gate would set it now, for
    this head commit. Anything that cannot be confirmed fails towards not set: an unknown account, an answer that cannot
    be read, a disarm GitHub does not confirm (the run then fails, so the next one tries again, and no mark is left)."""

    def __init__(self, gh, asker):
        self.gh, self.asker, self.cfg, self.default, self.setting = gh, asker, None, None, "nothing"
        self.failed = False
        self._login = None

    def builder_login(self) -> str | None:
        """The builder's account, as GitHub names it to its own token (None: not known, so nothing is armed)."""
        if self._login is None:
            try:
                answer = self.asker.graphql(VIEWER, {})
                login = (((answer or {}).get("data") or {}).get("viewer") or {}).get("login")
            except (urllib.error.URLError, OSError, ValueError):
                login = None
            self._login = login if isinstance(login, str) and login else ""
        return self._login or None

    def marks(self, number: int) -> list[tuple[str, str]]:
        """This tool's own marks on the pull request, oldest first: (word, sha). Only comments of the workflow account
        count: no person can write as it, and a workflow that could is one somebody who can write put on the default
        branch. A mark can only ever make this tool take a pull request off auto-merge, never keep or set one it would
        not set now, so a mark written by anybody else could do no more than that. The account each `asked` was made
        with is kept too (self.armers)."""
        out, self.armers = [], set()
        for c in self.gh.pages(f"issues/{number}/comments", 1000):
            user = c.get("user") or {}
            if user.get("login") != ACCOUNT or user.get("type") != "Bot":
                continue
            found = MARKED.match(c.get("body") or "")
            if found:
                out.append((found.group(1), found.group(2)))
                if found.group(1) == "asked" and found.group(3):
                    self.armers.add(found.group(3))
        return out

    def say(self, number: int, word: str, sha: str, by: str = "", **fill) -> None:
        body = MARK.format(word=word, sha=sha, by=f" by={by}" if by else "") + "\n" + SAID[word].format(short=sha[:7], setting=self.setting, **fill) + "\n"
        self.gh._request("POST", f"issues/{number}/comments", {"body": body})

    def should(self, pr: dict, head: str) -> tuple[bool, str, dict | None]:
        """Would the setting and the gate set this pull request to merge by itself now, at `head`? (yes, why not, the
        gate's decision when it was asked)."""
        base_repo, head_repo = ((pr.get("base") or {}).get("repo") or {}), ((pr.get("head") or {}).get("repo") or {})
        if self.setting == "nothing":
            return False, "merge_by_itself is nothing (or not set)", None
        if pr.get("state") != "open" or pr.get("draft"):
            return False, "it is not open, or it is a draft", None
        if (pr.get("base") or {}).get("ref") != self.default:
            return False, f"it is not into {self.default}", None
        if type(head_repo.get("id")) is not int or head_repo.get("id") != base_repo.get("id"):
            return False, "it is from a fork", None
        if not re.fullmatch(r"[0-9a-f]{40}", head):
            return False, "its head commit cannot be read", None
        if not reviewer.can_write(self.gh, ((pr.get("user") or {}).get("login")) or ""):
            return False, "its author cannot write to the repository", None
        if not lesson_check.gate_required(self.gh, self.default):
            return False, (f"the review gate's status ({review_gate.CONTEXT}) is not a required check on {self.default}, so an "
                           "auto-merge would not wait for its review"), None
        decided = review_gate.evaluate_one(self.gh, pr, self.cfg)
        if str(decided.get("head_sha") or "").lower() != head or decided.get("state") != "success":
            return False, "its review has not passed on this version", decided
        if self.setting == "ordinary" and (decided.get("tier") or {}).get("review") == risk.HIGH:
            return False, "it is a high-risk change, and merge_by_itself is ordinary", decided
        return True, "", decided

    def disarm(self, number: int, pr: dict, head: str, why: str) -> str:
        """Off auto-merge, confirmed by GitHub's answer and by reading the pull request again; marked only then."""
        try:
            answer = self.asker.graphql(DISABLE, {"id": pr.get("node_id") or ""})
        except (urllib.error.URLError, OSError, ValueError):
            answer = None
        done = isinstance(answer, dict) and not answer.get("errors") and \
            bool(((answer.get("data") or {}).get("disablePullRequestAutoMerge") or {}).get("pullRequest"))
        if done:
            try:
                done = self.gh.get(f"pulls/{number}").get("auto_merge") is None
            except (urllib.error.URLError, OSError, ValueError):
                done = False
        if not done:
            self.failed = True                   # no mark: the next run tries again
            return f"#{number}: COULD NOT take it off auto-merge ({why}): the run fails, and the next one tries again"
        try:
            self.say(number, "unset", head, why=why)
        except (urllib.error.URLError, OSError, ValueError):
            return f"#{number}: taken off auto-merge ({why}); its note could not be written"     # off all the same
        return f"#{number}: taken off auto-merge ({why})"

    def one(self, number: int) -> str:
        """Looks at one pull request: keeps, sets or takes off its auto-merge, as the rule above says. -> one line."""
        pr = self.gh.get(f"pulls/{number}")
        head = str(((pr.get("head") or {}).get("sha")) or "").lower()
        base_repo = ((pr.get("base") or {}).get("repo") or {})
        if self.cfg is None:                     # the factory file on the default branch, read once a run
            self.default = base_repo.get("default_branch") or "main"
            try:
                self.cfg = review_gate.load_config(self.gh, self.default)
                self.setting = config.merge_by_itself(self.cfg)
            except config.ConfigError as e:
                self.cfg, self.setting = {}, "nothing"                  # a file that cannot be used: as `nothing` ({e})
        login = self.builder_login()
        armed = pr.get("auto_merge") is not None
        by = (((pr.get("auto_merge") or {}).get("enabled_by") or {}).get("login")) or ""
        self.armers = set()
        marks = self.marks(number) if armed or self.setting != "nothing" else []
        asked = [sha for word, sha in marks if word == "asked"]
        # outstanding: this tool's latest word on its own auto-merge is that it asked (no `unset` after it)
        latest = next((word for word, _ in reversed(marks) if word in ("asked", "unset")), None)
        outstanding = latest == "asked"
        # Ours: enabled by the builder's account now, or by an account this tool asked with here, or (whatever GitHub
        # says, or does not say, of who enabled it) asked for by this tool and not since taken off. Only an auto-merge
        # nothing of ours shows we switched on is somebody else's.
        ours = armed and ((login is not None and by == login) or (by and by in self.armers) or outstanding)
        if armed and not ours:
            return f"#{number}: set to merge by itself by {by or 'someone'}, not by this tool: left as it is"
        if ours and not (asked and asked[-1] == head):
            return self.disarm(number, pr, head, "it was set for another version")     # at once, before anything is asked
        try:
            want, why, decided = self.should(pr, head) if self.cfg else (False, "the factory file cannot be used", None)
        except Exception as e:  # noqa: BLE001  whatever went wrong deciding, it is not left set
            want, why, decided = False, f"what the gate decides could not be read ({type(e).__name__})", None
        if ours:
            if want:
                return f"#{number}: set to merge by itself, for this version: kept"
            return self.disarm(number, pr, head, why)
        if not want:
            if decided is not None and self.setting == "ordinary" and why.startswith("it is a high-risk") and ("waiting", head) not in marks:
                self.say(number, "waiting", head, areas=", ".join((decided.get("tier") or {}).get("areas") or []) or "high risk")
            return f"#{number}: {why}: nothing asked"
        if not login:
            return f"#{number}: the builder's account cannot be told, so nothing is asked"
        if ("refused", head) in marks:
            return f"#{number}: GitHub refused once for this version already: a person merges it"
        latest = self.gh.get(f"pulls/{number}")
        if str(((latest.get("head") or {}).get("sha")) or "").lower() != head:
            return f"#{number}: a new version came while it was looked at: nothing asked"
        method = lesson_check.MERGE_METHOD.get(self.cfg.get("merge") or "commit", "MERGE")
        try:
            answer = self.asker.graphql(ENABLE, {"id": pr.get("node_id") or "", "method": method, "head": head})
        except (urllib.error.URLError, OSError, ValueError) as e:
            answer = None
            said = f"GitHub could not be asked ({type(e).__name__})"
        errors = (answer or {}).get("errors") if isinstance(answer, dict) else None
        if isinstance(answer, dict) and not errors and ((answer.get("data") or {}).get("enablePullRequestAutoMerge") or {}).get("pullRequest"):
            try:
                self.say(number, "asked", head, by=login)
            except (urllib.error.URLError, OSError, ValueError):
                return self.disarm(number, latest, head, "its mark could not be written")     # never armed without its mark
            return f"#{number}: set to merge by itself once its required checks pass"
        if answer is None:
            # the outcome is not known: whatever GitHub did, it is not left on
            now = self.gh.get(f"pulls/{number}")
            if now.get("auto_merge") is not None:
                return self.disarm(number, now, head, "GitHub's answer to the request could not be read")
            self.failed = True
            return f"#{number}: {said}: nothing set, and the next run tries again"
        said = "; ".join(str((e or {}).get("message") if isinstance(e, dict) else e) for e in (errors or ["no answer"]))[:300]
        self.say(number, "refused", head, said=" ".join(said.split()).replace("@", "@​") or "no reason given")
        return f"#{number}: GitHub would not switch on auto-merge: a person merges it"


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
        try:
            print(merger.one(number))
        except Exception as e:  # noqa: BLE001  one pull request that fails never stops the others being looked at
            merger.failed = True
            print(f"#{number}: could not be looked at ({type(e).__name__}): the run fails, and the next one tries again")
    if not numbers:
        print("No pull request to look at.")
    return 1 if merger.failed else 0


if __name__ == "__main__":
    sys.exit(main())
