"""Lets a repository's own rules decide how much care a change needs, where paths alone cannot say.

The factory file sorts changes by path (risk.py). Some repositories know more than a path can tell: that an edit
inside one function of a large file is ordinary and an edit to its sign-in code is not; that a migration which only
creates tables is safe; that deleting a planned file needs nobody's eyes. Such a repository names a judge:

    - station: qa
      uses: independent-review
      judge:
        run: scripts/ci/factory_judge.py           # a Python script in the repository
        with: [scripts/ci/risk_tier.py]            # other files it needs beside it
        contents: [lambdas/api/index.py]           # changed files whose text, before and after, it is handed

When a judge is named, it decides the level of the whole change, and the factory file's own `risk` and
`skip_when_only` lists are not used for that. See docs/JUDGE.md for what the script is given and must answer.

SAFETY. The judge is the repository's own code, read from the default branch through the API, never from the pull
request: a pull request cannot change the judge that judges it. It is run as a separate program with no token in
its environment, in a directory holding only its own files, with a time limit. That keeps a secret from reaching it
by accident; it is not a sandbox, and the judge is trusted as the repository's own workflow code is. The pull
request reaches it only as data on standard input. Its words (the areas and reasons it gives) can quote the pull
request, so they are marked (FROM_JUDGE) and are not treated as the repository's own wherever that matters.
Three things stay the factory's, whatever the judge answers:
  - the factory file, the review standard, the lessons file (when one is named) and the judge's own files are
    always high risk;
  - a path the factory file says is never skipped always needs a review;
  - a judge that fails, takes too long or answers nonsense makes the change high risk. It can never make a change
    need less care by breaking.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error

from . import config, risk

JUDGE_SECONDS = 60
MAX_CONTENT = 10_000_000         # characters of one file's text handed to the judge (a real repository has one of 3.5 million)
MAX_CONTENT_FILES = 20           # changed files whose text is fetched for it
MAX_TOTAL = 30_000_000           # characters of file text handed over in all: what a runner's memory takes with room to spare
BUDGET_SECONDS = 150             # for every judge run of one job, over all its looks at a commit and all pull requests on it
FROM_JUDGE = "judge"             # marks a reason whose words are the judge's, which may quote the pull request
MAX_ANSWER = 2_000_000           # characters of answer read from it
MAX_REASONS = 500
FAILED_AREA = "judge failed"
WHOLE_CHANGE = "(pull request)"  # stands where a file's name would, in a reason that is about the change as a whole
JUDGE_WHY = "is the repository's own rule for how much care a change needs; a change here can lower the bar for every change"
LIMITS = {"area": 80, "file": 300, "rule": 200, "why": 300}


class JudgeFailed(Exception):
    """The judge could not be run or its answer cannot be used. The message is one plain clause."""


def one_line(text, limit: int) -> str:
    text = " ".join("".join(ch for ch in str(text) if ch.isprintable() or ch.isspace()).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def own_files(cfg: dict) -> list[str]:
    """The judge's script and the files it runs with."""
    judge = (cfg.get("review") or {}).get("judge")
    return [judge["run"], *judge["with"]] if judge else []


def write_judge(gh, judge: dict, ref: str, folder: str) -> str:
    """Puts the judge's files, as they are on the default branch, into `folder`. Returns the script's path there."""
    for path in [judge["run"], *judge["with"]]:
        try:
            text = gh.raw_file(path, ref)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise JudgeFailed(f"{path} is not on the default branch") from e
            raise
        target = os.path.join(folder, *path.split("/"))
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8") as f:
                f.write(text)
        except OSError as e:
            raise JudgeFailed(f"{path} could not be put in place beside the others") from e
    return os.path.join(folder, *judge["run"].split("/"))


def text_at(gh, path: str, ref: str | None, room: int) -> str | None:
    """A file's text at a commit, or None when it cannot be had or is longer than `room`."""
    if not ref or room <= 0:
        return None
    try:
        text = gh.raw_file(path, ref)
    except urllib.error.HTTPError as e:
        if e.code in (403, 404):     # not there, or too big for the API to give
            return None
        raise
    return text if len(text) <= min(room, MAX_CONTENT) else None


