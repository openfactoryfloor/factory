"""The release gate at work: gather the facts, ask the rules, and tell a person when a release is held.

    python -m factory.release decide   --line api --event "$EVENT" --typed "$TYPED"
    python -m factory.release released --line api
    python -m factory.release failed   --line api --kind release-failed

`decide` runs in the repository's own release workflow, after staging and before production. It gathers the facts
of the moment from GitHub, hands them to the rules (release_gate.py), prints the answer with its reasons, writes
`go=true` or `go=false` for the workflow to act on, and, when the answer is hold, opens or brings up to date the one
issue that tells a person what is held, why, and the one thing to do. It releases nothing itself.

`released` runs after production has succeeded. It writes the record of the release (a GitHub deployment naming the
run that made it) and closes the issue for a hold. `failed` runs when production did not finish: it opens the issue
that holds every later release on the line until a person has looked.

WHAT IS TRUSTED

- The factory file is read from the commit being released. That commit is on the releasing branch, so the file has
  been through review; and the rules themselves always hold when they change (release_gate.py).
- The record of the last release is a GitHub deployment, which anyone who can push could create. It is believed
  only when the workflow run it names is, by GitHub's own account, a run of the workflow `released_by` names, in
  this repository, on the releasing branch, started by a merge or by hand, at the record's commit, in which the
  job `released_by` names succeeded; and `released_by` is taken from the factory file as it stood at the release
  before, never from the commit now being released (see `last_release`). A record that does not pass is passed over.
- A person's start is `workflow_dispatch` on the releasing branch with the word `release` typed, by an account
  that is not a bot. A workflow's own token, or an app, starting the workflow is not a person. (An agent using a
  person's own token cannot be told from that person: that is for the repository to rule on, not this program.)
- The judge, when one is named, is read from the commit being released, like the factory file: not from the
  branch's tip, which may have moved on.
- The issues are anyone's to open. An open issue carrying a went-wrong mark for the line holds it, whoever wrote
  it; that errs on the side of holding. But the gate treats as ITS OWN only an issue the workflow's own account
  wrote: it brings up to date, closes, or counts as "already open" no other. Otherwise somebody could open a
  look-alike first, have the gate's real one never opened, and then close theirs.

EVERY FAILURE HERE IS A HOLD. If a fact cannot be gathered it is handed over as not known, and the rules hold. If
this program fails outright, it writes `go=false` first when it can, and exits with an error either way: the
workflow must release only on `go == 'true'`.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error

from . import config, judge, release_gate

TYPED = "release"                # what a person types to start a release by hand
COMPARE_FILES = 300              # GitHub's comparison lists at most this many files
MAX_ISSUES = 1000
MAX_RECORDS = 300                # records of a line's releases that are read; at this many the last release is "not known"
OFF = ("off", "false", "0", "no", "disabled", "stop")
ON = ("", "on", "true", "1", "yes", "enabled")
RUN_ID = re.compile(r"[0-9]{1,20}")
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?")
HOLD_LABEL = "release-held"
WRONG_LABEL = "release-went-wrong"
OWN_ACCOUNT = "github-actions[bot]"      # who the workflow's token writes as; only its issues are the gate's own


def environment(line_id: str) -> str:
    """The name of the deployments that record this line's releases."""
    return f"factory-{line_id}"


def hold_mark(line_id: str) -> str:
    return f"<!-- factory-release-hold line={line_id} -->"


def wrong_mark(line_id: str, kind: str) -> str:
    return f"<!-- factory-release-went-wrong line={line_id} kind={kind} -->"


WRONG = re.compile(r"<!-- factory-release-went-wrong line=([A-Za-z0-9_-]{1,40}) kind=([a-z0-9-]{1,40}) -->")


# --- the facts ---

