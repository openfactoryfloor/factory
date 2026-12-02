"""Starting a hosted server with a shared store (`--store`), and without: what it needs, what it refuses, and that
a server started without one loads nothing of it and is made of exactly what it always was."""
import contextlib
import datetime
import io
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import made_up_aws  # noqa: E402
from factory import app, keep, kms, shared, store  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
KEY = "arn:aws:kms:eu-west-2:123456789012:key/11111111-2222-3333-4444-555555555555"      # made up
HOSTED = ("--hosted", "https://floor.example.com", "--sign-in", "Iv1.0123456789abcdef", "--repo", "example/shop")
AWS = {"AWS_REGION": "eu-west-2", "AWS_ACCESS_KEY_ID": made_up_aws.ACCESS["id"], "AWS_SECRET_ACCESS_KEY": made_up_aws.ACCESS["secret"]}
WHOLE = ("--keep", "s3://factory-kept/floors/shop", "--keep-sign-ins", KEY, "--store", "dynamodb://factory-floor")


class Starting(unittest.TestCase):
    def setUp(self):
        self.table, self.s3 = made_up_aws.Table(), made_up_aws.Bucket()

    def run_main(self, *argv, env=None):
        """Start the server as far as making its sign-ins, with AWS made up. -> (exit code, what it said, what the sign-ins were made with)"""
        out, err, made = io.StringIO(), io.StringIO(), []

        def signins(*a, **how):
            made.append((a, how))
            raise OSError("stop here: nothing is listened on in a test")
        when = lambda: datetime.datetime(2026, 1, 16, tzinfo=datetime.timezone.utc)      # noqa: E731
        real_named, real_keeper = store.named, keep.keeper

        def named(where, environ, space=""):
            found = real_named(where, environ, space)
            return store.Dynamo(found.table, found.region, found.space, access=lambda: made_up_aws.ACCESS, opener=self.table)

        def keeper(where, environ):
            found = real_keeper(where, environ)
            return keep.Bucket(found.bucket, found.prefix, found.region, access=lambda: made_up_aws.ACCESS, opener=self.s3, clock=when) if isinstance(found, keep.Bucket) else found
        with mock.patch.dict(os.environ, env if env is not None else AWS, clear=True), contextlib.redirect_stderr(err), contextlib.redirect_stdout(out), \
                mock.patch.object(shared, "SignIns", signins), mock.patch.object(app, "SignIns", signins), mock.patch.object(store, "named", named), mock.patch.object(keep, "keeper", keeper):
            try:
                code = app.main(list(argv))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue() + err.getvalue(), made

    def test_a_server_given_a_table_shares_it_and_keeps_sessions_there_locked(self):
        code, said, made = self.run_main(*HOSTED, *WHOLE, "--decide")
        (client, project, table, key, address), how = made[0]
        self.assertEqual((client, project, address), ("Iv1.0123456789abcdef", "example/shop", "https://floor.example.com"))
        self.assertIsInstance(table, store.Dynamo)
        self.assertEqual((table.table, table.region, table.space), ("factory-floor", "eu-west-2", "floor.example.com"))
        self.assertIsInstance(key, kms.Key)
        place, history_name, cost_name = how["places"]["example/shop"]
        self.assertEqual((place.bucket, place.prefix, history_name, cost_name), ("factory-kept", "floors/shop", "example__shop.history.json", "example__shop.cost.json"))
        self.assertEqual((how["deciding"], how["let_in"]), (True, "write"))
        self.assertIn("Sessions are kept in the table, every token locked by AWS KMS", said)
        self.assertEqual([op for op, *_ in self.table.asked], ["GetItem"])       # the table was asked once whether it is there

    def test_the_environment_names_the_table_as_well_as_the_flag(self):
        code, said, made = self.run_main(*HOSTED, *WHOLE[:4], env={**AWS, "FACTORY_STORE": "dynamodb://factory-floor"})
        self.assertEqual(made[0][0][2].table, "factory-floor")

    def test_several_projects_each_keep_their_history_and_cost_in_a_folder_of_their_own(self):
        code, said, made = self.run_main("--hosted", "https://floor.example.com", "--sign-in", "Iv1.0123456789abcdef", "--repo", "example/shop", "--repo", "Example/Till", *WHOLE)
        places = made[0][1]["places"]
        self.assertEqual({name: (place.prefix, history, cost) for name, (place, history, cost) in places.items()},
                         {"example/shop": ("floors/shop/example/shop", "history.json", "cost.json"), "Example/Till": ("floors/shop/example/till", "history.json", "cost.json")})

    def test_what_an_earlier_run_kept_of_sign_ins_in_the_bucket_is_removed(self):
        self.s3.held["/floors/shop/sign-ins.json"] = '{"format": 1, "server": "https://floor.example.com", "sessions": [{"session": "x"}]}'
        self.run_main(*HOSTED, *WHOLE)
        self.assertEqual(self.s3.held["/floors/shop/sign-ins.json"], '{"format": 1, "sessions": []}')      # sessions are in the table now, and nowhere else

    def test_a_store_without_everything_it_needs_is_refused_before_anything_is_started(self):
        with tempfile.TemporaryDirectory() as tmp:
            for argv, env, why in (
                    (("--sign-in", "Iv1.0123456789abcdef", "--repo", "example/shop", "--store", "dynamodb://factory-floor"), AWS, "--store goes with --hosted"),
                    ((*HOSTED, "--store", "dynamodb://factory-floor"), AWS, "--store goes with --hosted"),
                    ((*HOSTED, "--keep", "s3://factory-kept/floors", "--store", "dynamodb://factory-floor"), AWS, "--keep-sign-ins KEY"),      # no key: no token is ever in the table unlocked
                    ((*HOSTED, "--keep", tmp, "--keep-sign-ins", KEY, "--store", "dynamodb://factory-floor"), AWS, "--keep s3://"),            # a directory is one copy's own
                    ((*HOSTED, *WHOLE[:4], "--store", "factory-floor"), AWS, "--store takes dynamodb://TABLE"),
                    ((*HOSTED, *WHOLE[:4], "--store", "dynamodb://x"), AWS, "--store takes dynamodb://TABLE")):
                code, said, made = self.run_main(*argv, env=env)
                self.assertEqual((code, made), (2, []), argv)
                self.assertIn(why, said)
                self.assertIn("Nothing was started", said)
        self.assertEqual((self.table.asked, self.s3.asked), ([], []))

    def test_a_table_that_is_not_there_or_may_not_be_used_is_said_and_nothing_is_started(self):
        for how, why in (("ResourceNotFoundException", "table is not there"), ("AccessDeniedException", "The store refused (AccessDeniedException)")):
            self.table.how = how
            code, said, made = self.run_main(*HOSTED, *WHOLE)
            self.assertEqual((code, made), (2, []), how)
            self.assertIn(why, said)
            for secret in (made_up_aws.AWS_WORDS, made_up_aws.ACCESS["secret"]):
                self.assertNotIn(secret, said)

    def test_a_table_that_cannot_be_reached_just_now_is_said_and_the_server_starts(self):
        self.table.how = "ThrottlingException"
        code, said, made = self.run_main(*HOSTED, *WHOLE)
        self.assertEqual(len(made), 1)                   # until the store answers nobody is taken to be signed in (shared.SignIns)
        self.assertIn("The store: The store will not just now (ThrottlingException).", said)


