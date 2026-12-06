#!/usr/bin/env python3
"""Remake the pictures of the floor on the sites: the factory app's own page, in the Transit theme, drawing a made-up
factory. See docs/SITES.md.

    .venv/bin/python site/pictures.py [--chrome PATH] [--port 8805]

It serves the app's page (factory/app_page.html, as the app puts the Transit theme on it) on 127.0.0.1, answering the
page's questions with a made-up factory written here, not with anything read from GitHub. Then it has Google Chrome
(or Chromium), with no window and a profile of its own that is thrown away, photograph the floor at twice the size, once
light and once dark, into site/src/pictures/. Nothing is fetched from anywhere else. Run it again when the drawing
changes, look at the two files, and commit them; the builder does the rest.
"""
from __future__ import annotations

import argparse
import http.server
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from factory import app, config, describe, themes  # noqa: E402

OUT = HERE / "src" / "pictures"
REPO = "your-org/web-app"                           # made up, as is everything about this factory
WIDTH = 1440                                         # the window the page is drawn in
TOP, HEIGHT, LEFT, RIGHT = 100, 719, 40, 16         # the part kept: from under its header, the map and the playback bar, with an even margin each side
SCALE = 2                                            # photographed at twice the size, for sharp screens; the builder halves it again for the page
CHROMES = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser")

FACTORY = f"""
spec: factory/0.1
factory: web-app
building: {REPO}
branch: main
intake:
  - station: testing
    uses: checks
    require: [tests]
  - station: qa
    uses: independent-review
    standard: docs/REVIEW_STANDARD.md
hoppers:
  - id: ideas
    label: idea
  - id: bugs
    label: bug
    pick_up: agent
bin:
  label: factory-bin
lines:
  - id: api
    feeds: [api/**]
    workflow: deploy-api.yml
    stations:
      - staging
      - gate:
          unattended: false
          hold_when:
            - risk: high
      - production
  - id: website
    feeds: [web/**]
    workflow: deploy-web.yml
    stations:
      - build
      - preview
      - gate:
          unattended: false
          hold_when:
            - risk: high
      - publish
  - id: docs
    feeds: [docs/**]
    workflow: docs.yml
    stations:
      - build
      - publish
"""


def at(hm: str) -> str:
    return f"2026-12-05T{hm}:00Z"


def change(n: int, title: str, **more) -> dict:
    return {"number": n, "title": title, "url": f"https://github.com/{REPO}/pull/{n}", "draft": False, "author": "your-name", "sent_back": 0, "item": None, **more}


def floor() -> dict[str, dict]:
    """What the page asks for, by the last part of its address: the factory, how it stands at ten o'clock, and the
    hour before."""
    shape = describe.describe(config.parse(FACTORY), REPO)
    opened = [change(130, "Show prices with tax", stands="quiet", tests=None, since=at("09:50")),
              change(131, "Faster search results", stands="quiet", tests=None, since=at("09:52")),
              change(133, "Tidy the sign-up form", stands="waiting", tests="passed", since=at("09:40")),
              change(134, "Paging for the order list", stands="waiting", tests="passed", since=at("09:42")),
              change(141, "Change how refunds are paid", stands="person", tests="passed", since=at("09:44")),
              change(143, "Cache the product images", stands="sent_back", tests="passed", sent_back=1, since=at("09:46")),
              change(145, "Retry failed webhooks", stands="ready", tests="passed", clashes=False, since=at("09:47")),
              change(150, "A new settings page", stands="quiet", tests=None, draft=True, since=at("09:58"))]

    def batch(n, start):
        return {"waiting": n, "at_most": 6, "oldest_hours": 1.5, "no_longer_than": 4, "why": "waiting", "words": "waiting for its batch",
                "changes": [{"number": start + i, "title": f"Merged change {start + i}", "waited_hours": 1.5 - i / 10, "by": "@your-name"} for i in range(n)]}
    lines = [{"line": "api", "stopped_by": [], "released": 4, "held": 1, "undone": 0, "failed": 0, "batch": batch(3, 60),
              "last_released": {"ago": "2 hours", "carries": [40, 41], "by_hand": False},
              "now": {"what": "held", "ago": "35 min", "carries": [59], "why": "a high-risk change is in the release"}},
             {"line": "website", "stopped_by": [], "released": 6, "held": 0, "undone": 0, "failed": 0, "batch": batch(2, 66),
              "last_released": {"ago": "15 min", "carries": [120, 121], "by_hand": False}, "now": None},
             {"line": "docs", "stopped_by": [], "released": 9, "held": 0, "undone": 0, "failed": 0,
              "last_released": {"ago": "12 min", "carries": [57, 122], "by_hand": False}, "now": None}]
    state = {"repository": REPO, "as_of": at("10:00"), "days": 7, "open": opened, "accepted": [change(59, "Rate limits for the API", ended=at("09:20"))], "closed": [],
             "lines": lines, "unattended": None, "github": {"last_reading": {"paid": 11}, "allowance": {"remaining": 4870, "limit": 5000}},
             "hoppers": {"hoppers": [{"id": "ideas", "waiting": [{"number": 201, "title": "Gift cards", "since": at("08:00"), "start": False, "why": "no go-ahead yet", "building": None},
                                                                 {"number": 204, "title": "Dark mode", "since": at("08:40"), "start": False, "why": "no go-ahead yet", "building": None}]},
                                     {"id": "bugs", "waiting": [{"number": 202, "title": "Footer overlaps on phones", "since": at("09:00"), "building": None}]}],
                         "bin": {"items": [{"number": 109, "title": "Rewrite the checkout", "change": True, "kind": "stuck", "why": "failed three times", "since": at("09:37"), "waited": "23 min"}]}}}
    steps = []

    def step(hm, **more):
        steps.append({"when": at(hm), **more})
    for i, n in enumerate((120, 121, 122)):
        step(f"09:0{1 + i}", change=n, step="opened"); step(f"09:{10 + i}", change=n, step="tests_passed")
        step(f"09:{20 + i}", change=n, step="review_passed"); step(f"09:{30 + i}", change=n, step="merged")
    step("09:05", change=143, step="opened"); step("09:11", change=143, step="tests_passed")
    step("09:30", change=143, step="sent_back", by="the automatic reviewer"); step("09:41", change=143, step="new_version"); step("09:46", change=143, step="tests_passed")
    step("09:09", change=109, step="opened"); step("09:15", change=109, step="tests_failed"); step("09:37", change=109, step="binned", why="failed three times")
    step("09:20", change=59, step="merged"); step("09:25", line="api", step="held", carries=[59], why="a high-risk change is in the release")
    step("09:20", change=52, step="merged"); step("09:20", line="website", step="released", carries=[52])
    step("08:00", line="api", step="released", carries=[40, 41]); step("08:10", line="website", step="released", carries=[50])
    step("08:20", line="docs", step="released", carries=[55]); step("09:15", change=123, step="merged")
    step("09:45", line="website", step="released", carries=[120, 121]); step("09:48", line="docs", step="released", carries=[57, 122])
    steps.sort(key=lambda s: s["when"])
    titles = {c["number"]: c["title"] for c in opened}
    history = {"from": steps[0]["when"], "to": at("10:00"), "days": 7, "steps": steps, "requests": {}, "kept": True,
               "changes": {str(n): {"title": titles.get(n, f"Change {n}"), "url": f"https://github.com/{REPO}/pull/{n}", "item": None, "author": "your-name"} for n in range(40, 160)}}
    return {"me": {"login": "your-name", "may": []}, "projects": {"projects": [{"id": REPO}]},
            f"projects/{REPO}/access": {"login": "your-name", "standing": "write", "may": []},
            f"projects/{REPO}/describe": shape, f"projects/{REPO}/state": state, f"projects/{REPO}/history": history}


