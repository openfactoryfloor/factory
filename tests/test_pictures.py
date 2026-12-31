"""Pictures of a built change's pages, before and after, taken in its own check's sandbox (v0.135.0;
factory/check_job.py, docs/BUILDER.md "Pictures of the change"). Kept only as an Actions artifact; shown on the Request
page from their bytes, fetched by the server with the person's own access; read strictly and bounded everywhere."""
import base64
import hashlib
import io
import json
import os
import pathlib
import tempfile
import unittest
import zipfile
from unittest import mock

from factory import builder, check_job, config, hoppers, intake
from test_check_job import CHECKED, ROOT, Popen, word
from test_hoppers import RULED

SHOWN = CHECKED + "  show:\n    start: python3 -m http.server 8000\n    at: http://127.0.0.1:8000\n    pages: [/, /about.html]\n"
CFG = config.parse(SHOWN)


def png(width=1280, height=800, extra=b""):
    return b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + width.to_bytes(4, "big") + height.to_bytes(4, "big") + b"\x08\x02\x00\x00\x00" + extra


class Declared(unittest.TestCase):
    def test_read_strictly_and_only_beside_a_check(self):
        self.assertEqual(hoppers.settings(CFG)["builder"]["show"],
                         {"setup": "", "build": "", "start": "python3 -m http.server 8000", "at": "http://127.0.0.1:8000", "pages": ["/", "/about.html"], "minutes": 3})
        for bad in ("    at: http://example.com\n", "    at: https://127.0.0.1:8000\n", "    pages: []\n", "    pages: [a]\n",
                    "    pages: [/1, /2, /3, /4, /5, /6, /7]\n", "    minutes: 11\n", "    extra: 1\n"):
            text = SHOWN.replace("    at: http://127.0.0.1:8000\n", "    at: http://127.0.0.1:8000\n" if "at:" not in bad else "")
            text = text.replace("    pages: [/, /about.html]\n", "" if "pages:" in bad else "    pages: [/, /about.html]\n") + bad
            with self.assertRaises(hoppers.HopperError, msg=bad):
                hoppers.settings(config.parse(text))
        alone = RULED.replace("builder:\n  go: factory-go\n", "builder:\n  go: factory-go\n  show:\n    start: x\n    at: http://127.0.0.1:8000\n    pages: [/]\n")
        with self.assertRaises(hoppers.HopperError):
            hoppers.settings(config.parse(alone))


