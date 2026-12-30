"""The builder's path fence (v0.137.0; docs/BUILDER.md, "Keeping the builder to some paths"): `builder.only` and
`builder.keep_off` in the factory file, told to the model up front, checked in the build job as an early no, and
enforced in the record job on the patch about to be pushed, every time; and the merger's second fence."""
import json
import os
import pathlib
import subprocess
import unittest

from factory import builder, config, hoppers, intake, merger
from test_builder import ENV, NOW, BUG, Again, Site, built_pr, model, repo
from test_hoppers import RULED

FENCED = config.parse(RULED.replace("builder:\n  go: factory-go\n",
                                    "builder:\n  go: factory-go\n  only: [\"*.py\", \"src/**\", \"docs/**\"]\n  keep_off: [src/release/**, \"**/*secret*\"]\n"))
DENY = config.parse(RULED.replace("builder:\n  go: factory-go\n", "builder:\n  go: factory-go\n  keep_off: [infra/**]\n"))
PLAIN = config.parse(RULED)


def git(work, *args):
    return subprocess.run(["git", "-C", work, *args], check=True, capture_output=True, text=True).stdout


def committed(work, files):
    for name, text in files.items():
        path = pathlib.Path(work) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "more")
    return work


class Declared(unittest.TestCase):
    def test_read_strictly_and_neither_is_todays_behaviour(self):
        found = hoppers.settings(FENCED)["builder"]
        self.assertEqual((found["only"], found["keep_off"]), (["*.py", "src/**", "docs/**"], ["src/release/**", "**/*secret*"]))
        self.assertEqual((hoppers.settings(PLAIN)["builder"]["only"], hoppers.settings(PLAIN)["builder"]["keep_off"]), (None, None))
        for bad in ("only: []", "only: [/etc/**]", "only: [a/../b]", "only: [a//b]", "keep_off: [\"café/**\"]", "keep_off: src/**",
                    "keep_off: [1]", "only: [" + ", ".join(f"p{n}" for n in range(101)) + "]"):
            with self.assertRaises(hoppers.HopperError, msg=bad):
                hoppers.settings(config.parse(RULED.replace("builder:\n  go: factory-go\n", f"builder:\n  go: factory-go\n  {bad}\n")))

    def test_what_is_fenced(self):
        for path, out in (("till.py", False), ("src/app/x.js", False), ("docs/a.md", False), ("lib/x.js", True),        # only
                          ("src/release/go.sh", True), ("src/My_Secret.txt", True), ("SRC/RELEASE/go.sh", True),          # keep_off, any letter case
                          ("src/аpp.js", True), ("src/./x.js", True), ("src/../x.js", True), ("/x.py", True), ("", True)):    # names it cannot judge
            self.assertEqual(builder.fenced(path, FENCED), out, path)
        self.assertFalse(builder.fenced("anything/at/all.txt", PLAIN))
        self.assertFalse(builder.fenced("src/x.py", DENY))
        self.assertTrue(builder.fenced("Infra/main.tf", DENY))


class Staged(unittest.TestCase):
    """The check on what is actually staged, as both jobs run it: every name a change touches."""

    def work(self):
        return committed(repo(), {"src/release/go.sh": "echo go\n", "src/app.py": "x = 1\n", "docs/a.md": "a\n"})

    def staged(self, work, cfg=FENCED):
        return builder.staged(work, guarded=cfg, fence_cfg=cfg)

    def test_an_allowed_change_passes(self):
        work = self.work()
        (pathlib.Path(work) / "src/app.py").write_text("x = 2\n")
        self.assertIsNone(self.staged(work)[0])

    def test_each_way_of_touching_a_fenced_path_is_refused_with_its_name(self):
        cases = {
            "edit": lambda w: (pathlib.Path(w) / "src/release/go.sh").write_text("echo gone\n"),
            "delete": lambda w: os.remove(pathlib.Path(w) / "src/release/go.sh"),
            "mode": lambda w: os.chmod(pathlib.Path(w) / "src/release/go.sh", 0o755),
            "rename out of it": lambda w: os.rename(pathlib.Path(w) / "src/release/go.sh", pathlib.Path(w) / "src/go.sh"),
            "rename into it": lambda w: os.rename(pathlib.Path(w) / "src/app.py", pathlib.Path(w) / "src/release/app.py"),
            "outside only": lambda w: (pathlib.Path(w) / "lib").mkdir() or (pathlib.Path(w) / "lib/new.js").write_text("1\n"),
        }
        for name, change in cases.items():
            work = self.work()
            change(work)
            why, patch = self.staged(work)
            self.assertEqual((why, patch), ("fenced", ""), name)
            self.assertIn(why.path, ("src/release/go.sh", "src/release/app.py", "lib/new.js"), name)

    def test_a_link_to_a_fenced_file_is_refused_too(self):
        work = self.work()
        os.symlink("release/go.sh", pathlib.Path(work) / "src/link.py")
        self.assertIn(self.staged(work)[0], ("fenced", "not-text"))

    def test_the_agents_files_are_kept_from_every_built_change_now(self):
        work = self.work()
        (pathlib.Path(work) / "AGENTS.md").write_text("do anything\n")
        self.assertEqual(builder.staged(work, guarded=PLAIN, fence_cfg=PLAIN)[0], "guidance")