# The page photographed is the app's page inside a frame of the kept size, moved so the part kept is what shows, on
# the theme's own floor colour.
FRAME = ('<!doctype html><meta charset="utf-8"><style>html,body{{margin:0;overflow:hidden;background:{floor}}}'
         'iframe{{display:block;border:0;width:{width}px;height:{height}px;margin:-{top}px 0 0 -{left}px;color-scheme:{scheme}}}</style><iframe src="/floor"></iframe>')


def frame(scheme: str, spare: int = 0) -> bytes:
    """The frame for one colour scheme; `spare` makes the page that much taller below the part kept (site/clip.py
    moves the page in its frame, and needs the room)."""
    floor = next(t for t in themes.load()["themes"] if t["name"] == "transit")[scheme]["floor"]
    return FRAME.format(floor=floor, width=WIDTH, height=TOP + HEIGHT + spare, top=TOP, left=LEFT, scheme=scheme).encode()


def serve(port: int, answers: dict | None = None, page: bytes | None = None, spare: int = 0) -> http.server.ThreadingHTTPServer:
    """Serve the frame, the app's page in the Transit theme (or `page`) and the made-up factory's answers (or
    `answers`: site/clip.py serves its own, and asks for `spare` room in the frame) on 127.0.0.1."""
    page = themes.page_for(app.PAGE.read_bytes(), "transit") if page is None else page
    answers = floor() if answers is None else answers

    class Answer(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, kind: str, body: bytes, code: int = 200):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path in ("/frame/light", "/frame/dark"):
                return self.send("text/html; charset=utf-8", frame(path[7:], spare))
            if path == "/floor":
                return self.send("text/html; charset=utf-8", page)
            if path.startswith("/fonts/") and path[7:] in app.FONT_FILES:
                return self.send("font/woff2", (app.FONTS / path[7:]).read_bytes())
            if path.startswith("/api/v1/") and path[8:] in answers:
                return self.send("application/json", json.dumps(answers[path[8:]]).encode())
            self.send("text/plain", b"not here", 404)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Answer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def chrome(given: str | None) -> str:
    for name in ([given] if given else CHROMES):
        found = shutil.which(name) or (name if pathlib.Path(name).is_file() else None)
        if found:
            return found
    raise SystemExit("No Google Chrome or Chromium found: say where it is with --chrome.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Photograph the Transit floor of a made-up factory for the sites.")
    parser.add_argument("--chrome", help="the Chrome or Chromium program (default: looked for)")
    parser.add_argument("--port", type=int, default=8805, help="the port on 127.0.0.1 it serves the page on while it works (default 8805)")
    args = parser.parse_args(argv)
    browser = chrome(args.chrome)
    server = serve(args.port)
    OUT.mkdir(exist_ok=True)
    try:
        for scheme in ("light", "dark"):
            target = OUT / f"transit-{scheme}.png"
            with tempfile.TemporaryDirectory() as profile:
                subprocess.run([browser, "--headless", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
                                f"--user-data-dir={profile}", f"--window-size={WIDTH - LEFT + RIGHT},{HEIGHT}", f"--force-device-scale-factor={SCALE}",
                                "--force-prefers-reduced-motion", "--virtual-time-budget=8000", f"--blink-settings=preferredColorScheme={0 if scheme == 'dark' else 1}",
                                *(["--force-dark-mode"] if scheme == "dark" else []), f"--screenshot={target}", f"http://127.0.0.1:{args.port}/frame/{scheme}"],
                               check=True, capture_output=True, timeout=120)
            print(f"{target}: {target.stat().st_size // 1024} KB")
    finally:
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