def started_by(event: str, typed: str, ref: str, branch: str, actor: str = "") -> str:
    """`person`, `merge`, or the event's own name (which the rules do not know, and hold)."""
    on_branch = ref == f"refs/heads/{branch}"
    human = bool(LOGIN.fullmatch(actor or ""))       # a bot's login ends in [bot]; an empty or odd one is nobody's
    if event == "workflow_dispatch" and typed == TYPED and on_branch and human:
        return release_gate.PERSON
    if event == "workflow_dispatch" and typed == TYPED and on_branch:
        return f"a start by hand, but not by a person ({actor[:40] or 'no account named'})"
    if event == "push" and on_branch:
        return release_gate.MERGE
    return f"{event or 'nothing'} (not a merge to {branch}, nor a person's typed start on it)"


def switched_off(value: str | None) -> bool | None:
    """Whether the repository's switch says off. None when it says something this does not know (which holds)."""
    said = (value or "").strip().lower()
    return True if said in OFF else False if said in ON else None


def record_run_id(deployment: dict) -> str | None:
    payload = deployment.get("payload")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return None
    run_id = str(payload.get("run_id") or "") if isinstance(payload, dict) else ""
    return run_id if RUN_ID.fullmatch(run_id) else None


def genuine(deployment: dict, run, jobs, repo: str, branch: str, released_by: dict) -> bool:
    """Was this record written by a real release? (See WHAT IS TRUSTED.) A held run of the same workflow at that
    commit does not pass: its releasing job was skipped, not successful."""
    sha = deployment.get("sha")
    if not isinstance(sha, str) or not release_gate.SHA.fullmatch(sha) or not isinstance(run, dict) or not isinstance(jobs, list):
        return False
    if ((run.get("repository") or {}).get("full_name") != repo or run.get("path") != released_by["workflow"]
            or run.get("head_branch") != branch or run.get("event") not in ("push", "workflow_dispatch") or run.get("head_sha") != sha):
        return False
    return any(isinstance(j, dict) and j.get("name") == released_by["job"] and j.get("conclusion") == "success" for j in jobs)


def released_by_at(gh, line_id: str, sha: str, memo: dict) -> dict | None:
    """What the factory file AT A COMMIT says may record a release on this line, or None if it says nothing usable."""
    if sha not in memo:
        try:
            cfg = config.parse(gh.raw_file(config.FILE, sha))
            found = [ln for ln in release_gate.lines(cfg) if ln["id"] == line_id]
            memo[sha] = ((found[0]["gate"] or {}).get("released_by") if found else None)
        except (config.ConfigError, urllib.error.HTTPError) as e:
            if isinstance(e, urllib.error.HTTPError) and e.code != 404:
                raise
            memo[sha] = None
    return memo[sha]


def by_a_person(run: dict) -> bool:
    """Was this run started by an account that is a person's, by GitHub's account of it?"""
    who = run.get("triggering_actor") if isinstance(run.get("triggering_actor"), dict) else run.get("actor")
    return isinstance(who, dict) and who.get("type") == "User" and bool(LOGIN.fullmatch(str(who.get("login") or "")))


