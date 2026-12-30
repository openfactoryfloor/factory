#!/usr/bin/env python3
"""Merging by itself (docs/MERGING.md): asks GitHub to merge a reviewed pull request by itself, once its required checks
pass, as the factory file's `merge_by_itself` says.

    everything   every change whose review has passed
    ordinary     a change the gate judges ordinary (code); never a high-risk one, which waits for a person to merge
    nothing      none (the default): every change is merged by a person, as before

It never approves and never bypasses anything. It asks GitHub's own auto-merge (v0.120.4: or, already clean, GitHub's merge at that exact head), once for a head
commit, and GitHub then merges only when every check the default branch requires has passed on that commit.

TWO TOKENS. Everything but switching auto-merge on is done with the workflow's own token: reading, its comments, and
taking a pull request off auto-merge (falling back to the builder's token where GitHub will not). Switching it on is
asked with the builder's account (FACTORY_BUILDER_TOKEN, or the builder's pass), never with the workflow's own token:
a merge made with the workflow's token starts no workflow, so the release that follows a merge would not run. So with
no builder token, or a token address that cannot be reached, everything already set is still looked after.

WHAT IS ITS OWN is told by its own marks alone (comments of the workflow account): before it asks GitHub it writes its
intent (`asking`, naming the head), and once GitHub has switched auto-merge on, its confirmation (`asked`). An auto-merge
whose latest such mark is `asking` or `asked`, with no `unset` after, is its own; whoever GitHub says enabled it is not
asked. So the builder's own auto-merge for a lessons edit (lessons.merge_when_clean), and a person's, are left as they
are at every setting; and no order of failures leaves one it does not know: switched on and nothing written after, it
is its own by its intent (the next run confirms it or takes it off); its intent written and nothing switched on, the
next run tidies the intent.

THE RULE, on every run and for every pull request it owns: it stays set only if this tool would set it now, for its
present head commit. A new version, a finding, the setting lowered, the gate no longer required or no longer read: all
take it off. Every failure fails towards not set: a disarm GitHub does not confirm, or one that cannot be attempted,
fails the run, and the next one tries again.

It sets one only when all of these hold, each read now:
  - the setting allows it for this change's level of risk, as the gate judges it (review_gate.evaluate_one);
  - the gate's decision for the head commit is a pass, and the head is still that commit when asked (and GitHub is
    told to expect that commit: `expectedHeadOid`);
  - the gate's status is a required check on the default branch, tied to GitHub Actions, in an active rule the
    builder's account cannot bypass (v0.120.2, held_for_review; docs/MERGING.md, "What the hold test proves"); where
    that cannot be read, nothing is set;
  - it is open, not a draft, into the default branch, from a branch of this repository (never a fork), by an author
    who can write to it;
  - it is not on auto-merge already;
  - it does not carry the bin's label (factory.yml `bin.label`), on `should`'s read and on `fresh`'s last read: a
    change in the bin is a person's;
  - for a pull request from this repository's `factory/item-N` branch, issue N can be read, and where it came through
    the request door it carries exactly the door's "merges itself" line (door_holds; hoppers.merges_itself), and the
    files GitHub lists for it can all be read and include no README or CONTRIBUTING file (hoppers.read_by_a_person);
  - the factory file's `hoppers` and `bin`, where there, can be used (hoppers.settings): where not, whether it is in
    the bin is not known, and nothing is set. A factory file with neither has no bin.

    python3 -m factory.merger --pr 12 [--no-arming]
    python3 -m factory.merger --from-event [--no-arming]   # started by workflow_run: the pull request the finished run was for
    python3 -m factory.merger --sweep [--limit N] [--no-arming]     # every open pull request; at most N newly set
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse

from . import config, from_run, hoppers, lesson_check, review_gate, reviewer, risk

LIMIT = 20                       # pull requests newly set to merge by itself in one run, at most (never a bound on taking off)
JUDGED = 10                      # pull requests not on auto-merge that one sweep asks the gate about, at most, in rotation
# v0.120.4, a run started by a workflow finishing with no pull request of its own: of the sweep's candidates, at most
# EVENT_LOOKED have their gate status read (one read each), and at most EVENT_JUDGED of those already green are judged
EVENT_LOOKED, EVENT_JUDGED = 3, 1
EVENT_RESERVE = 600              # ... and only while at least this much of the token's hourly allowance (1,000) is left
SWEEP_MOST = 3000                # open pull requests a sweep reads, at most (all of them, in practice)
ACTIONS_APP = 15368              # GitHub Actions: the source a required gate status should be tied to
MARK = "<!-- factory-merger {word} sha={sha}{by} -->"
MARKED = re.compile(r"<!-- factory-merger (asking|asked|waiting|refused|unset|merged) sha=([0-9a-f]{40})(?: by=([A-Za-z0-9][A-Za-z0-9_.\[\]-]{0,60}))? -->")
DISABLE = """mutation($id: ID!) { disablePullRequestAutoMerge(input: {pullRequestId: $id}) { pullRequest { number } } }"""
ENABLE = """mutation($id: ID!, $method: PullRequestMergeMethod!, $head: GitObjectID!) {
  enablePullRequestAutoMerge(input: {pullRequestId: $id, mergeMethod: $method, expectedHeadOid: $head}) { pullRequest { number } } }"""
SAID = {
    "asking": "**Being set to merge by itself**, at {short}: this is said before GitHub is asked, so that this tool knows its own.",
    "asked": "**This will merge by itself** once every required check passes on this version ({short}), as `merge_by_itself: {setting}` in "
             "factory.yml says. A new version is judged again before it may merge by itself.",
    "waiting": "**This waits for a person to merge it.** Its review has passed, but it is a high-risk change ({areas}), and "
               "`merge_by_itself: ordinary` merges only ordinary changes by themselves.",
    "waiting_door": "**This waits for a person to merge it.** {why}.",
    "refused": "**This was not set to merge by itself.** GitHub would not switch on auto-merge for it, so a person merges it. GitHub said:\n> {said}",
    "unset": "**No longer set to merge by itself**, at {short}: {why}. It is asked again only once it may merge by itself.",
    # v0.120.4: already clean, GitHub will not set auto-merge (nothing to wait for): merged at once, at that exact commit
    "merged": "**Merged by itself** at {short}, as `merge_by_itself: {setting}` in factory.yml says: its review had passed and every "
              "required check had passed on this version, so GitHub merged it at once with the builder's account.",
}
ACCOUNT = "github-actions[bot]"  # the workflow's own account, which writes this tool's comments
SAFE = (urllib.error.URLError, OSError, ValueError)
FILES_READ = 3000                # files of one pull request GitHub lists at most


class Unlisted(RuntimeError):
    """The list of open pull requests cannot be read as this tool needs it: the run fails."""


# v0.120.2 (docs/MERGING.md, "What the hold test proves"): why a hold is not trusted, one fact each, in fixed words
NOT_HELD = {
    "required": "the review gate's status ({context}) is not a required check on {branch}",
    "tied": "the rule that requires the review gate's status on {branch} does not take it from GitHub Actions",
    "active": "the ruleset that requires the review gate's status on {branch} is not active",
    "bypass": "the builder's account may bypass the ruleset that requires the review gate's status on {branch}",
    "unread": "whether the builder's account may bypass the ruleset that requires the review gate's status on {branch} could not be read",
    "protection": ("the branch protection that requires the review gate's status on {branch} could not be read as enforced for "
                   "administrators, its check's source GitHub Actions"),
    # v0.120.6: classic protection judged from the branch's own answer, where its administrators' answer is not shown
    "unshown": "the branch protection on {branch} could not be read, from its administrators' answer or from the branch's own",
    "off": "the branch's own answer does not show branch protection switched on for {branch}",
    "everyone": "the branch's own answer does not show the required checks on {branch} enforced for everyone, administrators too",
    "classic_tied": "the branch's own answer does not show the review gate's status ({context}) required on {branch} from GitHub Actions",
}
_WORST = ("unread", "bypass", "active", "tied")       # which fact to name when several rulesets each fall short


def held_for_review(gh, branch: str, asker=None) -> tuple[bool, str]:
    """May an auto-merge into `branch` be trusted to wait for the gate? (yes, or why not, one fact). v0.120.2: decided
    from what an account that does not administer rulesets CAN see (GitHub shows a ruleset's `bypass_actors` only to
    those with write access to it). The gate's own status must be required on the default branch by an ACTIVE rule
    (`rules/branches`, which lists active rules alone) tied to GitHub Actions, in a ruleset that, read with `asker`
    (the builder's account, the one that asks for the merge and that GitHub merges as), says
    `current_user_can_bypass: "never"`, exactly; where it shows `bypass_actors`, that list must be empty too. Or, as
    before, branch protection enforced for administrators, its check's source GitHub Actions (v0.120.6: where that is not
    shown, as the branch's own answer shows it: branch_shows). Anything not read is no.

    With no `asker` (the step that only looks after what is set, with the workflow's own token): the facts of the rule
    itself alone (required, active, tied); who may bypass is the arming step's to read, with the builder's account."""
    context = review_gate.CONTEXT
    if not lesson_check.gate_required(gh, branch):
        return False, NOT_HELD["required"].format(context=context, branch=branch)
    quoted = urllib.parse.quote(branch, safe="")
    rules = all_rules(gh, quoted)        # (v0.120.4: every page; not read whole: None, not trusted)
    found = []                           # each ruleset's shortfall, as NOT_HELD's word
    for rule in rules if isinstance(rules, list) else []:
        wanted = ((rule or {}).get("parameters") or {}).get("required_status_checks") if isinstance(rule, dict) and rule.get("type") == "required_status_checks" else None
        check = next((c for c in wanted or [] if isinstance(c, dict) and c.get("context") == context), None)
        if check is None:
            continue
        if check.get("integration_id") != ACTIONS_APP:
            found.append("tied")         # tied to no source, or another: not to be trusted for merging by itself
            continue
        if type(rule.get("ruleset_id")) is not int:
            found.append("unread")
            continue
        found.append(_ruleset(gh, asker, rule["ruleset_id"]))
        if found[-1] == "":
            return True, ""
    try:
        protection = gh.get(f"branches/{quoted}/protection")
    except Exception:                    # noqa: BLE001
        protection = None
    if isinstance(protection, dict):     # (its administrators' answer, where it is shown: judged as before)
        checks = protection.get("required_status_checks")
        if isinstance(checks, dict) and (any(
                isinstance(c, dict) and c.get("context") == context and c.get("app_id") == ACTIONS_APP for c in checks.get("checks") or [])) \
                and ((protection.get("enforce_admins") or {}).get("enabled") is True):
            return True, ""
        shown = "protection"
    else:                                # v0.120.6: not shown (it needs administration access): the branch's own answer
        try:
            shown = branch_shows(gh.get(f"branches/{quoted}"))
        except Exception:                # noqa: BLE001
            shown = "unshown"
        if shown == "":
            return True, ""
    word = next((w for w in _WORST if w in found), None)
    return False, NOT_HELD[word or shown].format(context=context, branch=branch)


def branch_shows(branch) -> str:
    """v0.120.6 (docs/MERGING.md, "Classic branch protection"): "" when the branch's own answer (`branches/BRANCH`, which
    GitHub shows to any reader) shows classic protection holding the gate's status for every account; else NOT_HELD's
    word for the first fact missing. Held only if `protection.enabled` is exactly true, its required checks'
    `enforcement_level` is exactly "everyone" (administrators too: what "do not allow bypassing the above settings"
    reads as), and its `checks` require the gate's own context from GitHub Actions' app id exactly. Anything missing,
    of another type or different is no. Used only where the administrators' answer (`branches/BRANCH/protection`) is
    not shown."""
    protection = branch.get("protection") if isinstance(branch, dict) else None
    if not isinstance(protection, dict):
        return "unshown"
    if protection.get("enabled") is not True:
        return "off"
    checks = protection.get("required_status_checks")
    if not isinstance(checks, dict) or checks.get("enforcement_level") != "everyone":
        return "everyone"
    listed = checks.get("checks")
    if not isinstance(listed, list) or not any(isinstance(c, dict) and c.get("context") == review_gate.CONTEXT
                                                and type(c.get("app_id")) is int and c["app_id"] == ACTIONS_APP for c in listed):
        return "classic_tied"
    return ""


RULES_MOST = 1000                # rules on one branch read at most; with more, they are not read whole, and nothing is trusted


def all_rules(gh, quoted: str) -> list | None:
    """Every active rule on the branch (`rules/branches/BRANCH`, every page), or None when they cannot be read whole: a
    failed read, more than RULES_MOST, or an entry that is not a rule's mapping."""
    try:
        rules = gh.pages(f"rules/branches/{quoted}", RULES_MOST + 1)
    except Exception:                    # noqa: BLE001
        return None
    if not isinstance(rules, list) or len(rules) > RULES_MOST or any(not isinstance(r, dict) for r in rules):
        return None
    return rules


def _ruleset(gh, asker, number: int) -> str:
    """"" when the ruleset `number` holds as the arming needs; else NOT_HELD's word. Read with the builder's account
    (`asker`), whose own `current_user_can_bypass` is what counts; with none, with the workflow's token, for the rule's
    own facts alone."""
    try:
        ruleset = (asker or gh).get(f"rulesets/{number}")
    except Exception:                    # noqa: BLE001
        return "unread" if asker is not None else ""     # (no asker: `rules/branches` lists active rules alone)
    if not isinstance(ruleset, dict):
        return "unread" if asker is not None else ""
    if ruleset.get("enforcement") != "active":
        return "active"
    if asker is None:
        return ""
    if "bypass_actors" in ruleset and ruleset["bypass_actors"] != []:
        return "bypass"
    said = ruleset.get("current_user_can_bypass")
    if said is None:
        return "unread"                  # never taken as "never"
    return "" if said == "never" else "bypass"


class Merger:
    def __init__(self, gh, asker=None, limit: int = LIMIT, judged: dict | None = None, judging: dict | None = None):
        self.gh, self.asker, self.left = gh, asker, limit
        # v0.120.3: the review judged afresh, at the exact head, by a step that holds the reviewer key and no pass
        # (`judging`, written); the step that holds the pass reads what it judged (`judged`) and judges nothing itself
        self.judged, self.judging = judged, judging
        self.cfg, self.default, self.setting = None, None, "nothing"
        self.failed = False
        self._held, self._writers = None, {}     # read once a run: the hold, and who can write

    def held(self) -> tuple[bool, str]:
        if self._held is None:
            self._held = held_for_review(self.gh, self.default, self.asker)     # (v0.120.2: who may bypass, read as the builder's account)
        return self._held

    def writes(self, login: str) -> bool:
        if login not in self._writers:
            self._writers[login] = reviewer.can_write(self.gh, login)
        return self._writers[login]

    def load(self, pr: dict) -> None:
        """The factory file on the default branch, read once a run."""
        if self.cfg is not None:
            return
        self.default = (((pr.get("base") or {}).get("repo") or {}).get("default_branch")) or "main"
        try:
            self.cfg = review_gate.load_config(self.gh, self.default)
            self.setting = config.merge_by_itself(self.cfg)
        except config.ConfigError:
            self.cfg, self.setting = {}, "nothing"                  # a file that cannot be used: as `nothing`

    def binned(self, pr: dict) -> str:
        """Why the pull request is a person's because of the bin, or "" when it is not. A change in the bin (it carries
        factory.yml's `bin.label`) is a person's: the builder put it there because something could not be known
        (docs/REQUESTS.md), or a person did. Where the factory file's `hoppers` or `bin` cannot be used, whether it is
        in the bin is not known, and that holds it too. A factory file with neither (hoppers.settings gives None: read,
        and naming no bin) has no bin, and nothing is held for it."""
        try:
            wanted = hoppers.settings(self.cfg or {})
        except hoppers.HopperError:
            return "the factory file's hoppers or bin cannot be read, so whether it is in the bin is not known: a person decides"
        label = str((((wanted or {}).get("bin")) or {}).get("label") or "")
        return "it carries the bin's label: a person decides" if label and label.lower() in hoppers._labels(pr) else ""

    def door_holds(self, pr: dict) -> str:
        """Why a change built from a request door brief waits for a person to merge it, or "" (docs/REQUESTS.md, "What
        a key may do"). At every setting. For a pull request from this repository's `factory/item-N` branch, issue N is
        read: where it cannot be read, whether it came through the door is not known, and it waits (whoever filed it).
        A door issue's change merges by itself only where the issue carries exactly the door's "merges itself" line
        (hoppers.merges_itself). This binds only this merger: a person can still merge it."""
        item = hoppers.built_for(pr, self.gh.repo)
        if item is None:
            return ""
        # First what the builder recorded on the pull request when it opened it (0.127.0), which the request's opener
        # cannot edit; for a change built before, the issue as it reads now, which holds wherever it cannot be read.
        recorded = hoppers.door_recorded(pr)
        if recorded == "person":
            return f"it was built from a request filed at the request door (#{item}) that leaves merging to a person"
        if recorded is None:
            try:
                issue = self.gh.get(f"issues/{item}")
            except SAFE:
                issue = None
            if not isinstance(issue, dict) or issue.get("state") not in ("open", "closed") or not isinstance(issue.get("body", ""), (str, type(None))):
                return f"the request it was built for, #{item}, could not be read, so whether a person must merge it is not known: a person merges it"
            if not hoppers.merges_itself(issue):
                return f"it was built from a request filed at the request door (#{item}) whose key leaves merging to a person"
        if recorded is not None or hoppers.came_through_door(issue):
            # Whatever the key says: a change built from a door request that changes the README or CONTRIBUTING waits for
            # a person, who reads it before it steers any later build. Decided from the files GitHub says it changes.
            try:
                files = self.gh.pages(f"pulls/{pr['number']}/files", FILES_READ)
            except SAFE:
                files = None
            if not isinstance(files, list) or len(files) >= FILES_READ:
                return f"the files it changes could not all be read, so whether it changes the README or CONTRIBUTING is not known: a person merges it"
            touched = sorted({str(f.get("filename") or "") for f in files if isinstance(f, dict)} | {str(f.get("previous_filename") or "") for f in files if isinstance(f, dict)})
            docs = [name for name in touched if name and hoppers.read_by_a_person(name)]
            if docs:
                return f"it was built from a request filed at the request door (#{item}) and changes {', '.join(docs[:3])}, which a person reads before it is merged"
        return ""

    def fence_holds(self, pr: dict) -> str:
        """Why a built change waits for a person because it touches a path the factory file keeps the builder off
        (`builder.only`, `builder.keep_off`: docs/BUILDER.md, "Keeping the builder to some paths"), or "". The second
        fence, after the builder's own record job: decided from every file GitHub lists for the pull request, both
        names of a rename, so it covers commits a person pushed onto the built branch too. Such a change is never
        merged by this tool; a person can still merge it. A list that cannot be read holds it."""
        if hoppers.built_for(pr, self.gh.repo) is None:
            return ""
        from . import builder                         # (here: the fence's one reading)
        try:
            only, keep_off = builder.fence(self.cfg)
        except hoppers.HopperError:
            return "the factory file's builder settings cannot be read, so whether it touches a path kept from the builder is not known: a person merges it"
        if only is None and keep_off is None:
            return ""
        try:
            files = self.gh.pages(f"pulls/{pr['number']}/files", FILES_READ)
        except SAFE:
            files = None
        if not isinstance(files, list) or len(files) >= FILES_READ:
            return "the files it changes could not all be read, so whether it touches a path kept from the builder is not known: a person merges it"
        names = {str(f.get(k) or "") for f in files if isinstance(f, dict) for k in ("filename", "previous_filename")} - {""}
        hit = sorted(n for n in names if builder.fenced(n, self.cfg))
        return f"it changes {hit[0]}, which this project keeps the builder off: a person merges it" if hit else ""

    # ── its own marks ──────────────────────────────────────────────────────────────────────────────────────────────
    def marks(self, number: int) -> list[tuple[str, str]]:
        """This tool's own marks on the pull request, oldest first: (word, sha). Only comments of the workflow account
        count, which no person can write as (a workflow somebody who can write put on the default branch could). A mark
        makes this tool look after an auto-merge, so a forged one could make it take somebody's own off, never keep or
        set one it would not set now."""
        out = []
        for c in self.gh.pages(f"issues/{number}/comments", 10_000):
            user = c.get("user") or {}
            if user.get("login") != ACCOUNT or user.get("type") != "Bot":
                continue
            found = MARKED.match(c.get("body") or "")
            if found:
                out.append((found.group(1), found.group(2)))
        return out

    def say(self, number: int, word: str, sha: str, text: str | None = None, **fill) -> None:
        body = MARK.format(word=word, sha=sha, by="") + "\n" + SAID[text or word].format(short=sha[:7], setting=self.setting, **fill) + "\n"
        self.gh._request("POST", f"issues/{number}/comments", {"body": body})

    # ── what it would do now ───────────────────────────────────────────────────────────────────────────────────────
    def should(self, pr: dict, head: str) -> tuple[bool, str, dict | None]:
        """Would the setting and the gate set this pull request to merge by itself now, at `head`?"""
        base_repo, head_repo = ((pr.get("base") or {}).get("repo") or {}), ((pr.get("head") or {}).get("repo") or {})
        if self.setting == "nothing":
            return False, "merge_by_itself is nothing (or not set)", None
        if pr.get("state") != "open" or pr.get("draft"):
            return False, "it is not open, or it is a draft", None
        binned = self.binned(pr)
        if binned:
            return False, binned, None
        door = self.door_holds(pr)
        if door:
            return False, door, None
        fenced = self.fence_holds(pr)
        if fenced:
            return False, fenced, None
        if (pr.get("base") or {}).get("ref") != self.default:
            return False, f"it is not into {self.default}", None
        if type(head_repo.get("id")) is not int or head_repo.get("id") != base_repo.get("id"):
            return False, "it is from a fork", None
        if not re.fullmatch(r"[0-9a-f]{40}", head):
            return False, "its head commit cannot be read", None
        if not self.writes(((pr.get("user") or {}).get("login")) or ""):
            return False, "its author cannot write to the repository", None
        held, why = self.held()
        if not held:
            return False, why, None
        decided = self.review(pr, head)
        if decided is None:
            return False, "its review was not judged in this run at this version", None
        if str(decided.get("head_sha") or "").lower() != head or decided.get("state") != "success":
            return False, self.why_not_reviewed(decided), decided
        if self.setting == "ordinary" and (decided.get("tier") or {}).get("review") == risk.HIGH:
            return False, "it is a high-risk change, and merge_by_itself is ordinary", decided
        return True, "", decided

    def review(self, pr: dict, head: str) -> dict | None:
        """The review gate's decision for this pull request at `head`, made afresh (F170: never a stale green): here, by
        evaluate_one with the reviewer key where it was given; or, in the step that holds the pass, what the judging
        step of this same run decided at exactly this head (None: not judged at it)."""
        number = str(pr.get("number"))
        base = pr.get("base") or {}
        if self.judged is not None:
            found = self.judged.get(number)
            # (bound to the base too, as read here: a change retargeted, or its base moved, since it was judged is judged again
            # by the next run, never taken from this one's judgment; the gate's own rule decides what a moved base means)
            if not isinstance(found, dict) or found.get("head_sha") != head or found.get("base_ref") != base.get("ref") \
                    or not found.get("base_sha") or found.get("base_sha") != base.get("sha"):
                return None
            return found
        decided = review_gate.evaluate_one(self.gh, pr, self.cfg)
        automatic = (self.cfg.get("review") or {}).get("automatic") if self.cfg.get("review") else None
        if decided.get("state") != "success" and not getattr(self.gh, "reviewer_key", "") and automatic and self._proof_there(pr, automatic):
            decided = {**decided, "no_key": True}       # (only where a record of the automatic reviewer's, with its proof, is there)
        if self.judging is not None:
            self.judging[number] = {"head_sha": str(decided.get("head_sha") or "").lower(), "state": decided.get("state"),
                                    "base_ref": base.get("ref"), "base_sha": base.get("sha"),
                                    "description": decided.get("description") or "", "no_key": bool(decided.get("no_key")),
                                    "tier": {"review": (decided.get("tier") or {}).get("review"), "areas": (decided.get("tier") or {}).get("areas") or []}}
        return decided

    def _proof_there(self, pr: dict, automatic: dict) -> bool:
        """Is there a record of the automatic reviewer's, carrying its proof, that only the key could have counted?"""
        try:
            comments = self.gh.pages(f"issues/{pr.get('number')}/comments", 10_000)
        except Exception:  # noqa: BLE001
            return False
        return any((c.get("user") or {}).get("login") == automatic.get("account") and
                   any(review_gate.PROOF.match(line.strip()) for line in (c.get("body") or "").split("\n")) for c in comments)

    @staticmethod
    def why_not_reviewed(decided: dict) -> str:
        """Why a review does not count, in plain words (v0.120.3)."""
        said = decided.get("description") or ""
        if decided.get("no_key") and decided.get("state") != "success":
            return "the automatic reviewer's proof could not be checked: the reviewer key was not given to the merger"
        if said.startswith("No independent review recorded"):
            return "there is no review record for this version"
        if said.startswith("Review is for") or said.startswith("The review record is older"):
            return "its review record is for another version"
        if said.startswith(review_gate.OTHER_DIFFERENCE):
            return "the change differs from what was reviewed"
        if " has open findings" in said:
            return "its review has open findings"
        return f"its review has not passed on this version ({said})" if said else "its review has not passed on this version"

    def fresh(self, number: int, head: str) -> tuple[dict | None, str]:
        """The pull request read fresh, just before anything is asked or merged, and "" when it is still as judged: open,
        not a draft, into the default branch, from this repository, at the head judged, on no auto-merge, against the
        base judged; else (it, the line that says why nothing is asked). v0.120.4: one rule, before every request."""
        latest = self.gh.get(f"pulls/{number}")
        base_repo, head_repo = ((latest.get("base") or {}).get("repo") or {}), ((latest.get("head") or {}).get("repo") or {})
        if latest.get("state") != "open" or latest.get("draft") or (latest.get("base") or {}).get("ref") != self.default \
                or type(head_repo.get("id")) is not int or head_repo.get("id") != base_repo.get("id"):
            return latest, f"#{number}: no longer open into {self.default} from this repository, or now a draft: nothing asked"
        if str(((latest.get("head") or {}).get("sha")) or "").lower() != head:
            return latest, f"#{number}: a new version came while it was looked at: nothing asked"
        if latest.get("auto_merge") is not None:
            return latest, f"#{number}: on auto-merge already (set meanwhile): left as it is"
        binned = self.binned(latest)             # (on the last read too: a label put on since `should` read it)
        if binned:
            return latest, f"#{number}: {binned}: nothing asked"
        if self.judged is not None:              # (v0.120.3: and the base it was judged against, read fresh)
            judged = self.judged.get(str(number)) or {}
            if judged.get("base_sha") != (latest.get("base") or {}).get("sha") or judged.get("base_ref") != (latest.get("base") or {}).get("ref"):
                return latest, f"#{number}: its base moved while it was looked at: nothing asked (the next run judges it again)"
        return latest, ""

    def bound_by_every_rule(self) -> tuple[bool, str]:
        """v0.120.4: may the builder's account merge directly, with no waiting state? A direct merge is checked by GitHub
        against every rule on the default branch for that account, so that account must be unable to bypass ANY of
        them: every ruleset that applies (`rules/branches`) read with it says `current_user_can_bypass: "never"` and is
        active; branch protection, where the branch is protected, is enforced for administrators (v0.120.6: where
        that answer is not shown, as the branch's own answer shows it: branch_shows). Not read: no."""
        quoted = urllib.parse.quote(self.default or "main", safe="")
        rules = all_rules(self.gh, quoted)       # (every page: a rule not read is never taken for one that holds)
        try:
            branch = self.gh.get(f"branches/{quoted}")
        except Exception:                    # noqa: BLE001
            branch = None
        if rules is None or branch is None:
            return False, "the rules on the default branch could not be read"
        ids = sorted({r.get("ruleset_id") for r in rules}, key=str)
        if any(type(one) is not int for one in ids):
            return False, "a rule on the default branch names no ruleset, so who may bypass it cannot be read"
        for one in ids:
            try:
                ruleset = self.asker.get(f"rulesets/{one}")
            except Exception:                # noqa: BLE001
                return False, "a ruleset on the default branch could not be read as the builder's account"
            if not isinstance(ruleset, dict) or ruleset.get("enforcement") != "active" or ruleset.get("current_user_can_bypass") != "never":
                return False, "the builder's account may bypass a rule on the default branch (or it could not be read)"
        protection = branch.get("protection") if isinstance(branch, dict) else None
        # (as a non-administrator reads it: `protection.enabled` exactly false is no classic protection, whatever
        # `protected` says (a branch held by rulesets alone reads "protected": true); anything else must read as enforced)
        if not (isinstance(protection, dict) and protection.get("enabled") is False):
            try:
                found = self.gh.get(f"branches/{quoted}/protection")
            except Exception:                # noqa: BLE001
                found = None
            if isinstance(found, dict):          # (its administrators' answer, where it is shown: judged as before)
                if (found.get("enforce_admins") or {}).get("enabled") is not True:
                    return False, "the default branch's protection could not be read as enforced for administrators"
            else:                                # v0.120.6: not shown: the branch's own answer, read as the hold test reads it
                shown = branch_shows(branch)
                if shown:
                    return False, NOT_HELD[shown].format(context=review_gate.CONTEXT, branch=self.default or "main")
        return True, ""

    def merge_now(self, number: int, head: str, method: str) -> str:
        """v0.120.4: the merge itself, once, as the builder's account, at exactly `head` (`sha`), the way `merge:` says. Its
        mark `merged` only once GitHub says it merged. Refused: GitHub's reason said, nothing marked, and left for the next
        run (never asked again in this one)."""
        bound, why = self.bound_by_every_rule()
        if not bound:
            return f"#{number}: ready to merge, but it is not merged directly: {why}; a person merges it"
        _, stale = self.fresh(number, head)      # (read again LAST, just before the merge, whichever way it was reached)
        if stale:
            return stale
        body = {"sha": head, "merge_method": MERGE_METHODS.get(method, "merge")}
        try:
            answer = json.loads(self.asker.request_once("PUT", f"pulls/{number}/merge", body) or b"{}")
        except urllib.error.HTTPError as e:
            try:
                reason = str(json.loads(e.read() or b"{}").get("message") or "")[:200]
            except (ValueError, AttributeError, OSError):
                reason = ""
            return f"#{number}: GitHub would not merge it now ({' '.join(reason.split()) or f'status {e.code}'}): left for the next run"
        except SAFE:
            try:                                     # the answer lost: whether it merged is read, never asked again
                merged = self.gh.get(f"pulls/{number}").get("merged") is True
            except SAFE:
                merged = False
            if not merged:
                self.failed = True
                return f"#{number}: GitHub's answer to merging it could not be read: the next run looks again"
            answer = {"merged": True}
        if not (isinstance(answer, dict) and answer.get("merged") is True):
            return f"#{number}: GitHub did not merge it now: left for the next run"
        try:
            self.say(number, "merged", head)
        except SAFE:
            self.failed = True
        return f"#{number}: merged by itself at {head[:7]}"

    # ── taking off ─────────────────────────────────────────────────────────────────────────────────────────────────
    def _disabled(self, client, pr: dict) -> bool:
        try:
            answer = client.graphql(DISABLE, {"id": pr.get("node_id") or ""})
        except SAFE:
            return False
        return isinstance(answer, dict) and not answer.get("errors") and \
            bool(((answer.get("data") or {}).get("disablePullRequestAutoMerge") or {}).get("pullRequest"))

    def disarm(self, number: int, pr: dict, head: str, why: str) -> str:
        """Off auto-merge, with the workflow's own token, else the builder's; confirmed by GitHub's answer and by reading
        the pull request again, and marked only then. Not confirmed: the run fails, with no mark, and the next tries again."""
        done = False
        for client in (self.gh, self.asker):
            if client is None:
                continue
            if self._disabled(client, pr):
                try:
                    done = self.gh.get(f"pulls/{number}").get("auto_merge") is None
                except SAFE:
                    done = False
                if done:
                    break
        if not done:
            self.failed = True
            return f"#{number}: COULD NOT take it off auto-merge ({why}): the run fails, and the next one tries again"
        try:
            self.say(number, "unset", head, why=why)
        except SAFE:
            self.failed = True                   # off, but its mark not written: the run says so, and fails
            return f"#{number}: taken off auto-merge ({why}); its mark could not be written"
        return f"#{number}: taken off auto-merge ({why})"

    # ── one pull request ───────────────────────────────────────────────────────────────────────────────────────────
    def one(self, number: int, pr: dict | None = None) -> str:
        """Looks at one pull request (as listed, when it was): keeps, sets or takes off its own auto-merge, as the rule
        above says. -> one line."""
        pr = pr if pr is not None else self.gh.get(f"pulls/{number}")
        head = str(((pr.get("head") or {}).get("sha")) or "").lower()
        self.load(pr)
        armed = pr.get("auto_merge") is not None
        marks = self.marks(number) if armed or self.setting != "nothing" else []
        own = [(word, sha) for word, sha in marks if word in ("asking", "asked", "unset")]
        latest = own[-1] if own else None
        # Its own: its latest word on its own auto-merge is that it is setting it (`asking`, said before GitHub is asked)
        # or set it (`asked`), with no `unset` after. Who GitHub says enabled it is never what decides.
        ours = armed and latest is not None and latest[0] in ("asking", "asked")
        if armed and not ours:
            return f"#{number}: on auto-merge, but not by this tool (no mark of its own): left as it is"
        if not armed and latest is not None and latest[0] == "asking":
            # Its intent, and nothing on: tidied, so that no later auto-merge is taken for its own. Read again first: a
            # run that has just switched it on makes it its own, never tidied away.
            fresh = self.gh.get(f"pulls/{number}")
            if fresh.get("auto_merge") is not None:
                pr, armed, ours = fresh, True, True
                head = str(((fresh.get("head") or {}).get("sha")) or "").lower()
            else:
                try:
                    self.say(number, "unset", latest[1], why="GitHub did not switch it on")
                except SAFE:
                    self.failed = True
                latest = ("unset", latest[1])
        if ours and latest[1] != head:
            return self.disarm(number, pr, head, "it was set for another version")     # at once, before anything is asked
        try:
            want, why, decided = self.should(pr, head) if self.cfg else (False, "the factory file cannot be used", None)
        except Exception as e:  # noqa: BLE001  whatever went wrong deciding, it is not left set
            want, why, decided = False, f"what the gate decides could not be read ({type(e).__name__})", None
        if ours:
            if not want:
                return self.disarm(number, pr, head, why)
            if latest[0] == "asking":            # set, its confirmation never written: confirmed now
                try:
                    self.say(number, "asked", head)
                except SAFE:
                    self.failed = True           # still its own by its intent: the next run tries again
                return f"#{number}: set to merge by itself, for this version: confirmed"
            return f"#{number}: set to merge by itself, for this version: kept"
        if not want:
            if decided is not None and why.startswith("it is a high-risk") and ("waiting", head) not in marks:
                self.say(number, "waiting", head, areas=", ".join((decided.get("tier") or {}).get("areas") or []) or "high risk")
            elif why.startswith(("it was built from a request filed at the request door", "the request it was built for", "the files it changes")) \
                    and ("waiting", head) not in marks:
                try:
                    self.say(number, "waiting", head, text="waiting_door", why=why[0].upper() + why[1:])
                except SAFE:
                    pass                         # (the comment is a courtesy; nothing is asked either way)
            return f"#{number}: {why}: nothing asked"
        return self.arm(number, head, marks)

    def arm(self, number: int, head: str, marks) -> str:
        if self.asker is None:
            return f"#{number}: may merge by itself, but this run sets nothing (no builder token or pass here)"
        refused = ("refused", head) in marks     # (v0.120.5: a refusal of auto-merge, never of merging a change ready now)
        if self.left <= 0:
            return f"#{number}: may merge by itself: left for the next run (at most {LIMIT} are set in one)"
        latest, stale = self.fresh(number, head)
        if stale:
            return stale
        self.left -= 1
        method = lesson_check.MERGE_METHOD.get(self.cfg.get("merge") or "commit", "MERGE")
        if latest.get("mergeable_state") == "behind" and hoppers.built_for(latest, self.gh.repo) is not None:
            # v0.129.0: a change the builder built, only behind the default branch, where the branch's rules require it
            # to be up to date ("behind" is said only then): GitHub's own Update branch, at exactly this head, with the
            # builder's account (so that the checks and the review run on the new version, as for any push). Auto-merge
            # would wait for ever otherwise. A change that clashes is not this: the builder rebuilds it.
            try:
                self.asker._request("PUT", f"pulls/{number}/update-branch", {"expected_head_sha": head})
            except SAFE:
                return f"#{number}: behind the default branch, and GitHub would not bring it up to date: a person does (Update branch)"
            return f"#{number}: behind the default branch, which its rules require: asked GitHub to bring it up to date (the new version is judged again)"
        if latest.get("mergeable_state") == "clean":
            # v0.120.4: nothing outstanding: GitHub refuses auto-merge then ("is in clean status"), so it is merged at once,
            # at exactly this commit, with the builder's account (which cannot bypass: GitHub still requires the checks)
            return self.merge_now(number, head, method)
        if refused:                              # auto-merge is never asked twice for one version
            return f"#{number}: GitHub refused once for this version already: a person merges it"
        try:                                     # its intent, written first: whatever fails after, it knows its own
            self.say(number, "asking", head)
        except SAFE:
            self.failed = True
            return f"#{number}: its mark could not be written, so nothing is asked"
        try:
            answer = self.asker.graphql(ENABLE, {"id": latest.get("node_id") or "", "method": method, "head": head})
        except SAFE:
            answer = None
        errors = (answer or {}).get("errors") if isinstance(answer, dict) else None
        set_now = isinstance(answer, dict) and not errors and bool(((answer.get("data") or {}).get("enablePullRequestAutoMerge") or {}).get("pullRequest"))
        if set_now:
            try:
                self.say(number, "asked", head)
            except SAFE:
                self.failed = True               # its own all the same, by its intent: confirmed or taken off next run
            return f"#{number}: set to merge by itself once its required checks pass"
        # Not confirmed. A lost answer, or another run at the same time, may have left it on: read it again.
        try:
            now = self.gh.get(f"pulls/{number}")
        except SAFE:
            now = None
        if answer is None or now is None:
            if now is None or now.get("auto_merge") is not None:
                return self.disarm(number, now or latest, head, "GitHub's answer to switching it on could not be read")     # it may be this run's own
            self.failed = True
            return f"#{number}: GitHub could not be asked: nothing set, and the next run tries again (its intent is tidied then)"
        if now.get("auto_merge") is not None:
            return f"#{number}: on auto-merge (set at the same time): its intent is there, so the next run confirms it or takes it off"
        said = "; ".join(str((e or {}).get("message") if isinstance(e, dict) else e) for e in (errors or ["no answer"]))[:300]
        if now.get("mergeable_state") == "clean" or "clean status" in said.lower():
            # (v0.120.4: became clean meanwhile, or GitHub's state was not yet worked out when read: GitHub's refusal says so)
            self.say(number, "unset", head, why="it was ready to merge, so it is merged at once")
            return self.merge_now(number, head, method)
        self.say(number, "refused", head, said=" ".join(said.split()).replace("@", "@​") or "no reason given")
        # and its intent closed at once, so that it can never adopt somebody's later auto-merge as its own
        self.say(number, "unset", head, why="GitHub would not switch it on")
        return f"#{number}: GitHub would not switch on auto-merge: a person merges it"


MERGE_METHODS = {"MERGE": "merge", "SQUASH": "squash", "REBASE": "rebase"}


def sweep(gh, merger: Merger, arming: bool, env, hour: int | None = None) -> list[dict]:
    """What one sweep looks at, from the list of open pull requests (one read for each hundred, which says which are on
    auto-merge): every one on auto-merge, always, so nothing set is ever left; and, when it may set anything, at most
    JUDGED of the others that could be set (open, not a draft, into the default branch, not from a fork), in rotation by
    the hour, so that each has its turn without the gate being asked about every one every hour."""
    listed = [p for p in gh.pages("pulls?state=open", SWEEP_MOST) if isinstance(p, dict)]
    if any("auto_merge" not in p for p in listed):
        # GitHub's list no longer says which are on auto-merge: never read as "none is", which would leave them all
        raise Unlisted("GitHub's list of open pull requests does not say which are on auto-merge")
    on = [p for p in listed if p.get("auto_merge") is not None]
    if not arming or not listed:
        return on
    default = (((listed[0].get("base") or {}).get("repo") or {}).get("default_branch")) or "main"
    could = [p for p in listed if p.get("auto_merge") is None and not p.get("draft") and (p.get("base") or {}).get("ref") == default
             and ((p.get("head") or {}).get("repo") or {}).get("id") == ((p.get("base") or {}).get("repo") or {}).get("id")]
    could.sort(key=lambda p: p["number"])
    if len(could) > JUDGED:
        hour = hour if hour is not None else sweep_hour(env)
        start = (hour * JUDGED) % len(could)
        could = (could[start:] + could[:start])[:JUDGED]
    return on + could


def green_only(gh, listed: list, merger, env=None) -> list:
    """v0.120.4: for a run with no pull request of its own, of the candidates not on auto-merge at most EVENT_LOOKED (in
    the sweep's rotation) have the gate's own status read, and at most EVENT_JUDGED whose latest `independent-review`
    status, set by GitHub Actions, is already a success are kept to be judged; those on auto-merge are always kept."""
    on = [p for p in listed if p.get("auto_merge") is not None]
    kept = []
    could = [p for p in listed if p.get("auto_merge") is None]
    if len(could) > EVENT_LOOKED:                # (v0.120.5: in rotation by the minute too, so the hour's runs look at them all)
        minute = int((env or {}).get("FACTORY_SWEEP_MINUTE") or 0) or int(__import__("time").time() // 60)
        start = (minute * EVENT_LOOKED) % len(could)
        could = could[start:] + could[:start]
    for pr in could[:EVENT_LOOKED]:
        if len(kept) >= EVENT_JUDGED:
            break
        head = str(((pr.get("head") or {}).get("sha")) or "").lower()
        try:
            statuses = gh.get(f"commits/{head}/statuses")
        except Exception:                # noqa: BLE001  not read: not judged in this run
            continue
        latest = next((s for s in statuses if isinstance(s, dict) and s.get("context") == review_gate.CONTEXT), None) if isinstance(statuses, list) else None
        if latest and latest.get("state") == "success" and (latest.get("creator") or {}).get("login") == ACCOUNT:
            kept.append(pr)
    return on + kept


def sweep_hour(env) -> int:
    """The place of the sweep's rotation (v0.120.3: one for both steps of a run, the judging step's, kept in its file).
    v0.122.0: counted at the schedule's own spacing (review_gate.sweep_period), hourly where that cannot be read, so
    that a daily sweep moves on by one a day, never by 24, which with some numbers of candidates came back to the
    same ten for ever."""
    return int(env.get("FACTORY_SWEEP_HOUR") or 0) or int(__import__("time").time() // review_gate.sweep_period(env, 3600))


def main(argv: list[str] | None = None, env=None, gh=None, asker=None) -> int:
    env = os.environ if env is None else env
    parser = argparse.ArgumentParser(description="Asks GitHub to merge a reviewed pull request by itself, as merge_by_itself says.")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--pr", type=int)
    which.add_argument("--from-event", action="store_true")
    which.add_argument("--sweep", action="store_true")
    parser.add_argument("--limit", type=int, default=LIMIT, help="pull requests newly set in one run, at most")
    parser.add_argument("--no-arming", action="store_true", help="look after what is set, and set nothing")
    # v0.120.3: the judging step (reviewer key, no pass) and the step that holds the pass read the same judgments
    parser.add_argument("--judge-into", default="", help="judge each pull request afresh and keep what was decided in this file")
    parser.add_argument("--judge-only", action="store_true", help="with --judge-into: judge as the step that sets would, set and take off nothing")
    parser.add_argument("--judged", default="", help="what this run's judging step decided, in place of judging here")
    args = parser.parse_args(argv)
    gh = gh or review_gate.GitHub(env["GITHUB_REPOSITORY"], env["GITHUB_TOKEN"])
    # (always from the environment, so that a test runs it exactly as the workflow does: tests/test_merger_workflows.py)
    gh.reviewer_key = env.get("FACTORY_REVIEWER_KEY", "") if not args.judged else ""
    judging = _read_judged(args.judge_into) if args.judge_into else None
    judged = _read_judged(args.judged) if args.judged else None
    if args.judged and judged is None:
        print("What this run's judging step decided cannot be read: nothing is set to merge by itself.")
        judged = {}
    token = env.get("FACTORY_BUILDER_TOKEN") or ""
    if args.no_arming:
        asker = None
    elif asker is None and token:
        asker = review_gate.GitHub(env["GITHUB_REPOSITORY"], token)
    if asker is None and not args.no_arming and not args.judge_only:
        print("No builder token or pass: nothing is set to merge by itself (that is asked with the builder's account, never the "
              "workflow's own token). What is set already is still looked after.")
    merger = Merger(gh, asker, limit=args.limit, judged=judged, judging=judging)
    if args.pr is not None:
        listed = [gh.get(f"pulls/{args.pr}")]
    elif args.from_event:
        seen = from_run.what_ran(from_run.read_event(env))
        listed = from_run.pulls(gh, seen) if seen else []          # the one pull request the finished run was for
    if (args.sweep or (args.from_event and not listed)) and not args.pr:
        # v0.120.4: a run started by a workflow finishing with no pull request of its own (main's push, a merge) may have
        # displaced a waiting run that had one (GitHub keeps one waiting run a group): it looks at the candidates as a
        # sweep does, bounded the same way, so nothing a displaced run would have set waits for the next hour
        try:
            # (v0.120.3: the judging step lists as the step that sets will, and both use the judging step's hour)
            hour = judged.get("_hour") if isinstance(judged, dict) and type(judged.get("_hour")) is int else sweep_hour(env)
            listed = sweep(gh, merger, asker is not None or args.judge_only, env, hour)
            if args.judge_only and judging is not None:
                judging["_hour"] = hour
            if args.from_event and args.judge_only and judging is not None:
                left = getattr(gh, "remaining", None)
                if type(left) is not int or left < EVENT_RESERVE:
                    # bounded per hour too: once 400 of the token's 1,000 an hour are spent, such runs look at none
                    print("This run has no pull request of its own, and the workflow's hourly allowance is low or not known: "
                          "it looks at no other pull request (the hourly sweep will).")
                    listed = [p for p in listed if p.get("auto_merge") is not None]
                listed = green_only(gh, listed, merger, env)     # bounded per run: a status read each, a judgment for one
                judging["_listed"] = [p["number"] for p in listed]
            elif args.from_event and isinstance(judged, dict) and isinstance(judged.get("_listed"), list):
                kept = set(judged["_listed"])                    # the setting step looks only at what the judging step kept
                listed = [p for p in listed if p.get("auto_merge") is not None or p["number"] in kept]
        except Unlisted as e:
            print(f"{e}: the run fails")
            return 1
    if args.no_arming:
        listed = [p for p in listed if p.get("auto_merge") is not None]     # looking after what is set reads nothing else
    if args.judge_only:
        if judging is None:
            print("--judge-only needs --judge-into")
            return 1
        for pr in listed:                                # as the step that sets would look at them: judged, nothing done
            try:
                merger.load(pr)
                head = str(((pr.get("head") or {}).get("sha")) or "").lower()
                into_default = (pr.get("base") or {}).get("ref") == merger.default and pr.get("state") == "open" and not pr.get("draft")
                if merger.cfg and merger.setting != "nothing" and into_default and re.fullmatch(r"[0-9a-f]{40}", head):
                    merger.review(pr, head)
            except Exception as e:  # noqa: BLE001  not judged: the step that sets asks nothing for it
                print(f"#{pr.get('number')}: could not be judged ({type(e).__name__}): nothing is asked for it this run")
        _write_judged(args.judge_into, judging)
        print(f"Judged {len([k for k in judging if not k.startswith('_')])} pull request(s) for the step that sets.")
        return 0
    numbers = [p["number"] for p in listed]
    for pr in listed:
        try:
            print(merger.one(pr["number"], pr))
        except Exception as e:  # noqa: BLE001  one pull request that fails never stops the others being looked at
            merger.failed = True
            print(f"#{pr.get('number')}: could not be looked at ({type(e).__name__}): the run fails, and the next one tries again")
    if not numbers:
        print("No pull request to look at.")
    if judging is not None:
        _write_judged(args.judge_into, judging)
    return 1 if merger.failed else 0


def _read_judged(path: str) -> dict | None:
    """The judgments kept in `path` by this run's judging step: {number: {head_sha, state, ...}}; {} when there is no
    file yet; None when it is there but cannot be read (then nothing is set)."""
    try:
        with open(path, encoding="utf-8") as f:
            found = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def _write_judged(path: str, judged: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(judged, f, sort_keys=True)


if __name__ == "__main__":
    sys.exit(main())
