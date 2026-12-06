#!/usr/bin/env python3
"""Remake the clip of the floor on the .org: a short, silent, looping recording of the factory app's own page, in the
Transit theme, light, replaying the made-up factory's morning. See docs/SITES.md.

    .venv/bin/python site/clip.py [--chrome PATH] [--port 8806] [--ffmpeg PATH] [--frames DIR]

It serves the same page and the same made-up factory as site/pictures.py, on 127.0.0.1, with the factory's history
told so that one morning shows everything a change can meet: changes riding along the lines, one going round the
rework loop, one held at a gate for a person and then released, releases reaching Live. Then it has Google Chrome (or
Chromium), with no window and a profile of its own that is thrown away, play that history on the page's own playback
bar, as a person would: from the floor as it is now (the still picture), back to nine o'clock, Play at the "fast"
speed, and "Now" at the end, so the clip ends where it began.

Nothing is recorded in real time. The page is given a clock of its own that only this script moves: each frame,
the clock goes on by exactly one frame's time, the page's timers and animation frames run as they fall due, and its
animations are set to that moment; then the frame is photographed. So the same page gives the same frames, smooth
and complete, however busy the machine is. ffmpeg (found by itself, or --ffmpeg) makes the frames into an MP4
(H.264) in site/src/clips/, with no sound, nothing about where, when or with what it was made, and its index first
so that it starts playing before it has all arrived. The stills need no ffmpeg; this script does, and says so.
Nothing is fetched from anywhere else.
"""
from __future__ import annotations

import argparse
import base64
import datetime
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build  # noqa: E402
import pictures  # noqa: E402
from pictures import REPO, at, themes, app  # noqa: E402

OUT = HERE / "src" / "clips"
NAME = "transit-light"                                # the clip's name in CLIPS in site/build.py, and of the picture that is its poster
FPS = 30                                              # frames a second
FLOW = 800                                            # the page's moving dots go round once in this many ms: the clip is a whole number of rounds, so it loops without a jump
SPEED = "2.5"                                         # the playback bar's "fast"
FROM = "09:00"                                        # where the replay starts, on the bar's clock
LIVE_AT_START, LIVE_AT_END = 0.6, 0.9                 # seconds of the floor as it is now, before the replay and after it (they meet when it loops)
HELD_AT_END = 0.8                                     # seconds the last step of the replay is held before "Now"
FFMPEGS = ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "ffmpeg")
MOST = 30 * FPS                                       # a replay longer than this has gone wrong


def history() -> dict:
    """The made-up factory's history as the clip replays it: site/pictures.py's, with a change held at the website
    line's gate for a person and then released, so the replay shows a hold given way. What is open now is the same."""
    base = pictures.floor()[f"projects/{REPO}/history"]
    steps = [s for s in base["steps"] if not (s.get("change") == 52 and s["step"] == "merged")]
    steps += [{"when": at("09:06"), "change": 52, "step": "merged"},
              {"when": at("09:12"), "line": "website", "step": "held", "carries": [52], "why": "a high-risk change is in the release"}]
    steps.sort(key=lambda s: s["when"])
    changes = dict(base["changes"])
    for n, title in TITLES.items():                    # the bar says what each step was about, by its title
        changes[str(n)] = {**changes[str(n)], "title": title}
    return {**base, "steps": steps, "changes": changes}


# Titles for the changes the history names that are not open now (the open ones keep theirs). Made up, like the rest.
TITLES = {40: "Faster order lookups", 41: "Log slow queries", 50: "Lazy-load the gallery", 52: "Change how prices are rounded",
          55: "Explain the webhooks", 57: "Fix a broken link in the guide", 59: "Rate limits for the API", 109: "Rewrite the checkout",
          120: "Clearer error messages", 121: "Bigger buttons on phones", 122: "Document the export", 123: "Update the readme"}


def answers() -> dict:
    found = pictures.floor()
    found[f"projects/{REPO}/history"] = history()
    return found


