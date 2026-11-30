#!/usr/bin/env python3
"""The factory's API and its app, run on your own machine: see what your factory is, and what it is doing.

    python3 -m factory.app --repo OWNER/REPO [--port 8787] [--no-open]      (signed in with `gh`)

It starts a small web server on this machine only and opens the app in your browser. The app is one page; it draws
the factory's floor (what comes in, the front door every change passes, each release line with its stations) and
puts today's work on it. docs/APP.md. The app talks to the API below and to nothing else. docs/API.md.

    GET /api/v1/me                                   who is asking, and what they may do
    GET /api/v1/projects                             the projects this server answers for
    GET /api/v1/projects/OWNER/REPO/describe         what the factory is (describe.py)
    GET /api/v1/projects/OWNER/REPO/state            what it is doing now (status.py)
    GET /api/v1/projects/OWNER/REPO/history          what happened lately, as steps a picture can replay

READ ONLY. This version answers questions. It changes nothing on GitHub: there is no request that writes.

BUILT TO BE HOSTED LATER, without being hosted now. Four rules are kept so that the same app can run on a server
shared by a team, or as a service, by adding to this and not rewriting it:

  1. The app only talks to the API. The page never reads a file or a login from the machine it is shown on.
  2. Every request names its project. Here there is one, and nothing assumes there will only ever be one.
  3. Who is asking is its own step (`who`). Here it is you, with the GitHub access you already have, and you may
     look. A hosted server puts a sign-in there, and gives each person what they may do.
  4. Anything kept is kept behind one interface (`Projects`). Here answers are held in memory for five minutes,
     and what GitHub said is kept in a file of your own (kept.py), so that asking again costs almost nothing.

WHOSE WORDS. A change's title, a reviewer's summary and an issue's title are written by other people. The API hands
them on as data, and the page shows them as text: it never builds a page out of them.
"""
from __future__ import annotations

import argparse
import datetime
import http.client
import http.server
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
import urllib.error
import webbrowser

from . import __version__, config, describe, kept, review_gate, status
from . import history as kept_history

PROJECT = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}")
ROUTE = re.compile(r"/api/v1/projects/(?P<project>[^/]+/[^/]+)/(?P<what>describe|state|history|access)")
PAGE = pathlib.Path(__file__).with_name("app_page.html")
KEPT_SECONDS = 300               # how long an answer worked out from GitHub is handed out again. A reading of a busy
                                 # project is several hundred requests, and a person has 5,000 an hour for everything
LOOK = "look"                    # the one thing anybody may do in this version; deciding comes later
LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")


class NotFound(Exception):
    """This server does not answer for that project, or there is no such thing to ask for."""


class CannotAnswer(Exception):
    """The question was a fair one and could not be answered now. The message is safe to show."""


def who(headers) -> dict:
    """Who is asking, and what they may do. On your own machine that is you, and you may look.

    This is the one place a hosted server changes: it reads a sign-in from the request, and answers with that
    person and what they may do (`may`: look, and later the things a person with deciding access may do). Every
    route asks it, so a route added later cannot forget to."""
    return {"login": None, "where": "local", "may": [LOOK]}