class Taken(unittest.TestCase):
    PLAN = {"run": "python -m unittest", "minutes": 5, "setup_after_change": False, "setup_base": "d" * 40,
            "show": {"setup": "", "start": "python3 -m http.server 8000", "at": "http://127.0.0.1:8000", "pages": ["/", "/about.html"], "minutes": 3}}

    def test_before_on_the_default_branchs_app_after_on_the_change_all_with_the_network_cut(self):
        popen, ran = Popen([(0, "")] * 6), []
        with mock.patch.object(check_job, "collect", lambda when, count, into: [f"{when}-{n}.png" for n in range(1, count + 1)]):
            found = check_job.check(self.PLAN, "a patch", pathlib.Path("/nowhere"), {"RUNNER_ENVIRONMENT": "github-hosted"},
                                    run=lambda c, **k: ran.append(c) or __import__("subprocess").CompletedProcess(c, 0, b"", b""), popen=popen)
        steps = [c[-1] for c in popen.ran]
        self.assertEqual(steps[0], "true")
        before, apply, run, after = steps[1:]
        self.assertIn("--screenshot=/home/check/shots/before-$n.png", before)
        self.assertIn("git apply", apply)
        self.assertEqual(run, "python -m unittest")
        self.assertIn("--screenshot=/home/check/shots/after-$n.png", after)
        for command in popen.ran[1:]:
            self.assertNotIn("--share-net", command)        # every picture with the network cut
        self.assertEqual({k: v for k, v in found["pictures"].items() if k != "same"},
                         {"name": "factory-pictures-1-" + found["patch_sha"][:16], "pages": ["/", "/about.html"],
                          "files": ["before-1.png", "before-2.png", "after-1.png", "after-2.png"]})
        self.assertIn("for page in / /about.html;", before)   # each page through shlex.quote (these need no quotes)

    def test_each_picture_is_checked_from_outside_and_anything_else_dropped(self):
        home = pathlib.Path(tempfile.mkdtemp())
        shots, into = home / "home" / "shots", pathlib.Path(tempfile.mkdtemp()) / "out"
        shots.mkdir(parents=True)
        (shots / "after-1.png").write_bytes(png())
        (shots / "after-2.png").write_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'/>")          # not a PNG
        (shots / "after-3.png").write_bytes(png(4000, 4000))                                        # too large a picture
        (shots / "after-4.png").write_bytes(png(extra=b"x" * check_job.PICTURE_BYTES))              # too many bytes
        secret = home / "secret.txt"
        secret.write_bytes(png())
        os.symlink(secret, shots / "after-5.png")                                                   # a link: never followed
        with mock.patch.object(check_job, "ROOT", home):
            kept = check_job.collect("after", 6, into)
        self.assertEqual(kept, ["after-1.png"])
        self.assertEqual(sorted(p.name for p in into.iterdir()), ["after-1.png"])
        with mock.patch.object(check_job, "ROOT", home):
            os.rename(shots, home / "home" / "elsewhere")
            os.symlink(home / "home" / "elsewhere", shots)                                         # the folder itself a link
            self.assertEqual(check_job.collect("after", 6, pathlib.Path(tempfile.mkdtemp())), [])


class OnThePullRequest(unittest.TestCase):
    def test_carried_only_for_this_patch_and_said_with_the_sentence(self):
        checked = {**word("passed", "p"), "pictures": {"name": "factory-pictures-2-" + hashlib.sha256(b"p").hexdigest()[:16], "files": ["before-1.png", "after-1.png"]}}
        seen = builder.verdict(checked, "p")
        self.assertEqual(seen["pictures"]["files"], ["after-1.png", "before-1.png"])
        self.assertNotIn("pictures", builder.verdict({**checked, "pictures": {**checked["pictures"], "name": "factory-pictures-2-" + "0" * 16}}, "p"))
        self.assertNotIn("pictures", builder.verdict({**checked, "pictures": {**checked["pictures"], "files": ["x.svg"]}}, "p"))
        lines = builder.picture_words(seen, {"GITHUB_RUN_ID": "123", "GITHUB_REPOSITORY": "example/shop", "GITHUB_SERVER_URL": "https://github.com"})
        text = "\n".join(lines)
        self.assertIn("https://github.com/example/shop/actions/runs/123", text)
        self.assertIn("They show what it looks like, not that it is right.", text)
        self.assertIn("made by the change's own app", text)
        found = intake.built_words(text)
        self.assertEqual(found["pictures"], {"run": 123, "name": seen["pictures"]["name"], "files": ["after-1.png", "before-1.png"]})


def zipped(files: dict) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