def last_release(gh, line: dict, branch: str) -> str | None:
    """The commit of the newest record for this line that is believed, or None. A failure to read (other than a
    named run or a file not existing, which makes that one record false) raises: the caller holds.

    WHICH SETTINGS A RECORD IS CHECKED AGAINST. `released_by` says which run may write a record, and it lives in the
    factory file, which a merged change can edit. If a record were checked against the settings of the commit now
    being released, a merge could rename the releasing job to one that succeeds in every run, a held run included,
    and a forged record naming that held run would then be believed, hiding the merge itself. So a record is
    checked against the settings **at the release before it**: a change to `released_by` counts only once a release
    made under the old settings has carried it out, and that release holds, since the factory file changed.

    The chain has to start somewhere. A record with no believed record before it is believed only if its run was
    started by hand (`workflow_dispatch`) by a person's account, checked against the settings at its own commit:
    the first release on a line is a person's, and whoever can start the workflow by hand can release anyway. Every
    record of the line is read, so that the true start cannot be pushed out of sight by newer records; a line with
    300 records or more is "not known" until old records are cleared away (docs/RELEASE.md)."""
    if not (line["gate"] or {}).get("released_by"):
        return None                  # nothing says which run may write the record, so no record can be believed
    records = gh.pages(f"deployments?environment={environment(line['id'])}", MAX_RECORDS)
    if len(records) >= MAX_RECORDS:
        # There may be older records out of sight, and the true start of the chain among them. Whoever can write
        # deployments could arrange exactly that, so what is in sight is not enough to go on.
        return None
    ours = [d for d in records if isinstance(d, dict) and d.get("environment") == environment(line["id"])
            and isinstance(d.get("id"), int) and record_run_id(d) and isinstance(d.get("sha"), str) and release_gate.SHA.fullmatch(d["sha"])]
    believed, memo = None, {}
    for d in sorted(ours, key=lambda d: (str(d.get("created_at") or ""), d["id"])):          # oldest first
        settings = released_by_at(gh, line["id"], believed if believed else d["sha"], memo)
        if not settings:
            continue
        # GitHub marks an older deployment inactive when a newer one succeeds, so any success among its statuses counts.
        statuses = gh.get(f"deployments/{d['id']}/statuses?per_page=100")
        if not any(isinstance(s, dict) and s.get("state") == "success" for s in statuses):
            continue
        try:
            run = gh.get(f"actions/runs/{record_run_id(d)}")
            jobs = (gh.get(f"actions/runs/{record_run_id(d)}/jobs?per_page=100") or {}).get("jobs")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                continue             # no such run: a made-up record
            raise
        if believed is None and not (isinstance(run, dict) and run.get("event") == "workflow_dispatch" and by_a_person(run)):
            continue                 # nothing before it to check it against, and not a person's own start
        if genuine(d, run, jobs, gh.repo, branch, settings):
            believed = d["sha"]
    return believed


def changes(gh, last: str, head: str) -> tuple[bool | None, list | None, bool]:
    """(is `last` in the history of `head`, the files changed between them, whether that list is cut short)."""
    found = gh.get(f"compare/{last}...{head}")
    status, files = found.get("status"), found.get("files")
    ancestor = True if status in ("ahead", "identical") else False if status in ("behind", "diverged") else None
    if not isinstance(files, list):
        return ancestor, None, True
    return ancestor, files, len(files) >= COMPARE_FILES


def open_actions(gh, line_id: str) -> list[str] | None:
    """The kinds of went-wrong issue now open for this line. None when there are too many open issues to be sure."""
    issues = gh.pages("issues?state=open", MAX_ISSUES)
    if len(issues) >= MAX_ISSUES:
        return None
    kinds = []
    for issue in issues:
        if isinstance(issue, dict) and "pull_request" not in issue:
            kinds += [kind for line, kind in WRONG.findall(issue.get("body") or "") if line == line_id]
    return list(dict.fromkeys(kinds))


def level(gh, cfg: dict, last: str, head: str, files: list, branch: str):
    """The repository's judge's answer for everything since the last release, when the factory file names a judge."""
    if not (cfg.get("review") or {}).get("judge"):
        return None
    # `default_branch` is where judge.classify fetches the judge's files from. Here that must be the commit being
    # released: the branch's tip may already carry a later, different judge.
    span = {"number": 0, "head": {"sha": head}, "base": {"sha": last, "ref": branch, "repo": {"default_branch": head}}}
    return judge.classify(gh, span, files, cfg)


def gather(gh, cfg: dict, line: dict, env: dict) -> tuple[dict, object]:
    """The facts for `release_gate.decide`, and the judge's level (or None). What cannot be found out is left as
    not known; it is never guessed."""
    branch = (cfg.get("raw") or {}).get("branch") if isinstance((cfg.get("raw") or {}).get("branch"), str) else "main"
    head = env.get("GITHUB_SHA") or ""
    facts = {"event": started_by(env.get("EVENT") or "", env.get("TYPED") or "", env.get("GITHUB_REF") or "", branch,
                                 env.get("GITHUB_TRIGGERING_ACTOR") or env.get("GITHUB_ACTOR") or ""),
             "switched_off": switched_off(env.get("FACTORY_UNATTENDED_RELEASES")), "last": None, "last_is_ancestor": None,
             "files": None, "truncated": True, "open_actions": None}
    notes, tier = [], None
    if facts["event"] == release_gate.PERSON:
        return {**facts, "notes": notes}, None           # not judged: nothing more is needed
    for name, find in (("open_actions", lambda: open_actions(gh, line["id"])), ("last", lambda: last_release(gh, line, branch))):
        try:
            facts[name] = find()
        except Exception as e:  # noqa: BLE001  not being able to find out is "not known"
            notes.append(f"{name} could not be read ({getattr(e, 'code', type(e).__name__)})")
    if facts["last"] and release_gate.SHA.fullmatch(head):
        try:
            facts["last_is_ancestor"], facts["files"], facts["truncated"] = changes(gh, facts["last"], head)
            if facts["files"] is not None and not facts["truncated"]:
                tier = level(gh, cfg, facts["last"], head, facts["files"], branch)
        except Exception as e:  # noqa: BLE001
            notes.append(f"the changes since the last release could not be read ({getattr(e, 'code', type(e).__name__)})")
            facts["files"], facts["truncated"], tier = None, True, None
    return {**facts, "notes": notes}, tier