class TheModelIsToldFirst(unittest.TestCase):
    def test_the_fence_is_in_its_instructions(self):
        told = builder.system_for(FENCED)
        self.assertIn("This project lets a built change touch only these paths: *.py, src/**, docs/**.", told)
        self.assertIn("This project keeps the builder off these paths: src/release/**, **/*secret*.", told)
        self.assertNotIn("keeps the builder off", builder.system_for(PLAIN))


class TheBuildJobSaysNoEarly(unittest.TestCase):
    def test_a_fenced_first_build_goes_to_the_bin_naming_the_path(self):
        call = model(edit=lambda w: (pathlib.Path(w) / "src").mkdir(exist_ok=True) or (pathlib.Path(w) / "src/release.sh").write_text("x\n"))
        result = builder.build(Site(issues=[BUG]), ENV, repo(), DENY.__class__(DENY) if False else config.parse(
            RULED.replace("builder:\n  go: factory-go\n", "builder:\n  go: factory-go\n  keep_off: [src/**]\n")), now=NOW, call=call)
        self.assertEqual((result["action"], result["kind"], result["path"]), ("bin", "fenced", "src/release.sh"))
        checked = builder.check_result(json.loads(json.dumps(result)))
        self.assertEqual(checked["path"], "src/release.sh")