class OnTheRequestPage(unittest.TestCase):
    ALLOWED = ["before-1.png", "after-1.png"]

    def test_the_zip_is_read_strictly(self):
        good = intake.open_pictures(zipped({"before-1.png": png(), "after-1.png": png()}), self.ALLOWED)
        self.assertEqual([(p["when"], p["n"]) for p in good], [("before", 1), ("after", 1)])
        for bad in ({"before-1.png": png(), "index.html": b"<script>"}, {"before-1.png": b"<svg/>"}, {"after-2.png": png()},
                    {"before-1.png": png(extra=b"x" * intake.PICTURE_MOST)}, {f"after-{n}.png": png() for n in range(1, 7)} | {f"before-{n}.png": png() for n in range(1, 8)}):
            self.assertEqual(intake.open_pictures(zipped(bad), self.ALLOWED + [f"after-{n}.png" for n in range(2, 7)] + [f"before-{n}.png" for n in range(2, 8)] if len(bad) > 6 else self.ALLOWED), [])
        self.assertEqual(intake.open_pictures(b"not a zip", self.ALLOWED), [])

    def test_fetched_by_the_server_with_the_persons_access_its_size_asked_first(self):
        built = {"pictures": {"run": 7, "name": "factory-pictures-1-" + "a" * 16, "files": self.ALLOWED}}

        class Hub:
            def __init__(self, size=1000, data=None):
                self.size, self.data, self.asked = size, data, []

            def get(self, path):
                self.asked.append(path)
                return {"artifacts": [{"id": 9, "name": built["pictures"]["name"], "size_in_bytes": self.size, "expired": False}]}

            def redirected(self, path, most, seconds=90):
                self.asked.append(path)
                return self.data
        gh = Hub(data=zipped({"before-1.png": png(), "after-1.png": png()}))
        found = intake.pictures_of(gh, CFG, built)
        self.assertEqual(gh.asked, ["actions/runs/7/artifacts?name=factory-pictures-1-" + "a" * 16 + "&per_page=5", "actions/artifacts/9/zip"])
        self.assertEqual([(p["when"], p["page"]) for p in found["pictures"]], [("before", "/"), ("after", "/")])
        self.assertEqual(base64.b64decode(found["pictures"][0]["png"])[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(found["words"], intake.PICTURES_WORDS)
        large = Hub(size=intake.PICTURES_ZIP_MOST + 1)
        self.assertIn("larger", intake.pictures_of(large, CFG, built)["why"])
        self.assertEqual(large.asked[-1][:13], "actions/runs/")                    # never downloaded
        self.assertIn("No pictures", intake.pictures_of(Hub(), CFG, {})["why"])
        self.assertIn("could not be fetched", intake.pictures_of(Hub(data=None), CFG, built)["why"])


class InTheWorkflows(unittest.TestCase):
    def test_kept_as_the_runs_own_artifact_pinned_and_png_only(self):
        for name in ("builder.yml", "builder-with-identity.yml", "builder-with-pass.yml"):
            jobs = config.read_yaml((ROOT / ".github/workflows" / name).read_text(encoding="utf-8"))["jobs"]
            for check in ("check1", "check2", "check3"):
                kept = [s for s in jobs[check]["steps"] if str(s.get("uses", "")).startswith("actions/upload-artifact@")]
                self.assertEqual(len(kept), 1, (name, check))
                self.assertRegex(kept[0]["uses"], r"@[0-9a-f]{40}")
                self.assertEqual(kept[0]["with"]["path"], "${{ runner.temp }}/factory-pictures/*.png")
                self.assertEqual(kept[0]["with"]["retention-days"], 14)
                self.assertEqual(jobs[check]["permissions"], {"contents": "read"})


if __name__ == "__main__":
    unittest.main()


class OnlyYourOwn(unittest.TestCase):
    def test_another_persons_request_is_refused_and_github_is_asked_nothing_more(self):
        from factory import app, decide

        class Hub:
            asked = []

            def get(self, path):
                self.asked.append(path)
                return {"number": 5, "user": {"id": 2, "login": "mallory"}}

        class Page:
            def _built(self, gh, number):
                raise AssertionError("not asked")
        me = {"id": 1, "login": "alice"}
        stub = type("S", (app.Projects,), {"__init__": lambda self: None, "_asking": lambda self, project: (Page(), Hub(), CFG, me)})()
        with self.assertRaises(decide.Refused):
            app.Projects.request_pictures(stub, "example/shop", 5)
        self.assertEqual(Hub.asked, ["issues/5"])


class TheSecurityScanOfThePictures(unittest.TestCase):
    """Three points from an automated security scan of the pictures, each held here."""

    def test_a_zip_that_lies_about_its_sizes_or_packs_oddly_is_none(self):
        # 1. A decompression bomb: an entry whose header says small, packed a gigabyte of zeros, is cut at the bound.
        big = io.BytesIO()
        with zipfile.ZipFile(big, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("before-1.png", png(extra=b"\0" * (5 * intake.PICTURE_MOST)))
        self.assertEqual(intake.open_pictures(big.getvalue(), ["before-1.png"]), [])
        lied = bytearray(big.getvalue())
        at = lied.rfind(b"PK\x01\x02")                                    # the central directory's word on the entry
        lied[at + 24:at + 28] = (1000).to_bytes(4, "little")              # "1,000 bytes unpacked"
        self.assertEqual(intake.open_pictures(bytes(lied), ["before-1.png"]), [])
        for kind in (zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
            odd = io.BytesIO()
            with zipfile.ZipFile(odd, "w", kind) as z:
                z.writestr("before-1.png", png())
            self.assertEqual(intake.open_pictures(odd.getvalue(), ["before-1.png"]), [])
        locked = bytearray(zipped({"before-1.png": png()}))
        at = locked.rfind(b"PK\x01\x02")
        locked[at + 8] |= 0x1                                             # "encrypted"
        self.assertEqual(intake.open_pictures(bytes(locked), ["before-1.png"]), [])
        self.assertEqual(intake.open_pictures(b"PK" + b"\0" * (intake.PICTURES_ZIP_MOST + 1), ["before-1.png"]), [])

    def test_the_apps_setup_is_held_to_the_same_guard_as_the_checks(self):
        # 2. No default branch's commit told: no setup with the network for the pictures either, and no pictures.
        plan = {**Taken.PLAN, "setup_base": "", "show": {**Taken.PLAN["show"], "setup": "npm ci"}}
        popen = Popen([(0, "")] * 6)
        found = check_job.check(plan, "a patch", pathlib.Path("/nowhere"), {"RUNNER_ENVIRONMENT": "github-hosted"},
                                run=lambda c, **k: __import__("subprocess").CompletedProcess(c, 0, b"", b""), popen=popen)
        self.assertFalse([c for c in popen.ran if "--share-net" in c])
        self.assertFalse([c for c in popen.ran if "npm ci" in c[-1] or "screenshot" in c[-1]])
        self.assertNotIn("pictures", found)

    def test_a_pipe_a_folder_or_a_device_named_as_a_picture_never_blocks_and_is_refused(self):
        # 3. A FIFO would block an ordinary open for ever.
        home = pathlib.Path(tempfile.mkdtemp())
        shots = home / "home" / "shots"
        shots.mkdir(parents=True)
        os.mkfifo(shots / "after-1.png")
        (shots / "after-2.png").mkdir()
        os.symlink("/dev/zero", shots / "after-3.png")
        (shots / "after-4.png").write_bytes(png())
        import threading
        kept = []
        with mock.patch.object(check_job, "ROOT", home):
            t = threading.Thread(target=lambda: kept.extend(check_job.collect("after", 4, pathlib.Path(tempfile.mkdtemp()))), daemon=True)
            t.start()
            t.join(10)
        self.assertFalse(t.is_alive(), "collect blocked")
        self.assertEqual(kept, ["after-4.png"])



class TheSecondReview(unittest.TestCase):
    """The review of #215 at 0b3bd1b: "after" must be the change's own build, and say so when nothing changed;
    picture fetches on the floor are bounded; and the remarks."""

    SHOW = {"setup": "npm ci", "build": "npm run build", "start": "npm run serve", "at": "http://127.0.0.1:3000", "pages": ["/"], "minutes": 3}

    def test_the_app_is_built_in_each_round_before_it_is_started(self):
        for when in ("before", "after"):
            script = check_job.capture_script(self.SHOW, when)
            self.assertLess(script.index("npm run build"), script.index("npm run serve"))
            self.assertNotIn("npm ci", script)                   # setup fetches, once, with the network; build builds, each round, without
        self.assertEqual(hoppers.shown_settings({"build": "npm run build", "start": "x", "at": "http://127.0.0.1:3000", "pages": ["/"]})["build"], "npm run build")

    def test_a_file_setup_built_does_not_stand_in_for_the_changes_own(self):
        # As the check job runs it (with the sandbox's paths here a folder of ours): setup builds out.txt from the default
        # branch's index.html; the change goes in (tracked files swapped, setup's untracked out.txt left); the after
        # round's build makes out.txt from the change's index.html. Without the build, out.txt would still be "before".
        import subprocess
        root = pathlib.Path(tempfile.mkdtemp())
        work, nxt = root / "work", root / "next"
        work.mkdir(); nxt.mkdir()
        (work / "index.html").write_text("before")
        (nxt / "index.html").write_text("after")
        (root / "old.list").write_bytes(b"index.html\0")
        (root / "new.list").write_bytes(b"index.html\0")
        build = "cp index.html out.txt"
        apply = check_job.APPLY.split(" && git apply")[0].replace("/old.list", str(root / "old.list")).replace("/new.list", str(root / "new.list")) \
            .replace("-C /next", f"-C {nxt}").replace("-C /work", f"-C {work}")
        for command in (build, apply, build):
            subprocess.run(["bash", "-c", command], cwd=work, check=True)
        self.assertEqual((work / "out.txt").read_text(), "after")

    def test_pictures_the_same_before_and_after_are_said_so(self):
        folder = pathlib.Path(tempfile.mkdtemp())
        (folder / "before-1.png").write_bytes(png())
        (folder / "after-1.png").write_bytes(png())
        self.assertTrue(check_job.same_pictures(folder, ["before-1.png", "after-1.png"]))
        (folder / "after-1.png").write_bytes(png(extra=b"!"))
        self.assertFalse(check_job.same_pictures(folder, ["before-1.png", "after-1.png"]))
        sha = hashlib.sha256(b"p").hexdigest()[:16]
        seen = builder.verdict({**word("passed", "p"), "pictures": {"name": f"factory-pictures-1-{sha}", "files": ["before-1.png", "after-1.png"], "same": True}}, "p")
        text = "\n".join(builder.picture_words(seen, {"GITHUB_RUN_ID": "5", "GITHUB_REPOSITORY": "example/shop"}))
        self.assertIn("The pictures are the same before and after", text)
        self.assertIn("They show what it looks like, not that it is right.", text)      # the caution stays, always
        found = intake.built_words(text)["pictures"]
        self.assertTrue(found["same"])
        hub = type("H", (), {"get": lambda self, p: {"artifacts": [{"id": 1, "name": found["name"], "size_in_bytes": 10, "expired": False}]},
                             "redirected": lambda self, p, most, seconds=90: zipped({"before-1.png": png(), "after-1.png": png()})})()
        self.assertTrue(intake.pictures_of(hub, CFG, {"pictures": found})["words"].startswith(intake.PICTURES_SAME))

    def test_a_round_whose_app_never_answered_has_no_pictures_and_says_so(self):
        home = pathlib.Path(tempfile.mkdtemp())
        (home / "home" / "shots").mkdir(parents=True)
        (home / "home" / "shots" / "after-1.png").write_bytes(png())     # left by the app itself: the round did not finish, so not kept
        with mock.patch.object(check_job, "ROOT", home), mock.patch.object(check_job, "step", lambda *a, **k: (check_job.UNANSWERED_CODE, "")):
            self.assertEqual(check_job.pictures({"show": self.SHOW}, "after", run=lambda c, **k: None), ([], "answer"))
        sha = hashlib.sha256(b"p").hexdigest()[:16]
        seen = builder.verdict({**word("passed", "p"), "pictures": {"name": f"factory-pictures-1-{sha}", "files": [], "missing": {"after": "answer"}}}, "p")
        text = "\n".join(builder.picture_words(seen, {"GITHUB_RUN_ID": "5", "GITHUB_REPOSITORY": "example/shop"}))
        self.assertIn("No pictures after the change: the app did not answer at its address.", text)
        self.assertIn("did not answer", intake.pictures_of(None, CFG, intake.built_words(text))["why"])

    def test_two_attempts_on_the_same_patch_name_their_pictures_apart(self):
        names = set()
        for attempt in (1, 2):
            with mock.patch.object(check_job, "collect", lambda when, count, into: [f"{when}-1.png"]), mock.patch.object(check_job, "same_pictures", lambda f, t: False):
                found = check_job.check({**Taken.PLAN, "attempt": attempt}, "a patch", pathlib.Path("/nowhere"), {"RUNNER_ENVIRONMENT": "github-hosted"},
                                        run=lambda c, **k: __import__("subprocess").CompletedProcess(c, 0, b"", b""), popen=Popen([(0, "")] * 6))
            names.add(found["pictures"]["name"])
        self.assertEqual(len(names), 2)

    def test_the_floor_checks_each_pictures_size_as_well_as_its_header(self):
        self.assertEqual(intake.open_pictures(zipped({"before-1.png": png(1281, 800)}), ["before-1.png"]), [])
        self.assertEqual(intake.open_pictures(zipped({"before-1.png": png(1280, 801)}), ["before-1.png"]), [])
        self.assertEqual(len(intake.open_pictures(zipped({"before-1.png": png(1280, 800)}), ["before-1.png"])), 1)

    def test_two_fetches_at_once_on_the_floor_and_a_repeat_costs_nothing(self):
        from factory import app, decide
        sha = "b" * 16
        body = builder.PICTURES_SAID.format(run=9, name=f"factory-pictures-1-{sha}", files="before-1.png,after-1.png", flags="")

        class Hub:
            repo = "example/shop"

            def __init__(self):
                self.asked = []

            def get(self, path):
                self.asked.append(path)
                if path.startswith("issues/"):
                    return {"number": 5, "user": {"id": 1}}
                if path == "actions/runs/9":
                    return {"id": 9, "path": ".github/workflows/factory-builder.yml", "event": "workflow_dispatch", "head_branch": "main",
                            "repository": {"full_name": "example/shop"}, "head_repository": {"full_name": "example/shop"}}
                return {"artifacts": [{"id": 3, "name": f"factory-pictures-1-{sha}", "size_in_bytes": 10, "expired": False}]}

            def redirected(self, path, most, seconds=90):
                self.asked.append(path)
                return zipped({"before-1.png": png(), "after-1.png": png()})
        hub = Hub()
        page = type("P", (), {"_built": lambda self, gh, n: [{"number": 6, "state": "open", "body": body, "base": {"ref": "main"}, "head": {"sha": ""}}]})()
        stub = type("S", (app.Projects,), {"__init__": lambda self: None, "_asking": lambda self, project: (page, hub, CFG, {"id": 1, "login": "alice"})})()
        app.Projects.pictures_kept.clear()
        taken = [app.Projects.PICTURES_AT_ONCE.acquire(blocking=False) for _ in range(2)]
        try:
            with self.assertRaises(decide.Refused) as said:
                app.Projects.request_pictures(stub, "example/shop", 5)
            self.assertIn("Try again in a moment", str(said.exception))
        finally:
            for held in taken:
                if held:
                    app.Projects.PICTURES_AT_ONCE.release()
        first = app.Projects.request_pictures(stub, "example/shop", 5)
        asked = len(hub.asked)
        again = app.Projects.request_pictures(stub, "example/shop", 5)
        self.assertEqual(first, again)
        self.assertEqual(len(hub.asked), asked + 1)                   # only whose request it is was asked again
        app.Projects.pictures_kept.clear()



class TheFollowUp(unittest.TestCase):
    """The second review of #215 at bd592be."""

    SHOW = TheSecondReview.SHOW

    def test_a_failed_build_is_no_pictures_and_never_the_same_before_and_after(self):
        script = check_job.capture_script(self.SHOW, "after")
        self.assertIn(f"|| exit {check_job.BUILD_FAILED}", script)
        with mock.patch.object(check_job, "step", lambda *a, **k: (check_job.BUILD_FAILED, "")), mock.patch.object(check_job, "collect", lambda *a: ["x"]):
            self.assertEqual(check_job.pictures({"show": self.SHOW}, "after", run=lambda c, **k: None), ([], "build"))
        # A whole check where the build failed both times: no "same", and its own sentence for each round.
        plan = {**Taken.PLAN, "show": self.SHOW}
        with mock.patch.object(check_job, "step", lambda command, network, minutes, popen=None, clock=None: (check_job.BUILD_FAILED if "npm run build" in command else 0, "")), \
                mock.patch.object(check_job, "same_pictures", lambda f, t: True):
            found = check_job.check(plan, "a patch", pathlib.Path("/nowhere"), {"RUNNER_ENVIRONMENT": "github-hosted"},
                                    run=lambda c, **k: __import__("subprocess").CompletedProcess(c, 0, b"", b""))
        self.assertEqual(found["pictures"]["missing"], {"before": "build", "after": "build"})
        self.assertNotIn("same", found["pictures"])
        seen = builder.verdict({**found, "pictures": {**found["pictures"], "same": True}}, "a patch")
        text = "\n".join(builder.picture_words(seen, {"GITHUB_RUN_ID": "5", "GITHUB_REPOSITORY": "example/shop"}))
        self.assertIn("No pictures before the change: its build failed.", text)
        self.assertIn("No pictures after the change: its build failed.", text)
        self.assertNotIn("the same before and after", text)

    def test_what_a_round_left_is_out_of_the_changes_reach_before_the_change_goes_in(self):
        order = []
        with mock.patch.object(check_job, "step", lambda command, *a, **k: order.append("apply" if "git apply" in command else command[:20]) or (0, "")), \
                mock.patch.object(check_job, "collect", lambda *a: ["before-1.png"]):
            check_job.check({**Taken.PLAN, "show": self.SHOW}, "a patch", pathlib.Path("/nowhere"), {"RUNNER_ENVIRONMENT": "github-hosted"},
                            run=lambda c, **k: (order.append("cleared") if c[-1].endswith("/home/shots") else None) or __import__("subprocess").CompletedProcess(c, 0, b"", b""))
        self.assertLess(order.index("cleared"), order.index("apply"))

    def test_held_answers_are_let_go_on_every_ask_and_few_are_held(self):
        from factory import app
        app.Projects.pictures_kept.clear()
        app.Projects.pictures_kept.update({("old", i, "n", ()): (-10_000.0, {"pictures": ["big"]}) for i in range(3)})
        stub = type("S", (app.Projects,), {"__init__": lambda self: None, "_asking": lambda self, project: (type("P", (), {"_built": lambda s, g, n: []})(), type("H", (), {"get": lambda s, p: {"number": 5, "user": {"id": 1}}})(), CFG, {"id": 1, "login": "a"})})()
        app.Projects.request_pictures(stub, "example/shop", 5)
        self.assertEqual(app.Projects.pictures_kept, {})
        self.assertLessEqual(app.Projects.PICTURES_KEPT_MOST, 4)

    def test_one_place_for_each_person(self):
        from factory import app, decide
        stub = type("S", (app.Projects,), {"__init__": lambda self: None, "_asking": lambda self, project: (type("P", (), {"_built": lambda s, g, n: [{"number": 6, "body": builder.PICTURES_SAID.format(run=9, name="factory-pictures-1-" + "b" * 16, files="after-1.png", flags="")}]})(), type("H", (), {"get": lambda s, p: {"number": 5, "user": {"id": 1}}})(), CFG, {"id": 1, "login": "a"})})()
        app.Projects.pictures_kept.clear()
        app.Projects.pictures_fetching.add(1)
        try:
            with self.assertRaises(decide.Refused) as said:
                app.Projects.request_pictures(stub, "example/shop", 5)
            self.assertIn("Your other pictures", str(said.exception))
        finally:
            app.Projects.pictures_fetching.discard(1)