def github_login(token: str, opener=urllib.request.urlopen) -> dict | None:
    """Whose access this is, as GitHub names them: {"login", "name"}. None when GitHub will not say. One request."""
    req = urllib.request.Request(f"{review_gate.API}/user", headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                                                       "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "factory"})
    try:
        with opener(req, timeout=30) as resp:
            found = json.loads(resp.read())
    except (OSError, ValueError, http.client.HTTPException):
        return None
    login = found.get("login") if isinstance(found, dict) else None
    return {"login": login, "name": " ".join(str(found.get("name") or "").split())[:80] or None} if isinstance(login, str) and login else None


# What a person's standing on the repository lets them do there, in GitHub's own terms. Deciding from the app
# (releasing what is held, giving a go-ahead) will be for those GitHub lets write: the app will act AS them, so
# GitHub enforces it; this only says what to expect.
STANDINGS = (("admin", "admin"), ("maintain", "write"), ("push", "write"), ("triage", "read"), ("pull", "read"))


class Projects:
    """The projects this server answers for, and the answers it is keeping. One project, on your own machine.

    The interface a hosted server keeps: `names()`, `describe(project)`, `state(project)`. Behind it there may be
    a database; here there is GitHub, asked afresh when an answer is older than KEPT_SECONDS."""

    def __init__(self, tokens: dict[str, str], clock=time.monotonic, hub=None, histories=None, start=None, whoami=None):
        # GitHub is asked through kept.KeptHub: what it said last time is kept on this machine, and it is asked only
        # whether that changed, which GitHub does not count against the login's hourly allowance.
        # What has happened is kept too (history.py), with the last reading whole: the floor shows at once when
        # the app starts, and GitHub is read behind it. A hub of the caller's own (a test's) keeps nothing on disk.
        own = hub is None            # no hub of the caller's: this is the real thing, reading GitHub with the person's access
        histories = histories or (kept_history.history_for if hub is None else lambda name: kept_history.History())
        hub = hub or (lambda name, token: kept.KeptHub(name, token, kept.store_for(name)))
        self.hubs = {name: hub(name, token) for name, token in tokens.items()}
        self.histories = {name: histories(name) for name in tokens}
        self.clock, self.kept, self.lock, self.small = clock, {}, threading.Lock(), threading.Lock()
        self.start = start or (lambda work: threading.Thread(target=work, daemon=True).start())
        # Whose access this server reads GitHub with: asked once, when first wanted.
        self.whoami = whoami or (lambda: github_login(next(iter(tokens.values()))) if own and tokens else None)
        self.me = False              # False: not asked yet
        self.afresh = set()          # projects whose next reading is waited for: the person asked for it
        self.behind = {}             # project: (when a reading behind the scenes began, why it failed or None, whether it is still going)

    def names(self) -> list[str]:
        return sorted(self.hubs)

    def forget(self, project: str) -> None:
        """Drop what is kept in memory about a project: the next question reads GitHub afresh and waits for it.
        For "Read again": the person asked."""
        with self.lock:
            self.kept = {key: held for key, held in self.kept.items() if key[0] != project}
        self.afresh.add(project)

    def _config(self, project: str) -> dict:
        gh = self.hubs[project]
        try:
            return config.parse(gh._request("GET", f"contents/{config.FILE}", accept="application/vnd.github.raw+json").decode("utf-8", "replace"))
        except config.ConfigError as e:
            raise CannotAnswer(f"The factory file cannot be used: {e}") from e

    def _ask(self, project: str, what: str, work) -> dict:
        if project not in self.hubs:
            raise NotFound(project)
        # One reading of GitHub at a time: its hourly allowance is shared. The factory's shape is one small question
        # with a lock of its own, so that drawing the building never waits behind a reading of the week's work.
        with self.lock if what == "report" else self.small:
            held = self.kept.get((project, what))
            if held and self.clock() - held[0] < KEPT_SECONDS:
                return held[1]
            gh = self.hubs[project]
            if what == "report" and hasattr(gh, "start_counting"):
                gh.start_counting()
            try:
                answer = work()
            except kept.LowAllowance as e:
                raise CannotAnswer(str(e)) from e
            except urllib.error.HTTPError as e:
                raise CannotAnswer(f"No {config.FILE} on the default branch, or the repository cannot be read with this access." if e.code == 404
                                   else f"GitHub failed on a request (HTTP {e.code}); try again shortly." if e.code >= 500
                                   else f"GitHub refused a request (HTTP {e.code}): the access may not cover this repository, or has reached its hourly limit.") from e
            except (OSError, http.client.HTTPException, json.JSONDecodeError) as e:
                raise CannotAnswer("GitHub could not be reached, or its answer could not be read.") from e
            except CannotAnswer:
                raise
            except Exception as e:  # noqa: BLE001
                raise CannotAnswer(f"The factory could not work that out ({type(e).__name__}). Try reading again.") from e
            if hasattr(gh, "store"):
                gh.store.save()
            if what == "report":
                # What THIS reading cost, kept with it: the counters go on to count the next question of any kind.
                answer = {**answer, "github": self.cost(project)}
            self.kept[(project, what)] = (self.clock(), answer)
            return answer

    def cost(self, project: str) -> dict | None:
        """What the last reading of GitHub cost, and what is left of the login's hourly allowance, as far as known."""
        gh = self.hubs.get(project)
        if gh is None or not hasattr(gh, "counts"):
            return None
        return {"last_reading": dict(gh.counts), "allowance": dict(gh.allowance) if gh.allowance else None}

    def describe(self, project: str) -> dict:
        return self._ask(project, "describe", lambda: describe.describe(self._config(project), project))

    def _read(self, project: str) -> dict:
        """Read GitHub now (or hand out a reading young enough), and add what it says happened to the kept history."""
        def work():
            report = status.gather(self.hubs[project], self._config(project), 7, keep_events=True)
            found = history(report)
            self.histories[project].add(report, found["steps"], found["changes"])
            return report
        report = self._ask(project, "report", work)
        self.histories[project].save()
        return report

    def _report(self, project: str) -> dict:
        """The status report with each change's events kept: one reading of GitHub answers both `state` and
        `history`. A reading takes a while, so nobody waits for one who need not: when there is an older reading
        (from before a restart, or one that has aged), that is handed out at once, marked `reading`, and GitHub is
        read behind it. Asking again a little later gets the new one."""
        if project not in self.hubs:
            raise NotFound(project)
        held = self.kept.get((project, "report"))
        if held and self.clock() - held[0] < KEPT_SECONDS:
            return held[1]
        old = held[1] if held else self.histories[project].reading
        if project in self.afresh or not isinstance(old, dict) or "as_of" not in old:
            self.afresh.discard(project)
            return self._read(project)
        began, failed, going = self.behind.get(project) or (None, None, False)
        if not going and (began is None or self.clock() - began >= KEPT_SECONDS):
            self.behind[project] = (self.clock(), None, True)

            def behind():
                why = None
                try:
                    self._read(project)
                except CannotAnswer as e:
                    why = str(e)
                except Exception as e:  # noqa: BLE001  a reading behind the scenes must not take the server down
                    why = f"The factory could not work that out ({type(e).__name__})."
                self.behind[project] = (self.behind[project][0], why, False)
            self.start(behind)
            held = self.kept.get((project, "report"))    # a `start` that ran it there and then has it already
            if held and self.clock() - held[0] < KEPT_SECONDS:
                return held[1]
        began, failed, going = self.behind[project]
        return {**old, "reading": going, "reading_failed": failed}

    def login(self) -> dict | None:
        if self.me is False:
            try:
                self.me = self.whoami()
            except Exception:  # noqa: BLE001  not knowing who is asking must not stop anybody looking
                self.me = None
        return self.me

    def access(self, project: str) -> dict:
        """What the person this server reads GitHub as may do on a project, as GitHub says: `standing` is admin,
        write, read or none. Nothing can be decided from the app yet, so `may` is still only looking;
        `could_decide` says whether GitHub would let them once the app can act."""
        def work():
            said = self.hubs[project].get("")
            rights = said.get("permissions") if isinstance(said, dict) and isinstance(said.get("permissions"), dict) else {}
            standing = next((to for key, to in STANDINGS if rights.get(key) is True), "none")
            me = self.login() or {}
            return {"project": project, "login": me.get("login"), "name": me.get("name"), "standing": standing, "may": [LOOK],
                    "could_decide": standing in ("admin", "write")}
        return self._ask(project, "access", work)

    def state(self, project: str) -> dict:
        report = self._report(project)
        strip = lambda changes: [{k: v for k, v in c.items() if k != "events"} for c in changes]      # noqa: E731
        # The words for where an open change stands are the report's own; the page shows them, it does not coin them.
        return {**report, "open": strip(report["open"]), "accepted": strip(report["accepted"]), "closed": strip(report["closed"]),
                "stands": [{"id": key, "label": label} for key, label in status.STANDS]}

    def history(self, project: str) -> dict:
        report = self._report(project)
        return {**self.histories[project].answer(report), "reading": bool(report.get("reading"))}


# What a change's event means for where it is on the floor. The page moves a crate by these words alone.
STEPS = {("change.opened", None): "opened", ("change.updated", None): "new_version", ("change.merged", None): "merged", ("change.closed", None): "closed"}


def history(report: dict) -> dict:
    """What happened in the report's window, oldest first, as steps a picture can replay: each says when, which
    change or line, and what (`step`). Worked out from the same events the report was (events.py). This is one
    reading's worth; history.py adds it to what earlier readings gave, and adds the hoppers and the bin."""
    steps, changes = [], {}
    for change in report["open"] + report["accepted"] + report["closed"]:
        changes[change["number"]] = {"title": change.get("title") or "", "url": change.get("url"), "item": change.get("item")}
        for e in change.get("events") or []:
            step = STEPS.get((e.get("type"), None))
            if e.get("type") == "station.finished":
                tests = status.events.is_checks(e)
                step = {"pass": "tests_passed" if tests else "review_passed", "failed": "tests_failed", "sent_back": "sent_back",
                        "skipped": "review_passed"}.get(e.get("outcome"))
            if step:
                actor = e.get("actor") or {}
                steps.append({"when": e["time"], "change": change["number"], "step": step,
                              "by": "the automatic reviewer" if step in ("review_passed", "sent_back") and actor.get("kind") == "agent"
                              else "a person" if actor.get("kind") == "person" else None})
        if change.get("ended") and not any(s["change"] == change["number"] and s["step"] in ("merged", "closed") for s in steps):
            steps.append({"when": change["ended"], "change": change["number"], "step": "merged" if change in report["accepted"] else "closed", "by": None})
    for line in report.get("lines") or []:
        for item in line.get("recent") or []:
            steps.append({"when": item["when"], "line": line["line"], "step": item["what"], "carries": item.get("carries") or [],
                          "by": "a person" if item.get("by_hand") else None, "why": item.get("why"), "station": item.get("station")})
    steps.sort(key=lambda s: s["when"])
    return {"from": steps[0]["when"] if steps else report["as_of"], "to": report["as_of"], "days": report["days"], "steps": steps, "changes": changes,
            "kept": False}


def answer(projects: Projects, path: str, headers) -> tuple[int, dict]:
    """(status, body) for a GET of an API path. Every route asks who is asking first."""
    asker = who(headers)
    if LOOK not in asker["may"]:
        return 403, {"error": "You may not look at this."}
    path, _, query = path.partition("?")
    path = path.rstrip("/")
    if path == "/api/v1/me":
        me = (projects.login() or {}) if asker["where"] == "local" else {}      # on your own machine, you are whoever the GitHub access is
        return 200, {**asker, "login": asker["login"] or me.get("login"), "name": me.get("name"), "factory_version": __version__, "read_only": True}
    if path == "/api/v1/projects":
        return 200, {"projects": [{"id": name} for name in projects.names()]}
    route = ROUTE.fullmatch(path)
    if not route or not PROJECT.fullmatch(route["project"]):
        return 404, {"error": "There is nothing at that address."}
    try:
        if query == "fresh=1" and route["what"] == "state":     # the page's "Read again": the person asked for it
            projects.forget(route["project"])
        body = getattr(projects, route["what"])(route["project"])
    except NotFound:
        return 404, {"error": "This server does not answer for that project."}
    except CannotAnswer as e:
        return 503, {"error": str(e)}
    return 200, body


def handler(projects: Projects, page: bytes):
    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "factory"

        def _send(self, code: int, kind: str, body: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            # The page runs its own script and styles and fetches only from this server.
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):                                # noqa: N802
            # This server is for the machine it runs on. A page on another site that names this address is turned away.
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].lower()
            if host not in LOCAL_HOSTS:
                return self._send(403, "text/plain; charset=utf-8", b"This server answers on this machine only.\n")
            if self.path.split("?", 1)[0] in ("/", "/index.html"):
                return self._send(200, "text/html; charset=utf-8", page)
            code, body = answer(projects, self.path, self.headers)
            self._send(code, "application/json; charset=utf-8", json.dumps(body).encode())

        def log_message(self, *args):                    # quiet: the terminal is for the address and for failures
            pass
    return Handler