def question(gh, pr: dict, files: list[dict], judge: dict, deadline: float | None = None) -> dict:
    """What the judge is handed: GitHub's own entry for every changed file, and the text of the ones the factory
    file asks for. Such a file always carries `content` and `base_content`, each the text or null: null when the
    text could not be had, is too long, there are too many such files, or no time is left to fetch it."""
    head, wanted, merge_base = pr["head"]["sha"], judge["contents"], None
    out, fetched, room = [], 0, MAX_TOTAL
    for f in files:
        item = {k: v for k, v in f.items() if isinstance(k, str) and (v is None or isinstance(v, (str, int, float, bool)))}
        name = item.get("filename")
        old = item.get("previous_filename") if isinstance(item.get("previous_filename"), str) else None
        asked_for = wanted and isinstance(name, str) and name and (risk.first_match(name, wanted) or (old and risk.first_match(old, wanted)))
        if asked_for and item.get("status") != "removed":
            item["content"] = item["base_content"] = None
            if fetched < MAX_CONTENT_FILES and (deadline is None or time.monotonic() < deadline):
                fetched += 1
                item["content"] = text_at(gh, name, head, room)
                room -= len(item["content"] or "")
                if item.get("status") == "added":
                    item["base_content"] = ""
                else:
                    if merge_base is None:
                        try:
                            merge_base = gh.get(f"compare/{pr['base']['sha']}...{head}")["merge_base_commit"]["sha"]
                        except (urllib.error.HTTPError, KeyError, TypeError):
                            merge_base = ""
                    before = item.get("previous_filename") if isinstance(item.get("previous_filename"), str) else name
                    item["base_content"] = text_at(gh, before, merge_base, room)
                    room -= len(item["base_content"] or "")
        out.append(item)
    return {"factory_judge": 1, "pull_request": pr.get("number"), "files": out}


def ask(script: str, folder: str, asked: dict, run=subprocess.run, deadline: float | None = None) -> dict:
    """Runs the judge on the question and returns its answer as it gave it. Raises JudgeFailed otherwise."""
    limit = JUDGE_SECONDS if deadline is None else min(JUDGE_SECONDS, deadline - time.monotonic())
    if limit <= 0:
        raise JudgeFailed("no time was left to ask it")
    env = {"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8", "PYTHONIOENCODING": "utf-8"}
    try:
        # -s: no user site directory. -B: write no bytecode. The folder holds only the judge's own files.
        done = run([sys.executable, "-s", "-B", script], input=json.dumps(asked, ensure_ascii=False), capture_output=True,
                   encoding="utf-8", errors="replace", cwd=folder, env=env, timeout=limit)
    except subprocess.TimeoutExpired as e:
        raise JudgeFailed(f"it did not answer in {round(limit)} seconds") from e
    except OSError as e:
        raise JudgeFailed("it could not be started") from e
    if done.returncode != 0:
        raise JudgeFailed(f"it stopped with exit code {done.returncode}")
    if len(done.stdout) > MAX_ANSWER:
        raise JudgeFailed("its answer is too long")
    try:
        answer = json.loads(done.stdout)
    except (ValueError, RecursionError) as e:
        raise JudgeFailed("its answer is not JSON") from e
    if not isinstance(answer, dict):
        raise JudgeFailed("its answer is not a JSON object")
    return answer