class WithoutAStore(unittest.TestCase):
    SCRIPT = """
import os, sys, tempfile
from unittest import mock
sys.path.insert(0, {root!r})
from factory import app
seen = []
def handler(projects, page, signins=None, site=None, callers=None):
    seen.append((type(signins), callers, signins))
    raise OSError("stop here: nothing is listened on in a test")
with tempfile.TemporaryDirectory() as tmp, mock.patch.object(app, "handler", handler):
    code = app.main(["--hosted", "https://floor.example.com", "--sign-in", "Iv1.0123456789abcdef", "--repo", "example/shop", "--keep", tmp, "--decide"])
kind, callers, signins = seen[0]
assert kind is app.SignIns, kind                         # the sign-ins it always had, held in memory
assert callers is None                                   # and the per-caller limit it always had (app.Callers, made by the handler)
assert type(signins.rooms["example/shop"]) is app.Room and type(signins.rooms["example/shop"].asked) is dict
assert not [name for name in sys.modules if name in ("factory.shared", "factory.store")], "the shared store was loaded"
print("as it always was")
"""

    def test_a_server_started_without_a_store_loads_nothing_of_it_and_is_made_of_what_it_always_was(self):
        done = subprocess.run([sys.executable, "-c", self.SCRIPT.format(root=str(ROOT))], capture_output=True, text=True, timeout=60, env={"PATH": os.environ.get("PATH", "")})
        self.assertEqual((done.returncode, done.stdout.strip().splitlines()[-1:]), (0, ["as it always was"]), done.stderr)

    def test_the_handler_is_told_of_a_store_only_by_the_sign_ins_it_is_given(self):
        source = (ROOT / "factory" / "app.py").read_text()
        self.assertEqual(source.count("from . import shared"), 1)              # loaded in one place: where a table was named
        self.assertIsNone(re.search(r"\bshared(_store)?\.[A-Za-z_]+\(", source.split("def main(")[0]))      # and used nowhere else: the handler only asks its sign-ins

if __name__ == "__main__":
    unittest.main()