def find_token(environ, run=subprocess.run) -> str:
    """The GitHub access to read with: GITHUB_TOKEN, or the one `gh` is signed in with. Never printed."""
    token = environ.get("GITHUB_TOKEN") or ""
    if not token:
        try:
            token = run(["gh", "auth", "token"], capture_output=True, text=True, timeout=20).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            token = ""
    return token if re.fullmatch(r"[!-~]+", token) else ""


def find_project(environ, run=subprocess.run) -> str:
    """OWNER/REPO: GITHUB_REPOSITORY, or the `origin` of the checkout this was started in."""
    named = environ.get("GITHUB_REPOSITORY") or ""
    if not named:
        try:
            url = run(["git", "remote", "get-url", "origin"], capture_output=True, text=True, timeout=20).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            url = ""
        found = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?/?$", url)
        named = found.group(1) if found else ""
    return named if PROJECT.fullmatch(named) else ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="See your factory: its lines, and what is on them now. Runs on this machine only.")
    parser.add_argument("--repo", default="", help="OWNER/REPO (default: GITHUB_REPOSITORY, or this checkout's origin)")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--no-open", action="store_true", help="do not open the browser")
    args = parser.parse_args(argv)
    project = args.repo if PROJECT.fullmatch(args.repo or "") else find_project(os.environ)
    token = find_token(os.environ)
    if not project:
        print("Which project? Give --repo OWNER/REPO, or run this inside a checkout of it.", file=sys.stderr)
        return 2
    if not token:
        print("No GitHub access found: sign in with `gh auth login`, or set GITHUB_TOKEN to a token that can read the repository.", file=sys.stderr)
        return 2
    try:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler(Projects({project: token}), PAGE.read_bytes()))
    except OSError:
        print(f"Port {args.port} is in use on this machine: give another with --port.", file=sys.stderr)
        return 2
    address = f"http://127.0.0.1:{args.port}/"
    print(f"The factory app for {project} is at {address}  (this machine only; Ctrl-C stops it)")
    print(f"Started {datetime.datetime.now().strftime('%H:%M')}. It reads GitHub with your access and changes nothing.")
    if not args.no_open:
        threading.Timer(0.4, lambda: webbrowser.open(address)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