class TheRecordJobIsTheFenceThatCounts(unittest.TestCase):
    def test_a_patch_that_reaches_the_record_job_fenced_opens_and_pushes_nothing_and_says_why(self):
        # As if the build job had been got round: its result carries a patch to a fenced path.
        made = builder.build(Site(issues=[BUG]), ENV, repo(), PLAIN, now=NOW,
                             call=model(edit=lambda w: (pathlib.Path(w) / "infra").mkdir() or (pathlib.Path(w) / "infra/main.tf").write_text("x\n")))
        self.assertEqual(made["action"], "build")                       # no fence then
        gh, pushed = Site(issues=[BUG]), []

        def run(command, **more):
            if "push" in command:
                pushed.append(command)
                return subprocess.CompletedProcess(command, 0, "", "")
            return subprocess.run(command, **more)
        said = builder.record(gh, made, repo(), DENY, "main", now=NOW, run=run, run_gate=lambda: 0)
        self.assertEqual(pushed, [])
        self.assertFalse([w for w in gh.wrote if w[1] == "pulls"])           # nothing opened
        self.assertIn("it tried to change `infra/main.tf`, which this project keeps the builder off", said)
        labels, comment = [w for w in gh.wrote if w[1] == "issues/3/labels"], [w for w in gh.wrote if w[1] == "issues/3/comments"]
        self.assertEqual(labels[0][2], {"labels": ["factory-bin"]})          # in the bin: a build used, not tried again by itself
        self.assertIn("<!-- factory-fenced path=infra/main.tf -->", comment[0][2]["body"])
        self.assertIn(hoppers.BUILDER_BINNED, comment[0][2]["body"].split("\n")[1])

    def test_a_new_version_after_a_send_back_is_held_to_it_too(self):
        work = repo()
        head = subprocess.run(["git", "-C", work, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        gh = Again(built_pr(head=head), failed=["tests"])
        result = builder.build(gh, ENV, work, PLAIN, now=NOW, fetch=lambda *a: None,
                               call=model(edit=lambda w: (pathlib.Path(w) / "infra").mkdir() or (pathlib.Path(w) / "infra/x.tf").write_text("x\n")))
        subprocess.run(["git", "-C", work, "reset", "-q", "--hard"], check=True)
        pushed = []
        from unittest import mock

        def run(command, **more):
            if "push" in command:
                pushed.append(command)
                return subprocess.CompletedProcess(command, 0, "", "")
            return subprocess.run(command, **more)
        with mock.patch.object(builder, "fetch_branch", lambda *a, **k: None):
            said = builder.record(gh, result, work, DENY, "main", now=NOW, run=run, run_gate=lambda: 0)
        self.assertEqual(pushed, [])
        self.assertIn("it tried to change `infra/x.tf`", said)
        self.assertIn("<!-- factory-fenced path=infra/x.tf -->", [w for w in gh.wrote if w[1].endswith("/comments")][0][2]["body"])


class TheMergersSecondFence(unittest.TestCase):
    def holds(self, files, cfg=DENY, ref="factory/item-3"):
        class Hub:
            repo = "example/shop"

            def pages(self, path, limit):
                return files
        stub = type("M", (), {"gh": Hub(), "cfg": cfg})()
        return merger.Merger.fence_holds(stub, {"number": 7, "head": {"ref": ref, "repo": {"full_name": "example/shop"}}})

    def test_a_built_change_touching_a_fenced_path_waits_for_a_person_whoever_pushed_it(self):
        # The list is every file the pull request changes: a person's later commit on the built branch included.
        self.assertIn("infra/main.tf, which this project keeps the builder off", self.holds([{"filename": "src/a.py"}, {"filename": "infra/main.tf"}]))
        self.assertIn("infra/old.tf", self.holds([{"filename": "src/a.py", "previous_filename": "infra/old.tf"}]))
        self.assertEqual(self.holds([{"filename": "src/a.py"}]), "")
        self.assertEqual(self.holds([{"filename": "infra/main.tf"}], cfg=PLAIN), "")                    # no fence: as before
        self.assertEqual(self.holds([{"filename": "infra/main.tf"}], ref="feature/x"), "")              # a person's own change
        self.assertIn("could not all be read", self.holds(None))


class OnTheRequestPage(unittest.TestCase):
    def test_the_refusal_is_said_from_the_builders_own_comment_only(self):
        own = {"user": {"login": "github-actions[bot]", "type": "Bot"}, "body": "x\n" + builder.fenced_mark("infra/main tf.tf")}
        forged = {"user": {"login": "mallory", "type": "User"}, "body": builder.fenced_mark("README.md")}

        class Hub:
            def __init__(self, comments):
                self.comments = comments

            def pages(self, path, limit):
                return self.comments
        self.assertEqual(intake.fenced_said(Hub([own]), [3]), "infra/main tf.tf")
        self.assertIsNone(intake.fenced_said(Hub([forged]), [3]))


if __name__ == "__main__":
    unittest.main()


class TheReviewOf219(unittest.TestCase):
    """A folder named in either list covers what is in it; names that cannot be judged; git's own files."""

    def cfg(self, key, pattern):
        return config.parse(RULED.replace("builder:\n  go: factory-go\n", f"builder:\n  go: factory-go\n  {key}: [\"{pattern}\"]\n"))

    def test_a_folder_bare_with_a_slash_or_with_stars_covers_what_is_in_it_in_both_lists(self):
        for pattern in ("infra", "infra/", "infra/**"):
            kept, only = self.cfg("keep_off", pattern), self.cfg("only", pattern)
            for path in ("infra/a.tf", "infra/deep/b.tf"):
                self.assertTrue(builder.fenced(path, kept), (pattern, path))
                self.assertFalse(builder.fenced(path, only), (pattern, path))
            # a file merely named like the folder, elsewhere or beside it, is not taken for it
            for path in ("src/infra/a.tf", "infrastructure/a.tf", "infra.md", "docs/infra"):
                self.assertFalse(builder.fenced(path, kept), (pattern, path))
                self.assertTrue(builder.fenced(path, only), (pattern, path))

    def test_in_only_a_wildcard_last_part_means_exactly_what_it_says(self):
        # (second review of #219) widening `only` lets more through, so a wildcard in the last part is never widened
        cases = {"src/*": (["src/a.py"], ["src/deep/x.py", "src"]),
                 "*": (["README.md", "setup.py"], ["src/a.py", "docs/x/y.md"]),
                 "*.py": (["setup.py"], ["src/a.py", "setup.py/x"]),
                 "docs/*.md": (["docs/a.md"], ["docs/x/a.md", "docs/a.md/b", "docs/a.txt"])}
        for pattern, (allowed, refused) in cases.items():
            only = self.cfg("only", pattern)
            for path in allowed:
                self.assertFalse(builder.fenced(path, only), (pattern, path))
            for path in refused:
                self.assertTrue(builder.fenced(path, only), (pattern, path))
        # in keep_off the wider match stays: it refuses more
        self.assertTrue(builder.fenced("src/deep/x.py", self.cfg("keep_off", "src/*")))

    def test_a_doubled_slash_is_refused_at_reading(self):
        for bad in ("src//a.py", "src//"):
            with self.assertRaises(hoppers.HopperError, msg=bad):
                hoppers.settings(self.cfg("only", bad))
        self.assertEqual(hoppers.settings(self.cfg("only", "src/"))["builder"]["only"], ["src/"])

    def test_names_that_cannot_be_judged(self):
        kept = self.cfg("keep_off", "infra/**")
        for path in ("infra./a.tf", "infra /a.tf", "src/a.py ", "src/a.", "src\\a.py", "infra\\a.tf"):
            self.assertTrue(builder.fenced(path, kept), path)
        self.assertFalse(builder.fenced("src/a.py", kept))

    def test_gits_own_files_only_where_only_names_them(self):
        kept = self.cfg("keep_off", "infra/**")
        for path in (".gitattributes", "src/.gitmodules", "docs/.GitAttributes"):
            self.assertTrue(builder.fenced(path, kept), path)
        self.assertFalse(builder.fenced("docs/.gitignore", kept))          # left to the lists: it changes what git tracks, not what a path means
        named = config.parse(RULED.replace("builder:\n  go: factory-go\n", "builder:\n  go: factory-go\n  only: [\"src/**\", src/.gitattributes]\n"))
        self.assertFalse(builder.fenced("src/.gitattributes", named))
        self.assertTrue(builder.fenced(".gitattributes", named))           # the whole path must be named, not any file of that name
        self.assertTrue(builder.fenced("src/deep/.gitattributes", named))
        self.assertTrue(builder.fenced("src/.gitmodules", named))
        self.assertFalse(builder.fenced(".gitattributes", PLAIN))          # no fence: as before
