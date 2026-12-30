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
                         {"setup": "", "start": "python3 -m http.server 8000", "at": "http://127.0.0.1:8000", "pages": ["/", "/about.html"], "minutes": 3})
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
        self.assertEqual(found["pictures"], {"name": "factory-pictures-" + found["patch_sha"][:16], "pages": ["/", "/about.html"],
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
        checked = {**word("passed", "p"), "pictures": {"name": "factory-pictures-" + hashlib.sha256(b"p").hexdigest()[:16], "files": ["before-1.png", "after-1.png"]}}
        seen = builder.verdict(checked, "p")
        self.assertEqual(seen["pictures"]["files"], ["after-1.png", "before-1.png"])
        self.assertNotIn("pictures", builder.verdict({**checked, "pictures": {**checked["pictures"], "name": "factory-pictures-" + "0" * 16}}, "p"))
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
        built = {"pictures": {"run": 7, "name": "factory-pictures-" + "a" * 16, "files": self.ALLOWED}}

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
        self.assertEqual(gh.asked, ["actions/runs/7/artifacts?name=factory-pictures-" + "a" * 16 + "&per_page=5", "actions/artifacts/9/zip"])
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
        stub = type("S", (), {"_asking": lambda self, project: (Page(), Hub(), CFG, me)})()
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