# The page's own clock, put in before anything of the page runs. Time stands still until tick(ms) moves it on: the
# timers that fall due run in their order, then the animation frames, then every animation on the page is set to
# the moment reached. Date and performance.now() read this clock too.
CLOCK = """<script>
"use strict";
(() => {
  const base = %d, later = window.setTimeout.bind(window), RealDate = Date, timers = new Map(), frames = new Map(), began = new WeakMap();
  let now = 0, next = 1;
  class ClipDate extends RealDate { constructor(...a) { if (a.length) super(...a); else super(base + now); } static now() { return base + now; } }
  window.Date = ClipDate;
  Object.defineProperty(performance, "now", {value: () => now, configurable: true});
  window.setTimeout = (fn, ms, ...args) => { const id = next++; timers.set(id, {due: now + Math.max(0, Number(ms) || 0), fn, args}); return id; };
  window.setInterval = (fn, ms, ...args) => { const id = next++, every = Math.max(1, Number(ms) || 0); timers.set(id, {due: now + every, every, fn, args}); return id; };
  window.clearTimeout = window.clearInterval = id => { timers.delete(id); };
  window.requestAnimationFrame = fn => { const id = next++; frames.set(id, fn); return id; };
  window.cancelAnimationFrame = id => { frames.delete(id); };
  const settle = () => new Promise(r => later(r, 0));
  const run = (fn, ...a) => { try { if (typeof fn === "function") fn(...a); } catch (e) { console.error(e); } };
  async function tick(ms) {
    const end = now + ms;
    for (;;) {
      let first = null;
      for (const [id, t] of timers) if (t.due <= end && (!first || t.due < first[1].due)) first = [id, t];
      if (!first) break;
      const [id, t] = first;
      now = Math.max(now, t.due);
      if (t.every) t.due += t.every; else timers.delete(id);
      run(t.fn, ...t.args);
      await settle();
    }
    now = end;
    const due = [...frames.values()];
    frames.clear();
    for (const fn of due) run(fn, now);
    await settle();
    for (const a of document.getAnimations()) { if (!began.has(a)) { began.set(a, now); a.pause(); } a.currentTime = now - began.get(a); }
    return now;
  }
  window.clipClock = {tick};
})();
</script>
"""


def page() -> bytes:
    """The app's page in the Transit theme, with the clock put in before its first script."""
    served = themes.page_for(app.PAGE.read_bytes(), "transit")
    # The clock reads the day after the made-up morning, as the still pictures were taken: the page says the date of a
    # reading that is not today's, and the floor sits where it sits in them.
    clock = (CLOCK % (ms_of(answers()[f"projects/{REPO}/state"]["as_of"]) + 86_400_000)).encode()
    at_ = served.index(b"<script>")
    return served[:at_] + clock + served[at_:]


def ms_of(when: str) -> int:
    return int(datetime.datetime.fromisoformat(when.replace("Z", "+00:00")).timestamp() * 1000)