# --- telling a person ---

def people(cfg: dict) -> list[str]:
    named = ((cfg.get("raw") or {}).get("people") or {}).get("action_needed") if isinstance((cfg.get("raw") or {}).get("people"), dict) else None
    return [p for p in named if isinstance(p, str) and LOGIN.fullmatch(p)][:10] if isinstance(named, list) else []


def one(text) -> str:
    """Somebody's words (a reason, a file's name) as one line that cannot carry one of the gate's marks: a mark is an
    HTML comment, so the opening of one is broken wherever it appears."""
    return judge.one_line(text, 300).replace("<!--", "<! --").replace("@", "@\u200b").replace("#", "#\u200b")     # no marks, mentions or issue links


def hold_text(line: dict, head: str, answer: dict, workflow: str, branch: str) -> str:
    """The issue's body: what is stopped, what happens if nothing is done, the one thing to do, then why."""
    lines = [f"**What is stopped:** the release of line `{line['id']}`. Commit `{head[:7]}` passed everything before the gate and was not released.",
             "**If you do nothing:** it stays unreleased, and so does everything merged after it.",
             f"**What to do:** read the reasons below. If it should go out, start the release by hand: run the workflow `{workflow}` on `{branch}` and type `{TYPED}`. "
             "That releases whatever is at the head of the branch at that moment, and it does not close an issue about an earlier release that went wrong.",
             "", "### Why it was held", ""]
    for r in answer["reasons"]:
        lines.append(f"- {one(r['text'])}" + (f" ({r['files_in_all']} file{'s' if r['files_in_all'] != 1 else ''})" if r.get("files_in_all") else ""))
        lines += [f"  - `{one(f).replace('`', chr(39))}`" for f in r.get("files") or []]
    return "\n".join(lines) + f"\n\n{hold_mark(line['id'])}\n"


def hold_title(line_id: str) -> str:
    return f"[ACTION NEEDED] Release of {line_id} is waiting for a person"


def wrong_title(line_id: str) -> str:
    return f"[ACTION NEEDED] Release of {line_id} did not finish"


def find_issue(gh, mark: str, title: str) -> dict | None:
    """The gate's own open issue: written by the workflow's account, under exactly the title the gate gives it, with
    the mark as its body's last line. Other workflows write as the same account, and one of them might end an issue
    with words a visitor chose; it would not also give it this title."""
    for issue in gh.pages("issues?state=open", MAX_ISSUES):
        user = issue.get("user") if isinstance(issue, dict) else None
        if isinstance(user, dict) and user.get("login") == OWN_ACCOUNT and user.get("type") == "Bot" and "pull_request" not in issue \
                and issue.get("title") == title and (issue.get("body") or "").replace("\r", "").rstrip().split("\n")[-1] == mark:
            return issue
    return None


def post(gh, path: str, body: dict, method: str = "POST"):
    return json.loads(gh._request(method, path, body) or b"null")


