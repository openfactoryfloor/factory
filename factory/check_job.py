"""A built change's own check, run before its pull request is opened (v0.134.0; docs/BUILDER.md, "Its own check,
before the pull request"). This runs in the builder workflow's `check` jobs, which hold `contents: read` and
nothing else: no secret, no write token, no identity token, no cache.

The project's commands (`builder.check` in the default branch's factory file, read by the build job before the model
changed anything, and handed here in the check plan) run as another user, in a sandbox (bubblewrap), over a copy of
the checkout:

    the base commit, copied, its .git left out  ->  setup, WITH the network  ->  the network cut  ->  the build job's
    patch applied  ->  run, with the network cut

(`setup_after_change: true` applies the patch before setup instead, for a change that adds what setup installs.)
The sandbox sees the copy, a home of its own, a private /tmp, the system read-only, and no process of the runner's.
What comes back is a verdict ("passed", "failed", "not run") and the last lines of `run`'s output, bounded, with the
digest of the patch it checked: nothing else from here is trusted, cached or pushed. The record job pushes the build
job's own patch, and takes from here only the verdict and the bounded words.

Standard library only (and failed_output's cleaning): nothing is installed for it.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time

from . import failed_output

USER = "factory-check"           # the user the project's processes run as
ROOT = pathlib.Path("/srv/factory-check")
LINES = 200                      # of `run`'s output, at most this many of its last lines are kept
SAID_MOST = 8000                 # and at most this many characters
PATCH_MOST = 1_000_000           # a patch longer than this is not applied (bytes)
READONLY = ["/usr", "/etc", "/opt", "/run/systemd/resolve"]      # the system, its settings, the runner's tool cache, and its name resolver
ENVIRONMENT = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/home/check", "LANG": "C.UTF-8",
               "CI": "true", "GIT_CEILING_DIRECTORIES": "/"}


class CheckError(Exception):
    """The check could not be run: said as such ("not run"), never as a pass or a fail."""


def sandbox(command: str, network: bool, minutes: int) -> list[str]:
    """The command line that runs `command` as USER inside bubblewrap: its own namespaces (pid, ipc, uts, cgroup and,
    unless `network`, the network), the system read-only, the copy at /work, its home, a private /tmp, killed after
    `minutes`. Run as USER first (sudo -u), so no process of the runner's user is ever the project's."""
    wall = ["bwrap", "--die-with-parent", "--new-session", "--unshare-all", *(["--share-net"] if network else []),
            "--clearenv", *[a for k, v in ENVIRONMENT.items() for a in ("--setenv", k, v)]]
    for path in READONLY:
        wall += ["--ro-bind-try", path, path]
    for name in ("bin", "lib", "lib64", "sbin"):
        wall += ["--symlink", f"usr/{name}", f"/{name}"]
    wall += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--bind", str(ROOT / "work"), "/work", "--bind", str(ROOT / "home"), "/home/check",
             "--ro-bind", str(ROOT / "change.patch"), "/change.patch", "--chdir", "/work", "--", "/bin/bash", "-c", command]
    return ["sudo", "-n", "-u", USER, "--", "timeout", "-s", "KILL", f"{minutes * 60}s", *wall]


def tail(process: subprocess.Popen, seconds: int) -> tuple[int | None, str]:
    """(the exit status, or None when it ran out of time; the last LINES lines of its output, at most SAID_MOST)."""
    kept: collections.deque = collections.deque(maxlen=LINES)
    ends = time.monotonic() + seconds + 30
    for raw in iter(process.stdout.readline, b""):
        kept.append(raw[-4000:].decode("utf-8", "replace").rstrip("\n"))
        if time.monotonic() > ends:
            break
    try:
        code = process.wait(timeout=max(1, ends - time.monotonic()))
    except subprocess.TimeoutExpired:
        code = None
    process.stdout.close()
    text = failed_output.clean("\n".join(kept))
    return code, text[-SAID_MOST:]


def step(command: str, network: bool, minutes: int, popen=subprocess.Popen) -> tuple[int | None, str]:
    process = popen(sandbox(command, network, minutes), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    return tail(process, minutes * 60)


def prepare(work: pathlib.Path, patch: str, run=subprocess.run) -> None:
    """The user, the copy (without .git: the project's setup must find no git settings of ours to plant a command in),
    a home of its own, and the patch, read-only to the sandbox."""
    if run(["id", "-u", USER], capture_output=True).returncode != 0:
        run(["sudo", "-n", "useradd", "--system", "--no-create-home", "--shell", "/usr/sbin/nologin", USER], check=True, capture_output=True)
    run(["sudo", "-n", "rm", "-rf", str(ROOT)], check=True, capture_output=True)
    run(["sudo", "-n", "mkdir", "-p", str(ROOT / "home")], check=True, capture_output=True)
    run(["sudo", "-n", "cp", "-a", str(work), str(ROOT / "work")], check=True, capture_output=True)
    run(["sudo", "-n", "rm", "-rf", str(ROOT / "work" / ".git")], check=True, capture_output=True)
    held = pathlib.Path(os.environ.get("RUNNER_TEMP") or "/tmp") / "factory-change.patch"
    held.write_text(patch, encoding="utf-8")
    run(["sudo", "-n", "cp", str(held), str(ROOT / "change.patch")], check=True, capture_output=True)
    run(["sudo", "-n", "chown", "-R", f"{USER}:{USER}", str(ROOT / "work"), str(ROOT / "home")], check=True, capture_output=True)
    run(["sudo", "-n", "chmod", "0444", str(ROOT / "change.patch")], check=True, capture_output=True)


APPLY = "git apply --whitespace=nowarn /change.patch"      # outside any repository: a plain patch, no git settings read


def check(plan: dict, patch: str, work: pathlib.Path, environ=os.environ, run=subprocess.run, popen=subprocess.Popen) -> dict:
    """The verdict on `patch` over the checkout at `work` (the plan's base): {"verdict", "said", "run", "patch_sha"}."""
    word = {"run": plan.get("run", ""), "patch_sha": hashlib.sha256(patch.encode()).hexdigest()}
    if environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        # The factory's own workflow names a GitHub-hosted runner; this stops a mistake, not an owner who edits it.
        return {**word, "verdict": "not run", "said": "This check runs only on a GitHub-hosted runner, and this one is not."}
    if not patch or len(patch.encode()) > PATCH_MOST:
        return {**word, "verdict": "not run", "said": "There was no change to check, or it was too large."}
    minutes = plan.get("minutes") if type(plan.get("minutes")) is int and 1 <= plan["minutes"] <= 30 else 10
    try:
        prepare(work, patch, run)
    except (subprocess.CalledProcessError, OSError) as e:
        return {**word, "verdict": "not run", "said": f"The sandbox could not be made ({type(e).__name__})."}
    after = plan.get("setup_after_change") is True
    if after:
        code, said = step(APPLY, False, 2, popen)
        if code != 0:
            return {**word, "verdict": "not run", "said": "The change could not be applied to the copy:\n" + said}
    if plan.get("setup"):
        code, said = step(plan["setup"], True, minutes, popen)
        if code != 0:
            return {**word, "verdict": "failed", "said": ("Setup ran out of time." if code is None else f"Setup failed (exit {code}).") + "\n" + said}
    if not after:
        code, said = step(APPLY, False, 2, popen)
        if code != 0:
            return {**word, "verdict": "not run", "said": "The change could not be applied to the copy:\n" + said}
    code, said = step(plan["run"], False, minutes, popen)
    if code == 0:
        return {**word, "verdict": "passed", "said": ""}
    return {**word, "verdict": "failed", "said": ("It ran out of time." if code is None else f"Exit {code}.") + "\n" + said}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run a built change's own check, in a sandbox, as another user.")
    parser.add_argument("--plan", required=True, help="the build job's check plan (JSON)")
    parser.add_argument("--result", required=True, help="the build job's result (JSON), for its patch")
    parser.add_argument("--work", required=True, help="a checkout of the plan's base")
    args = parser.parse_args(argv)
    try:
        plan = json.loads(pathlib.Path(args.plan).read_text(encoding="utf-8"))
        patch = json.loads(pathlib.Path(args.result).read_text(encoding="utf-8")).get("patch") or ""
    except (OSError, ValueError, AttributeError):
        plan, patch = {}, ""
    if not isinstance(plan, dict) or not isinstance(patch, str) or not isinstance(plan.get("run"), str) or not shutil.which("bwrap"):
        word = {"verdict": "not run", "said": "The check could not be read, or the sandbox is not installed.", "run": "", "patch_sha": hashlib.sha256(str(patch).encode()).hexdigest()}
    else:
        word = check(plan, patch, pathlib.Path(args.work))
    print(f"Its own check: {word['verdict']}.")
    if word["said"]:
        print(word["said"])
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"checked={json.dumps(word)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