class Browser:
    """Chrome with no window, spoken to over a pipe (the DevTools protocol, --remote-debugging-pipe): no port, no
    socket, nothing anybody else on the machine can reach."""

    def __init__(self, program: str, profile: str, width: int, height: int, scale: int):
        to_chrome, self._write = os.pipe()
        self._read, from_chrome = os.pipe()
        args = ["--headless", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check", "--mute-audio",
                f"--user-data-dir={profile}", f"--window-size={width},{height}", f"--force-device-scale-factor={scale}",
                "--blink-settings=preferredColorScheme=1", "--lang=en-GB", "--remote-debugging-pipe", "about:blank"]
        env = {**os.environ, "TZ": "UTC"}
        self.proc = subprocess.Popen(["/bin/sh", "-c", f'exec "$0" "$@" 3<&{to_chrome} 4>&{from_chrome}', program, *args],
                                     pass_fds=(to_chrome, from_chrome), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(to_chrome)
        os.close(from_chrome)
        self._buf, self._next, self.session = b"", 0, None
        target = next(t for t in self.call("Target.getTargets", top=True)["targetInfos"] if t["type"] == "page")
        self.session = self.call("Target.attachToTarget", top=True, targetId=target["targetId"], flatten=True)["sessionId"]
        # The page is exactly the size kept, at twice the scale: the window's own size leaves room for parts of a window.
        self.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=scale, mobile=False)

    def call(self, method: str, top: bool = False, **params) -> dict:
        self._next += 1
        message = {"id": self._next, "method": method, "params": params}
        if self.session and not top:
            message["sessionId"] = self.session
        os.write(self._write, json.dumps(message).encode() + b"\0")
        while True:
            while b"\0" not in self._buf:
                got = os.read(self._read, 1 << 20)
                if not got:
                    raise SystemExit("Chrome stopped answering.")
                self._buf += got
            raw, self._buf = self._buf.split(b"\0", 1)
            answer = json.loads(raw)
            if answer.get("id") == self._next:
                if "error" in answer:
                    raise SystemExit(f"Chrome refused {method}: {answer['error'].get('message')}")
                return answer.get("result", {})

    def js(self, expression: str):
        """Run `expression` in the app's page (inside the frame), wait for it, and give back what it gives."""
        got = self.call("Runtime.evaluate", expression=f"document.querySelector('iframe').contentWindow.eval({json.dumps(expression)})",
                        awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in got:
            raise SystemExit(f"The page said: {got['exceptionDetails'].get('exception', {}).get('description') or got['exceptionDetails'].get('text')}")
        return got["result"].get("value")

    def shot(self) -> bytes:
        return base64.b64decode(self.call("Page.captureScreenshot", format="png", fromSurface=True)["data"])

    def close(self):
        try:
            self.call("Browser.close", top=True)
        except SystemExit:
            pass
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        for fd in (self._read, self._write):
            try:
                os.close(fd)
            except OSError:
                pass


def find_ffmpeg(given: str | None) -> str:
    for name in ([given] if given else FFMPEGS):
        found = shutil.which(name) or (name if pathlib.Path(name).is_file() else None)
        if found:
            return found
    raise SystemExit("The clip needs ffmpeg (with libx264 and libsvtav1), and none was found: install it, or say where it is with --ffmpeg. "
                     "The still pictures need no ffmpeg: site/pictures.py makes them.")


# While the history is shown, the page's header says "showing 09:14 · not live" where it said when the floor was
# read, which is shorter, and everything under it rises. A person sees the header change; in a clip of the floor
# alone, the floor would jump. So the frame keeps the floor still, as a camera would: it moves the page in the frame
# by as much as the floor moved in the page. The page itself is not touched.
STEADY = """(() => {
  const f = document.querySelector('iframe'), top = f.contentDocument.getElementById('stage').getBoundingClientRect().top;
  if (window.floorWasAt == null) window.floorWasAt = top;
  f.style.marginTop = -(%d + top - window.floorWasAt) + 'px';
  return top - window.floorWasAt;
})()"""
SPARE = 120                                           # room below the part kept, for the page to move into


def steady(browser: "Browser") -> float:
    return browser.call("Runtime.evaluate", expression=STEADY % pictures.TOP, returnByValue=True)["result"]["value"]


def record(browser: Browser, frames: pathlib.Path) -> int:
    """Play the history on the page and photograph every frame into `frames`. -> how many frames."""
    step = 1000 / FPS
    count = 0

    def frame():
        nonlocal count
        browser.js(f"clipClock.tick({step})")
        steady(browser)
        (frames / f"{count:04d}.png").write_bytes(browser.shot())
        count += 1

    for _ in range(int(LIVE_AT_START * FPS)):
        frame()
    first = browser.js(f"(() => {{ const t = Date.parse('{at(FROM)}'); let i = 0; while (i < past.steps.length - 1 && Date.parse(past.steps[i + 1].when) <= t) i++; return i; }})()")
    browser.js(f"(() => {{ const s = document.getElementById('speed'); s.value = '{SPEED}'; s.dispatchEvent(new Event('change')); "
               f"jump({first}); document.getElementById('play').click(); return true; }})()")
    while browser.js("playing") and count < MOST:
        frame()
    if count >= MOST:
        raise SystemExit("The replay went on far longer than a clip should: nothing was written.")
    for _ in range(int(HELD_AT_END * FPS)):
        frame()
    browser.js("(() => { document.getElementById('live').click(); const s = document.getElementById('speed'); s.value = '1'; "
               "s.dispatchEvent(new Event('change')); return true; })()")        # back as it began, so the clip ends where it starts
    per_round = FLOW * FPS // 1000
    end = count + int(LIVE_AT_END * FPS)
    end += -end % per_round                                # a whole number of the moving dots' rounds
    while count < end:
        frame()
    return count


# How each kind is made. Both: 4:2:0 (what every player takes), no sound, no subtitles, no tags or chapters, and none
# of ffmpeg's own words ("bitexact"). The MP4 is H.264 at level 5.1 (which hardware players take at this size), with
# its index first (faststart) and without x264's message of its version and settings (an SEI unit, removed). The WebM
# is AV1, smaller for the same look, which browsers that play it are offered first.
MAKE = {
    ".mp4": ["-c:v", "libx264", "-preset", "veryslow", "-tune", "animation", "-crf", "30", "-level:v", "5.1", "-profile:v", "high",
             "-bsf:v", "filter_units=remove_types=6", "-movflags", "+faststart"],
    ".webm": ["-c:v", "libsvtav1", "-preset", "4", "-crf", "46"],
}
PLAIN = ["-pix_fmt", "yuv420p", "-g", str(FPS * 10), "-an", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
         "-metadata:s:v:0", "encoder=", "-fflags", "+bitexact", "-flags:v", "+bitexact"]


def blank_udta(data: bytes) -> bytes:
    """ffmpeg leaves an empty box of words about the file (udta, holding an empty meta) in the MP4's index; it is made
    a box of nothing (free) of the same size, zeroed, so that nothing after it moves."""
    out = bytearray(data)
    for kind, body, end in build.mp4_boxes(data):
        if kind == "moov":
            for inner, ibody, iend in build.mp4_boxes(data, body, end):
                if inner == "udta":
                    out[ibody - 4:ibody] = b"free"
                    out[ibody:iend] = bytes(iend - ibody)
    return bytes(out)


def encode(ffmpeg: str, frames: pathlib.Path) -> list[pathlib.Path]:
    """The frames as the clip's MP4 and WebM in site/src/clips/, each checked as the builder checks it."""
    OUT.mkdir(parents=True, exist_ok=True)
    made = []
    for suffix, how in MAKE.items():
        target = OUT / f"{NAME}{suffix}"
        part = target.with_name(target.stem + ".part" + suffix)
        done = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-framerate", str(FPS), "-i", str(frames / "%04d.png"), *how, *PLAIN, str(part)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if done.returncode:
            part.unlink(missing_ok=True)
            raise SystemExit(f"ffmpeg could not make {target.name} (it needs libx264 and libsvtav1): {done.stderr.strip()[-400:]}")
        data = part.read_bytes()
        part.unlink()
        if suffix == ".mp4":
            data = blank_udta(data)
        facts = (build.mp4_facts if suffix == ".mp4" else build.webm_facts)(data)
        if facts["why"]:
            raise SystemExit(f"ffmpeg made {target.name} with {'; '.join(facts['why'])}: nothing was written.")
        target.write_bytes(data)
        made.append(target)
    return made


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record the Transit floor of a made-up factory replaying its morning, for the .org.")
    parser.add_argument("--chrome", help="the Chrome or Chromium program (default: looked for)")
    parser.add_argument("--ffmpeg", help="the ffmpeg program (default: looked for)")
    parser.add_argument("--port", type=int, default=8806, help="the port on 127.0.0.1 it serves the page on while it works (default 8806)")
    parser.add_argument("--frames", help="keep the frames in this folder (default: thrown away)")
    args = parser.parse_args(argv)
    ffmpeg = find_ffmpeg(args.ffmpeg)
    program = pictures.chrome(args.chrome)
    server = pictures.serve(args.port, answers(), page(), SPARE)
    try:
        with tempfile.TemporaryDirectory() as profile, tempfile.TemporaryDirectory() as made:
            frames = pathlib.Path(args.frames) if args.frames else pathlib.Path(made)
            frames.mkdir(parents=True, exist_ok=True)
            browser = Browser(program, profile, pictures.WIDTH - pictures.LEFT + pictures.RIGHT, pictures.HEIGHT, pictures.SCALE)
            try:
                browser.call("Page.navigate", url=f"http://127.0.0.1:{args.port}/frame/light")
                ready = False
                for _ in range(600):
                    got = browser.call("Runtime.evaluate", expression="(() => { const f = document.querySelector('iframe'); const w = f && f.contentWindow; "
                                       "return !!(w && w.clipClock && w.document.readyState === 'complete' && w.document.querySelector('.tr-map') && !w.document.getElementById('from').hidden); })()",
                                       returnByValue=True)
                    if got.get("result", {}).get("value"):
                        ready = True
                        break
                    browser.call("Runtime.evaluate", expression="new Promise(r => setTimeout(r, 50))", awaitPromise=True)
                    try:
                        browser.js("clipClock.tick(50)")
                    except SystemExit:
                        pass
                if not ready:
                    raise SystemExit("The page never drew the floor.")
                browser.js("document.fonts.ready.then(() => true)")
                count = record(browser, frames)
            finally:
                browser.close()
            for target in encode(ffmpeg, frames):
                print(f"{target}: {count} frames, {count / FPS:.1f} s, {target.stat().st_size // 1024} KB")
    finally:
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
