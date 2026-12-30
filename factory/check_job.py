"""A built change's own check, run before its pull request is opened (v0.134.0; docs/BUILDER.md, "Its own check,
before the pull request"). This runs in the builder workflow's `check` jobs, which hold `contents: read` and
nothing else: no secret, no write token, no identity token, no cache.

The project's commands (`builder.check` in the default branch's factory file, read by the build job before the model
changed anything, and handed here in the check plan) run as another user, in a sandbox (bubblewrap), over a copy of
the checkout:

    the default branch's commit, copied, its .git left out  ->  setup, WITH the network  ->  the network cut  ->  the
    change's own files put in (for a new version of a change, its earlier commits too) and the build job's patch
    applied  ->  run, with the network cut

So setup with the network only ever runs on the default branch's own files: nothing the change wrote is run while
the network is there. (`setup_after_change: true` puts the change in before setup instead, for a change that adds
what setup installs; the guide says what that gives away.)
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
    wall += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--bind", str(ROOT / "work"), "/work", "--bind", str(ROOT / "home"), "/home/check"]
    if not network:
        # The change's tree, its patch and the lists of files are in view only once the network is cut.
        wall += [*[a for n in ("change.patch", "old.list", "new.list") for a in ("--ro-bind", str(ROOT / n), f"/{n}")], "--ro-bind", str(ROOT / "next"), "/next"]
    wall += ["--chdir", "/work", "--", "/bin/bash", "-c", command]
    return ["sudo", "-n", "-u", USER, "--", "timeout", "-s", "KILL", f"{minutes * 60}s", *wall]


TAIL_BYTES = 64_000              # of a command's output, only the last this many bytes are ever held


def tail(process: subprocess.Popen, seconds: int) -> tuple[int | None, str]:
    """(the exit status, or None when it ran out of time; the last LINES lines of its output, at most SAID_MOST).
    Read in bounded pieces, keeping only the last TAIL_BYTES: one endless line cannot outgrow it, and the deadline is
    looked at after every piece."""
    kept, ends, out = bytearray(), time.monotonic() + seconds + 30, process.stdout
    read = out.read1 if hasattr(out, "read1") else out.read
    while time.monotonic() <= ends:
        piece = read(65536)
        if not piece:
            break
        kept += piece
        del kept[:-TAIL_BYTES]
    try:
        code = process.wait(timeout=max(1, ends - time.monotonic()))
    except subprocess.TimeoutExpired:
        code = None
    out.close()
    lines = bytes(kept).decode("utf-8", "replace").splitlines()[-LINES:]
    text = failed_output.clean("\n".join(line[-4000:] for line in lines))
    return code, text[-SAID_MOST:]


KILLED = (124, 137)              # what `timeout` gives back for a command it ended (137: killed, as -s KILL does)


def step(command: str, network: bool, minutes: int, popen=subprocess.Popen, clock=time.monotonic) -> tuple[int | None, str]:
    """(the exit status, or None when it was ended at its time limit; its last lines)."""
    began = clock()
    process = popen(sandbox(command, network, minutes), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    code, said = tail(process, minutes * 60)
    if code in KILLED and clock() - began >= minutes * 60 - 2:
        code = None                                      # ended by `timeout` at the limit: it ran out of time
    return code, said


def tracked(tree: pathlib.Path, run=subprocess.run) -> bytes:
    """The files git tracks in a checkout of ours (before any of the project's code has run), NUL-separated."""
    return run(["git", "-C", str(tree), "ls-files", "-z"], check=True, capture_output=True).stdout


def prepare(work: pathlib.Path, patch: str, run=subprocess.run, setup: pathlib.Path | None = None) -> None:
    """The user; the copy setup runs on (`setup`: the default branch's commit; else `work`), without .git, so the
    project's setup finds no git settings of ours to plant a command in; the change's own tree (`work`), read-only to
    the sandbox at /next, with the lists of both trees' files; a home of its own; and the patch, read-only."""
    setup = setup or work
    if run(["id", "-u", USER], capture_output=True).returncode != 0:
        run(["sudo", "-n", "useradd", "--system", "--no-create-home", "--shell", "/usr/sbin/nologin", USER], check=True, capture_output=True)
    run(["sudo", "-n", "rm", "-rf", str(ROOT)], check=True, capture_output=True)
    run(["sudo", "-n", "mkdir", "-p", str(ROOT / "home")], check=True, capture_output=True)
    run(["sudo", "-n", "cp", "-a", str(setup), str(ROOT / "work")], check=True, capture_output=True)
    run(["sudo", "-n", "cp", "-a", str(work), str(ROOT / "next")], check=True, capture_output=True)
    held = pathlib.Path(os.environ.get("RUNNER_TEMP") or "/tmp")
    for name, data in (("change.patch", patch.encode()), ("old.list", tracked(setup, run)), ("new.list", tracked(work, run))):
        (held / f"factory-{name}").write_bytes(data)
        run(["sudo", "-n", "cp", str(held / f"factory-{name}"), str(ROOT / name)], check=True, capture_output=True)
    for tree in ("work", "next"):
        run(["sudo", "-n", "rm", "-rf", str(ROOT / tree / ".git")], check=True, capture_output=True)
    run(["sudo", "-n", "chown", "-R", f"{USER}:{USER}", str(ROOT / "work"), str(ROOT / "home")], check=True, capture_output=True)
    run(["sudo", "-n", "chmod", "-R", "a+rX,go-w", str(ROOT / "next")], check=True, capture_output=True)
    run(["sudo", "-n", "chmod", "0444", *(str(ROOT / n) for n in ("change.patch", "old.list", "new.list"))], check=True, capture_output=True)


# The change put in, inside the sandbox with the network cut, as the project's user: the default branch's tracked
# files taken out, the change's tree's tracked files put in (what setup made beside them stays), then the patch,
# outside any repository (a plain patch, no git settings read). For a new build the two trees are the same commit.
APPLY = ("xargs -0 -r rm -f -- < /old.list && tar -C /next --null -T /new.list -cf - | tar -C /work -xf - "
         "&& git apply --whitespace=nowarn /change.patch")


# ── pictures of the change (v0.135.0; docs/BUILDER.md, "Pictures of the change") ────────────────────────────────
# Taken in the same sandbox, as the project's user, with the network cut, by the image's own Chrome: the default
# branch's app before the change goes in, and the change's after. Each picture is checked from outside the project's
# processes, after they have ended: a regular file, not a link, a PNG by its header, within the size and the
# dimensions. Anything else is dropped. Kept only as an Actions artifact of the run, never in the project's history.
PICTURES_MOST = 12               # pictures in all: six pages, before and after
PICTURE_BYTES = 1_000_000        # each
PICTURE_SIZE = (1280, 800)       # each, in pixels, as taken
PAGE_SECONDS = 30                # each page's picture is given up after this long
PNG = b"\x89PNG\r\n\x1a\n"
SHOTS = "/home/check/shots"
BROWSER = "google-chrome"


BUILD_FAILED, UNANSWERED_CODE = 10, 11      # what a round's own script exits with: its build failed; the app never answered
ROUND_WHY = {BUILD_FAILED: "build", UNANSWERED_CODE: "answer"}     # (builder.MISSING_WORDS says each in words)


def capture_script(show: dict, when: str) -> str:
    """The commands, run in the sandbox: build the app (in each round, so that "after" is the change's own build),
    start it, wait for it to answer, take each page, end it. The round's exit says how it went: 0 pictures taken,
    BUILD_FAILED, UNANSWERED_CODE; anything else, or no exit (its time ran out), is a round that could not be taken."""
    import shlex
    pages = " ".join(shlex.quote(p) for p in show["pages"][:6])
    chrome = (f"timeout -s KILL {PAGE_SECONDS}s {BROWSER} --headless=new --no-sandbox --disable-gpu --no-first-run --disable-dev-shm-usage "
              f"--hide-scrollbars --window-size={PICTURE_SIZE[0]},{PICTURE_SIZE[1]} --virtual-time-budget=5000")
    build = f"{{ ( {show['build']} ) >/tmp/build.log 2>&1 || exit {BUILD_FAILED}; }}; " if show.get("build") else ""
    return (f"mkdir -p {SHOTS} && {build}( {show['start']} ) >/tmp/app.log 2>&1 & answered=0; "
            f"for i in $(seq 1 60); do curl -s -o /dev/null --max-time 2 {shlex.quote(show['at'])} && {{ answered=1; break; }}; sleep 1; done; "
            f"if [ $answered != 1 ]; then kill %1 2>/dev/null; exit {UNANSWERED_CODE}; fi; "
            f"n=0; for page in {pages}; do n=$((n+1)); {chrome} --user-data-dir=/tmp/chrome-{when}-$n "
            f"--screenshot={SHOTS}/{when}-$n.png {shlex.quote(show['at'])}\"$page\" >/dev/null 2>&1; done; kill %1 2>/dev/null; exit 0")


def same_pictures(into: pathlib.Path, taken: list[str]) -> bool:
    """Is every "after" picture byte for byte its "before" picture (and there is at least one such pair)?"""
    pairs = [(f"before-{n}.png", f"after-{n}.png") for n in range(1, 7) if f"before-{n}.png" in taken and f"after-{n}.png" in taken]
    try:
        return bool(pairs) and all((into / a).read_bytes() == (into / b).read_bytes() for a, b in pairs)
    except OSError:
        return False


def png_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) of a PNG by its header and its first chunk (IHDR), or None when it is not one."""
    if len(data) < 24 or data[:8] != PNG or data[12:16] != b"IHDR":
        return None
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def collect(when: str, count: int, into: pathlib.Path) -> list[str]:
    """The pictures `when` (before, after) the sandbox left, checked from outside it after every one of its
    processes has ended, copied into `into`: their names."""
    kept = []
    try:
        shots = os.open(str(ROOT / "home" / "shots"), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return kept
    try:
        for n in range(1, count + 1):
            name = f"{when}-{n}.png"
            try:
                # Never blocks: a pipe (FIFO) opens at once with O_NONBLOCK, and is then refused as not a regular file,
                # as a device or a folder is.
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=shots)
            except OSError:
                continue                                 # not there, or a link: no picture
            try:
                if not stat_regular(fd):
                    continue
                data = b""
                while len(data) <= PICTURE_BYTES:        # bounded: at most one byte past the limit is ever read
                    piece = os.read(fd, PICTURE_BYTES + 1 - len(data))
                    if not piece:
                        break
                    data += piece
            finally:
                os.close(fd)
            size = png_size(data)
            if len(data) > PICTURE_BYTES or size is None or size[0] > PICTURE_SIZE[0] or size[1] > PICTURE_SIZE[1]:
                continue                                 # not a PNG of the size asked for: dropped
            into.mkdir(parents=True, exist_ok=True)
            (into / name).write_bytes(data)
            kept.append(name)
    finally:
        os.close(shots)
    return kept


def stat_regular(fd: int) -> bool:
    import stat
    return stat.S_ISREG(os.fstat(fd).st_mode)


def pictures(plan: dict, when: str, popen=subprocess.Popen, run=subprocess.run) -> tuple[list[str], str | None]:
    """Takes the pages `when`, in the sandbox with the network cut: (the names of the pictures kept, or why there are
    none: its build failed, the app did not answer, or the round could not be taken). What the round left is then
    taken out of the sandbox's reach, so nothing of the change's can copy over it or leave a mark of its own."""
    show = plan.get("show")
    if not isinstance(show, dict):
        return [], None
    code, _ = step(capture_script(show, when), False, show.get("minutes", 3), popen)
    kept = collect(when, min(len(show["pages"]), PICTURES_MOST // 2), picture_folder()) if code == 0 else []
    try:
        run(["sudo", "-n", "rm", "-rf", str(ROOT / "home" / "shots")], check=True, capture_output=True)
    except (subprocess.CalledProcessError, OSError):
        pass
    if code == 0:
        return kept, None if kept else "none"
    return [], ROUND_WHY.get(code, "taken")


def picture_folder() -> pathlib.Path:
    return pathlib.Path(os.environ.get("RUNNER_TEMP") or "/tmp") / "factory-pictures"


def re_sha(value) -> bool:
    return isinstance(value, str) and len(value) == 40 and all(c in "0123456789abcdef" for c in value)


def check(plan: dict, patch: str, work: pathlib.Path, environ=os.environ, run=subprocess.run, popen=subprocess.Popen, setup: pathlib.Path | None = None) -> dict:
    """The verdict on `patch` over the checkout at `work` (the plan's base): {"verdict", "said", "run", "patch_sha"}."""
    word = {"run": plan.get("run", ""), "patch_sha": hashlib.sha256(patch.encode()).hexdigest()}
    if environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        # The factory's own workflow names a GitHub-hosted runner; this stops a mistake, not an owner who edits it.
        return {**word, "verdict": "not run", "said": "This check runs only on a GitHub-hosted runner, and this one is not."}
    if not patch or len(patch.encode()) > PATCH_MOST:
        return {**word, "verdict": "not run", "said": "There was no change to check, or it was too large."}
    minutes = plan.get("minutes") if type(plan.get("minutes")) is int and 1 <= plan["minutes"] <= 30 else 10
    try:
        prepare(work, patch, run, setup)
    except (subprocess.CalledProcessError, OSError) as e:
        return {**word, "verdict": "not run", "said": f"The sandbox could not be made ({type(e).__name__})."}
    # One command of ours, in the very sandbox each step will use: if the sandbox cannot start, nothing of the project's
    # was judged, and the verdict says "not run", never "failed" (so no further build is asked for).
    for network in ([True] if plan.get("setup") else []) + [False]:
        code, said = step("true", network, 1, popen)
        if code != 0:
            return {**word, "verdict": "not run", "said": "The sandbox could not start on this runner" + (" (with the network)" if network else "") + ", so nothing was checked.\n" + said}
    after = plan.get("setup_after_change") is True
    if plan.get("setup") and not after and not re_sha(plan.get("setup_base")):
        # The default branch's commit could not be told: setup is not run with the network on any other tree.
        return {**word, "verdict": "not run", "said": "The default branch's commit could not be told, so setup was not run with the network."}
    if after:
        code, said = step(APPLY, False, 2, popen)
        if code != 0:
            return {**word, "verdict": "not run", "said": "The change could not be applied to the copy:\n" + said}
    if plan.get("setup"):
        code, said = step(plan["setup"], True, minutes, popen)
        if code != 0:
            return {**word, "verdict": "failed", "said": ("Setup ran out of time." if code is None else f"Setup failed (exit {code}).") + "\n" + said}
    show = plan.get("show") if isinstance(plan.get("show"), dict) else None
    if show and not after and not re_sha(plan.get("setup_base")):
        show = None                                      # the default branch's commit not told: no setup with the network, so no pictures
    if show and show.get("setup"):
        step(show["setup"], True, minutes, popen)        # what the app needs, on the same tree as setup (its failure: no pictures)
    # The default branch's app, before the change goes in; what it left is out of the change's reach before it goes in.
    taken, why = pictures({**plan, "show": show}, "before", popen, run) if show and not after else ([], None)
    missing = {"before": why} if why else {}
    if not after:
        code, said = step(APPLY, False, 2, popen)
        if code != 0:
            return {**word, "verdict": "not run", "said": "The change could not be applied to the copy:\n" + said}
    code, said = step(plan["run"], False, minutes, popen)
    if show:
        more, why = pictures({**plan, "show": show}, "after", popen, run)
        taken += more
        missing.update({"after": why} if why else {})
    attempt = plan.get("attempt") if type(plan.get("attempt")) is int and 1 <= plan["attempt"] <= 3 else 1
    same = not missing and same_pictures(picture_folder(), taken)
    pics = {"pictures": {"name": f"factory-pictures-{attempt}-" + word["patch_sha"][:16], "pages": show["pages"], "files": taken,
                         **({"same": True} if same else {}), **({"missing": missing} if missing else {})}} if show and (taken or missing) else {}
    if code == 0:
        return {**word, **pics, "verdict": "passed", "said": ""}
    return {**word, **pics, "verdict": "failed", "said": ("It ran out of time." if code is None else f"Exit {code}.") + "\n" + said}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run a built change's own check, in a sandbox, as another user.")
    parser.add_argument("--plan", required=True, help="the build job's check plan (JSON)")
    parser.add_argument("--result", required=True, help="the build job's result (JSON), for its patch")
    parser.add_argument("--work", required=True, help="a checkout of the plan's base")
    parser.add_argument("--setup", default=None, help="a checkout of the default branch's commit the build began from (the plan's setup_base)")
    args = parser.parse_args(argv)
    try:
        plan = json.loads(pathlib.Path(args.plan).read_text(encoding="utf-8"))
        patch = json.loads(pathlib.Path(args.result).read_text(encoding="utf-8")).get("patch") or ""
    except (OSError, ValueError, AttributeError):
        plan, patch = {}, ""
    if not isinstance(plan, dict) or not isinstance(patch, str) or not isinstance(plan.get("run"), str) or not shutil.which("bwrap"):
        word = {"verdict": "not run", "said": "The check could not be read, or the sandbox is not installed.", "run": "", "patch_sha": hashlib.sha256(str(patch).encode()).hexdigest()}
    else:
        word = check(plan, patch, pathlib.Path(args.work), setup=pathlib.Path(args.setup) if args.setup else None)
    # Only the verdict is printed: the project's output goes nowhere but the job's output for the record job (where
    # the runner reads no workflow commands), so nothing it prints can speak to the runner as `::` lines do.
    print(f"Its own check: {word['verdict']}.")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"checked={json.dumps(word)}\npictures={(word.get('pictures') or {}).get('name', '')}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