def open_issue(gh, cfg: dict, title: str, body: str, label: str) -> int:
    """Opens an issue assigned to the people the factory file names. A label or an assignee GitHub will not take
    must not cost the issue itself, so it is tried again without them."""
    who = people(cfg)
    if not who:
        print(f"WARNING: {config.FILE} names nobody under people.action_needed, so the issue is assigned to nobody.", file=sys.stderr)
    try:
        return post(gh, "issues", {"title": title, "body": body, "labels": [label], "assignees": who})["number"]
    except urllib.error.HTTPError as e:
        if e.code not in (403, 422):
            raise
    print("WARNING: GitHub would not take the label or the people to assign; the issue is opened without them, so nobody is notified by it.", file=sys.stderr)
    return post(gh, "issues", {"title": title, "body": body})["number"]


def tell(gh, cfg: dict, line: dict, head: str, answer: dict, workflow: str, branch: str) -> int:
    """Opens the hold's issue, or brings the open one up to date with a comment. Returns its number."""
    text = hold_text(line, head, answer, workflow, branch)
    found = find_issue(gh, hold_mark(line["id"]), hold_title(line["id"]))
    if found:
        post(gh, f"issues/{found['number']}", {"body": text}, "PATCH")
        post(gh, f"issues/{found['number']}/comments", {"body": f"Still waiting: `{head[:7]}` was held too. The reasons above are for everything since the last release."})
        return found["number"]
    return open_issue(gh, cfg, hold_title(line["id"]), text, HOLD_LABEL)


# --- the commands ---

def setup(env: dict, line_id: str):
    from . import review_gate
    gh = review_gate.GitHub(env["GITHUB_REPOSITORY"], env["GITHUB_TOKEN"])
    cfg = config.parse(gh.raw_file(config.FILE, env["GITHUB_SHA"]))
    found = [ln for ln in release_gate.lines(cfg) if ln["id"] == line_id]
    if not found:
        raise release_gate.GateError(f"{config.FILE} has no line called {line_id}")
    branch = (cfg.get("raw") or {}).get("branch") if isinstance((cfg.get("raw") or {}).get("branch"), str) else "main"
    return gh, cfg, found[0], branch


def write_output(env: dict, go: bool, outcome: str) -> None:
    if env.get("GITHUB_OUTPUT"):
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(f"go={'true' if go else 'false'}\noutcome={outcome}\n")


def summary(line_id: str, head: str, answer: dict, notes: list[str]) -> str:
    words = {release_gate.RELEASE: "RELEASE", release_gate.HOLD: "HOLD", release_gate.NOTHING: "NOTHING TO RELEASE"}[answer["outcome"]]
    out = [f"## Release gate, line {line_id}: {words}", "", f"Commit `{head[:7]}`.", ""]
    out += [f"- {one(r['text'])}" + (f": {', '.join('`' + one(f).replace('`', chr(39)) + '`' for f in r['files'][:10])}" if r.get("files") else "") for r in answer["reasons"]]
    out += [f"- note: {one(n)}" for n in notes]
    return "\n".join(out) + "\n"


def decide(env: dict, line_id: str) -> int:
    """Returns the exit code. `go` is written false before anything that can fail, and true only at the very end."""
    write_output(env, False, "not decided")
    gh, cfg, line, branch = setup(env, line_id)
    facts, tier = gather(gh, cfg, line, env)
    notes = facts.pop("notes")
    answer = release_gate.decide(line, cfg, facts, tier)
    text = summary(line_id, env.get("GITHUB_SHA") or "", answer, notes)
    print(text)
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(text)
    if answer["outcome"] == release_gate.HOLD and facts["event"] != release_gate.MERGE:
        print("Held, and nobody is asked: this was not a merge, so the waiting issue (if any) is left as it is.")
    elif answer["outcome"] == release_gate.HOLD:
        try:
            workflow = ((line["gate"] or {}).get("released_by") or {}).get("workflow") or "the release workflow"
            number = tell(gh, cfg, line, env.get("GITHUB_SHA") or "", answer, workflow, branch)
            print(f"A person is asked in issue #{number}.")
        except Exception as e:  # noqa: BLE001  the hold stands whether or not the issue could be written
            print(f"The hold stands, but its issue could not be written ({getattr(e, 'code', type(e).__name__)}).", file=sys.stderr)
            write_output(env, False, answer["outcome"])
            return 1
    write_output(env, answer["release"] is True and answer["outcome"] == release_gate.RELEASE, answer["outcome"])
    return 0


