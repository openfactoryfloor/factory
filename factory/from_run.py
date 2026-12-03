"""Which pull request a `workflow_run` event is about, worked out from GitHub's own answers and nothing else.

    python3 -m factory.from_run [--state open|closed] [--skip edited,closed]
        (GITHUB_REPOSITORY, GITHUB_TOKEN, GITHUB_EVENT_NAME, GITHUB_EVENT_PATH and GITHUB_OUTPUT from the runner)

WHY THERE ARE TWO WORKFLOWS. The gate, the automatic reviewer and the leftovers must set a status, comment or open
an issue, and read the reviewer's secrets, on any pull request, a fork's included, without ever running the pull
request's code. They used to start from `pull_request_target`, which gives exactly that. Since 2 December 2026
GitHub will not start that trigger on a public repository unless its owner has allowed it by policy. So a project
now has a small workflow that starts on `pull_request` and does nothing at all (starter/factory-pull-request.yml),
and the factory's workflows start when it has finished (`workflow_run`). A `workflow_run` workflow always runs from
the default branch, with the repository's secrets and a token that can write.

WHAT IS TRUSTED. Nothing the first workflow says or makes. For a fork's pull request, that workflow's file comes
from the pull request itself, so the fork can change what it does, what it is called, how it ends and what it
leaves behind. What GitHub itself writes into the event is used only to ASK: the commit (`head_sha`), the
repository it came from (`head_repository`: its id, and its owner's login) and the branch (`head_branch`). The
pull request is then looked up through the API with the workflow's own token, and only a pull request of THIS
repository whose head is, now, that commit from that same repository is taken. The owner's login and the branch
name are the fork's to choose: they are used only, quoted, in the query, and what comes back is checked against
the commit and the repository's id, which the fork cannot choose for itself.

The run's title is a different matter. Starters give the first workflow a run name that says what happened to the
pull request (`pull request edited`), and this module can read it as a HINT, to skip work that is not wanted: the
reviewer does nothing on an edit or a close, the leftovers nothing unless a pull request closed. A fork can write
any title it likes. Believing a false one can only make a step run for nothing (whatever runs then checks the pull
request for itself) or not run (and a step that does not run never turns anything green).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse

EVENT = "pull_request"           # the only kind of run whose end is taken to be about a pull request
SHA = re.compile(r"[0-9a-f]{40}")
ACTIONS = ("opened", "synchronize", "reopened", "ready_for_review", "edited", "closed")
HINT = re.compile(r"pull request (" + "|".join(ACTIONS) + r")")
MAX_LISTED = 1000                # pull requests looked through for one branch; there are never this many


class NotUsable(Exception):
    """The run cannot be read as being about a pull request."""


def read_event(env) -> dict:
    """The event this job was started by, as GitHub wrote it to the runner. Raises NotUsable unless it is a
    `workflow_run` event."""
    if env.get("GITHUB_EVENT_NAME") != "workflow_run":
        raise NotUsable(f"started by {env.get('GITHUB_EVENT_NAME')!r}, not by a workflow finishing")
    path = env.get("GITHUB_EVENT_PATH")
    if not path:
        raise NotUsable("the runner gave no event")
    with open(path, encoding="utf-8") as fh:
        event = json.load(fh)
    if not isinstance(event, dict):
        raise NotUsable("the event is not an object")
    return event


def what_ran(event: dict) -> dict | None:
    """What GitHub says about the run that finished: {"sha", "repo_id", "owner", "branch", "hint"}. None when the run
    was not started by a pull request, or GitHub does not say which commit and repository it was for (a fork that
    has since been deleted has no repository). `hint` is the action its title names, or None (see the module's
    notes: it is not to be trusted)."""
    run = event.get("workflow_run")
    if not isinstance(run, dict) or run.get("event") != EVENT:
        return None
    sha = run.get("head_sha")
    repo = run.get("head_repository")
    if not isinstance(sha, str) or not SHA.fullmatch(sha) or not isinstance(repo, dict):
        return None
    owner = (repo.get("owner") or {}).get("login") if isinstance(repo.get("owner"), dict) else None
    branch = run.get("head_branch")
    if type(repo.get("id")) is not int or not isinstance(owner, str) or not owner or not isinstance(branch, str) or not branch:
        return None
    title = run.get("display_title")
    said = HINT.fullmatch(title) if isinstance(title, str) else None
    return {"sha": sha, "repo_id": repo["id"], "owner": owner, "branch": branch, "hint": said.group(1) if said else None}


def is_from(pr, seen: dict) -> bool:
    """True when pull request `pr` (the API's object) has the run's commit as its head, from the run's repository."""
    if not isinstance(pr, dict) or type(pr.get("number")) is not int:
        return False
    head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
    repo = head.get("repo") if isinstance(head.get("repo"), dict) else {}
    return str(head.get("sha") or "").lower() == seen["sha"] and type(repo.get("id")) is int and repo["id"] == seen["repo_id"]


def pulls(gh, seen: dict, state: str = "open") -> list[dict]:
    """The pull requests of this repository, in `state` ("open" or "closed"), whose head is now the run's commit from
    the run's repository, lowest number first. Reading can raise: the caller then fails, and sets nothing."""
    if state not in ("open", "closed"):
        raise ValueError(state)
    label = f"{urllib.parse.quote(seen['owner'], safe='')}:{urllib.parse.quote(seen['branch'], safe='')}"
    listed = gh.pages(f"pulls?state={state}&head={label}", MAX_LISTED)
    found = {p["number"]: p for p in listed if is_from(p, seen) and p.get("state") == state}
    return [found[n] for n in sorted(found)]


def main(argv: list[str] | None = None, env: dict | None = None, gh=None) -> int:
    """Writes `pr=<number>` to the step's outputs when exactly one pull request fits, and nothing otherwise."""
    ap = argparse.ArgumentParser(description="Find the one pull request a finished pull_request run was about.")
    ap.add_argument("--state", choices=("open", "closed"), default="open")
    ap.add_argument("--skip", default="", help="actions, comma-separated, for which nothing is wanted (a hint only)")
    args = ap.parse_args(argv)
    env = dict(os.environ) if env is None else env
    skip = {a for a in args.skip.split(",") if a}
    if not skip <= set(ACTIONS):
        print(f"--skip takes some of: {', '.join(ACTIONS)}", file=sys.stderr)
        return 2
    try:
        seen = what_ran(read_event(env))
    except NotUsable as e:
        print(f"Nothing to do: {e}.")
        return 0
    if seen is None:
        print("Nothing to do: the run that finished was not a pull request's, or GitHub does not say which.")
        return 0
    if seen["hint"] in skip:
        print(f"Nothing to do: the run says the pull request was {seen['hint']}.")
        return 0
    if gh is None:
        from .review_gate import GitHub          # here, not at the top: the gate imports this module
        gh = GitHub(env["GITHUB_REPOSITORY"], env["GITHUB_TOKEN"])
    found = pulls(gh, seen, args.state)
    if len(found) != 1:
        print(f"Nothing to do: {len(found)} {args.state} pull requests have {seen['sha'][:7]} as their head from that "
              "repository, and this needs exactly one. Start it by hand with the pull request's number if one is wanted.")
        return 0
    number = found[0]["number"]
    print(f"The run was for pull request #{number}, head {seen['sha'][:7]}.")
    if env.get("GITHUB_OUTPUT"):
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(f"pr={int(number)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