def read_answer(answer: dict, files: list[dict]) -> dict:
    """The judge's answer as a tier (the shape risk.classify gives). Raises JudgeFailed when it is not one.

    The answer is {"review": "none" | "code" | "high", "reasons": [{"area", "file", "rule", "why"}], "code": [paths]}.
    Reasons make a change high whatever `review` says, so an answer cannot name a risk and call the change safe."""
    level = answer.get("review")
    if level not in (risk.NONE, risk.CODE, risk.HIGH):
        raise JudgeFailed("its answer has no `review` of none, code or high")
    given = answer.get("reasons") if answer.get("reasons") is not None else []
    if not isinstance(given, list) or len(given) > MAX_REASONS or not all(isinstance(r, dict) for r in given):
        raise JudgeFailed("its answer's `reasons` is not a list of objects")
    reasons = []
    for r in given:
        if not isinstance(r.get("area"), str) or not r["area"].strip():
            raise JudgeFailed("a reason in its answer has no `area`")
        if r.get("file") is not None and not isinstance(r["file"], str):
            raise JudgeFailed("a reason in its answer has a `file` that is not text")
        reasons.append({**{k: one_line(r.get(k) if r.get(k) is not None else "", limit) for k, limit in LIMITS.items()}, "from": FROM_JUDGE})
    names = {n for f in files for n in (f.get("filename"), f.get("previous_filename")) if isinstance(n, str)}
    code = answer.get("code") if answer.get("code") is not None else []
    if not isinstance(code, list) or not all(isinstance(c, str) for c in code):
        raise JudgeFailed("its answer's `code` is not a list of paths")
    code = [c for c in dict.fromkeys(code) if c in names]
    if reasons:
        level = risk.HIGH
    elif level == risk.HIGH:
        reasons = [{"area": "judged high", "file": WHOLE_CHANGE, "rule": "the repository's judge", "why": "it gave no reason"}]
    if level != risk.NONE and not code:
        code = sorted(names)             # it asked for a review without saying of what: of everything
    return {"review": level, "files": len(files), "areas": sorted({r["area"] for r in reasons}), "reasons": reasons, "code": code}


def floors(tier: dict, files: list[dict], cfg: dict) -> dict:
    """What stays the factory's whatever the judge answered (see SAFETY above)."""
    review = cfg["review"]
    standard, never, own = review.get("standard"), review.get("never_skip", []), own_files(cfg)
    lessons = config.lessons_file(cfg)
    reasons, code = list(tier["reasons"]), list(tier["code"])
    for f in files:
        for name in dict.fromkeys(n for n in (f.get("filename"), f.get("previous_filename")) if isinstance(n, str) and n):
            added = None
            if name == config.FILE:
                added = {"area": risk.RULES_AREA, "file": name, "rule": config.FILE, "why": risk.RULES_WHY}
            elif standard and name == standard:
                added = {"area": risk.RULES_AREA, "file": name, "rule": "the review standard", "why": risk.STANDARD_WHY}
            elif lessons and name == lessons:
                added = {"area": risk.RULES_AREA, "file": name, "rule": risk.LESSONS_RULE, "why": risk.LESSONS_WHY}
            elif name in own:
                added = {"area": risk.RULES_AREA, "file": name, "rule": "the judge", "why": JUDGE_WHY}
            if added and not any(r.get("from") != FROM_JUDGE and r["area"] == added["area"] and r["file"] == name for r in reasons):
                reasons.append(added)
            if (added or risk.first_match(name, never)) and name not in code:
                code.append(name)
    level = risk.HIGH if reasons else risk.CODE if code else tier["review"]
    return {"review": level, "files": tier["files"], "areas": sorted({r["area"] for r in reasons}), "reasons": reasons, "code": code}


def classify(gh, pr: dict, files: list[dict], cfg: dict, run=subprocess.run, deadline: float | None = None) -> dict:
    """The level of care pull request `pr` needs: from the factory file's lists, or from the repository's judge when
    the factory file names one. Same shape as risk.classify. A judge that fails is never an error: that is high.
    (A fault at GitHub while fetching still raises, as it does everywhere in the gate.)

    `deadline` is a `time.monotonic()` moment by which the judge must have answered: several pull requests can share
    a commit and each is judged, and together they must not outlast the job."""
    judge = (cfg.get("review") or {}).get("judge")
    if not judge:
        return risk.classify(files, cfg)
    try:
        if deadline is not None and time.monotonic() >= deadline:
            raise JudgeFailed("no time was left to ask it")
        with tempfile.TemporaryDirectory() as folder:
            script = write_judge(gh, judge, pr["base"]["repo"]["default_branch"], folder)
            tier = read_answer(ask(script, folder, question(gh, pr, files, judge, deadline), run, deadline), files)
    except JudgeFailed as e:
        names = sorted({n for f in files for n in (f.get("filename"), f.get("previous_filename")) if isinstance(n, str) and n})
        tier = {"review": risk.HIGH, "files": len(files), "areas": [FAILED_AREA], "code": names,
                "reasons": [{"area": FAILED_AREA, "file": WHOLE_CHANGE, "rule": judge["run"],
                             "why": f"the repository's judge could not decide ({e}), so the change is treated as high risk"}]}
    return floors(tier, files, cfg)