def released(env: dict, line_id: str) -> int:
    gh, cfg, line, branch = setup(env, line_id)
    run_id, head = env.get("GITHUB_RUN_ID") or "", env["GITHUB_SHA"]
    if not RUN_ID.fullmatch(run_id):
        raise ValueError("there is no run id to put in the record")
    made = post(gh, "deployments", {"ref": head, "environment": environment(line_id), "auto_merge": False, "required_contexts": [],
                                    "payload": {"run_id": run_id}, "description": f"line {line_id} released", "production_environment": True})
    run_url = f"{env.get('GITHUB_SERVER_URL', 'https://github.com')}/{gh.repo}/actions/runs/{run_id}"
    post(gh, f"deployments/{made['id']}/statuses", {"state": "success", "log_url": run_url, "description": "released"})
    print(f"Recorded the release of {head[:7]} on line {line_id}.")
    try:
        found = find_issue(gh, hold_mark(line_id), hold_title(line_id))
        if found:
            post(gh, f"issues/{found['number']}/comments", {"body": f"Released: `{head[:7]}` went out on line `{line_id}` ({run_url})."})
            post(gh, f"issues/{found['number']}", {"state": "closed", "state_reason": "completed"}, "PATCH")
            print(f"Closed issue #{found['number']}.")
    except Exception as e:  # noqa: BLE001  the release is recorded; an issue left open is only untidy
        print(f"The waiting issue could not be closed ({getattr(e, 'code', type(e).__name__)}).", file=sys.stderr)
    return 0


def failed(env: dict, line_id: str, kind: str) -> int:
    if not release_gate.KIND.fullmatch(kind):
        raise ValueError("a kind is lower-case letters, digits and -")
    gh, cfg, line, branch = setup(env, line_id)
    head, mark = env["GITHUB_SHA"], wrong_mark(line_id, kind)
    run_url = f"{env.get('GITHUB_SERVER_URL', 'https://github.com')}/{gh.repo}/actions/runs/{env.get('GITHUB_RUN_ID') or ''}"
    if not any(kind in (line["gate"] or {}).get("open_actions", []) for _ in [0]):
        print(f"WARNING: line {line_id}'s gate has no `open_action: {kind}` among its hold_when rules, so the issue this opens "
              "will tell people but will NOT hold the line.", file=sys.stderr)
    found = find_issue(gh, mark, wrong_title(line_id))
    if found:
        post(gh, f"issues/{found['number']}/comments", {"body": f"It happened again: the release of `{head[:7]}` did not finish either ({run_url})."})
        print(f"Issue #{found['number']} is already open for this; added a comment.")
        return 0
    body = "\n".join([f"**What is stopped:** every unattended release of line `{line_id}`, while this issue is open.",
                      "**If you do nothing:** nothing more is released on this line without a person starting it.",
                      f"**What to do:** find out what state the release of `{head[:7]}` left things in ({run_url}), put it right, then close this issue.",
                      "", mark, ""])
    number = open_issue(gh, cfg, wrong_title(line_id), body, WRONG_LABEL)
    print(f"Opened issue #{number}.")
    return 0


def main(argv: list[str] | None = None, env: dict | None = None) -> int:
    parser = argparse.ArgumentParser(description="The release gate: decide, and record what happened.")
    parser.add_argument("command", choices=("decide", "released", "failed"))
    parser.add_argument("--line", required=True)
    parser.add_argument("--kind", default="release-failed")
    args = parser.parse_args(argv)
    env = dict(os.environ) if env is None else env
    if not release_gate.LINE_ID.fullmatch(args.line):
        print("--line must be a line's id.", file=sys.stderr)
        return 2
    try:
        if args.command == "decide":
            return decide(env, args.line)
        if args.command == "released":
            return released(env, args.line)
        return failed(env, args.line, args.kind)
    except Exception as e:  # noqa: BLE001
        # Whatever went wrong, the workflow must not read this as "release".
        if args.command == "decide":
            try:
                write_output(env, False, "failed")
            except OSError:
                pass
        print(f"The release gate could not finish ({type(e).__name__}: {one(e)}).", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
