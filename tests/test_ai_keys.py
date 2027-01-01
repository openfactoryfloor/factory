"""People's own AI keys (factory/ai_keys.py; app's `keys` and `set_key`): locked and bound to their owner, never said again, set by those who
may and nobody else. GitHub, AWS and every key here are made up."""
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from factory import ai_keys, app, kms, served, store  # noqa: E402

SHOP, SERVER = "example/shop", "https://floor.example.com"
KEY, OTHER = "-".join(("sk", "ant", "api03", "MadeUp" * 6 + "abcd")), "-".join(("sk", "ant", "api03", "Another" * 6 + "wxyz"))
ME = {"id": 7, "login": "a-person"}


class Lock:
    """KMS, made up: what it locked opens only for the same words."""
    down = None

    def __init__(self):
        self.kept = {}

    def lock(self, text, words):
        if self.down:
            raise self.down
        self.kept[name := f"locked-{len(self.kept)}"] = (text, dict(words))
        return name

    def unlock(self, name, words):
        text, had = self.kept[name]
        if had != words:
            raise kms.Refused("no")
        return text


class Hub:
    def __init__(self, **rights):
        self.said = {"id": 11, "owner": {"id": 22, "login": "example", "type": "Organization"}, "permissions": rights}

    def get(self, path, *_, **__):
        assert path == "", path
        return self.said


def made():
    return ai_keys.Keys(store.Memory(), Lock(), SERVER, clock=lambda: 1000)


def project(keys, deciding=True, **rights):
    floor = app.Projects({SHOP: "t"}, deciding=deciding, whoami=lambda: dict(ME), hub=lambda *a, **k: Hub(**rights))
    floor.hubs[SHOP], floor.ai_keys = Hub(**rights), keys
    return floor


def post(floor, path, asked):
    return app.act(floor, path, {}, json.dumps(asked).encode())


class Kept(unittest.TestCase):
    def test_it_is_kept_locked_by_number_and_said_by_its_last_four_alone(self):
        keys = made()
        said = keys.put("project", 11, f" {KEY}\n", ME)
        self.assertEqual(said, {"kind": "anthropic", "last4": "abcd", "by": "a-person", "at": 1000, "stopped": None})
        self.assertEqual(keys.look("project", 11), said)
        item = keys.store.get("ai-key/project/11").value
        self.assertEqual(set(item), {"kind", "locked", "last4", "by", "at", "stopped"})
        self.assertNotIn(KEY, json.dumps(item) + repr(keys))
        self.assertEqual(keys.locker.kept[item["locked"]], (KEY.encode(), {"factory": "ai-key", "server": SERVER, "level": "project", "owner": "11", "kind": "anthropic"}))
        keys.remove("project", 11)
        self.assertIsNone(keys.look("project", 11))

    def test_only_an_anthropic_api_key_is_taken_and_no_failure_says_it(self):
        keys = made()
        for wrong in ("", None, 5, "hello", KEY + " x", KEY.replace("api03", "oat01"), KEY.replace("api03", "admin01"), "sk-" + "x" * 40, KEY + "é"):
            with self.assertRaises(ai_keys.KeyRefused) as e:
                keys.put("person", 7, wrong, ME)
            self.assertEqual(str(e.exception), ai_keys.NOT_A_KEY)
        for down in (kms.Refused("x"), kms.Unreachable("x")):
            keys.locker.down = down
            with self.assertRaises(ai_keys.KeyRefused) as e:
                keys.put("person", 7, KEY, ME)
            self.assertEqual((str(e.exception), e.exception.__cause__), (ai_keys.NOT_KEPT, None))
        self.assertIsNone(keys.look("person", 7))

    def test_a_mark_is_for_the_key_that_was_used_and_goes_when_it_works_or_is_replaced(self):
        keys = made()
        keys.put("person", 7, KEY, ME)
        was = keys.store.get("ai-key/person/7").version
        keys.mark("person", 7, was, ai_keys.REFUSED, 401, f"invalid x-api-key {KEY}\nsee <b>")
        self.assertEqual(keys.look("person", 7)["stopped"], {"why": "refused", "status": 401, "words": "invalid x-api-key … see <b>", "at": 1000})
        keys.mark("person", 7, keys.store.get("ai-key/person/7").version, None)
        self.assertIsNone(keys.look("person", 7)["stopped"])
        keys.put("person", 7, OTHER, ME)
        keys.mark("person", 7, was, ai_keys.REFUSED, 401, "late news of the old one")
        self.assertIsNone(keys.look("person", 7)["stopped"])

    def test_anything_like_a_key_is_taken_out_of_a_providers_words(self):
        for words in (f"bad {KEY}", f"bad {KEY[:20]}", "bad " + "a1" * 20, "bad sk-ant-***wxyz"):
            self.assertEqual(ai_keys.scrubbed(words), "bad …")


class WhoMay(unittest.TestCase):
    PATH = f"/api/v1/projects/{SHOP}/keys"

    def test_the_nearest_that_works_is_in_use_and_a_writer_sees_no_more_than_the_last_four(self):
        keys = made()
        for level, number in (("person", 7), ("organisation", 22), ("project", 11)):
            keys.put(level, number, KEY, ME)
            code, said = app.answer(project(keys, push=True), self.PATH, {})
            self.assertEqual((code, said["in_use"], said["stopped"], said["may"]), (200, level, None, False))
            self.assertNotIn(KEY, json.dumps(said))
        keys.mark("project", 11, keys.store.get("ai-key/project/11").version, ai_keys.CREDIT, 400, "low")
        said = project(keys, push=True).keys(SHOP)
        self.assertEqual((said["in_use"], said["stopped"]), ("organisation", "project"))

    def test_nobody_else_is_told_anything(self):
        keys = made()
        keys.put("project", 11, KEY, ME)
        self.assertEqual(project(keys, pull=True).keys(SHOP), {"here": False})
        self.assertEqual(project(keys, deciding=False, admin=True).keys(SHOP), {"here": False})
        self.assertEqual(project(None, admin=True).keys(SHOP), {"here": False})

    def test_only_an_admin_changes_the_projects(self):
        keys = made()
        for rights in ({"push": True}, {"maintain": True, "push": True}, {"pull": True}, {}):
            self.assertEqual(post(project(keys, **rights), self.PATH, {"key": KEY})[0], 409)
        self.assertEqual(post(project(keys, deciding=False, admin=True), self.PATH, {"key": KEY})[0], 409)
        self.assertIsNone(keys.look("project", 11))
        code, said = post(project(keys, admin=True), self.PATH, {"key": KEY})
        self.assertEqual((code, said["in_use"], said["keys"]["project"]["last4"]), (200, "project", "abcd"))
        self.assertNotIn(KEY, json.dumps(said))
        code, said = post(project(keys, admin=True), self.PATH, {"key": "not one " + KEY})
        self.assertEqual((code, said["error"]), (409, ai_keys.NOT_A_KEY))
        self.assertEqual(post(project(keys, admin=True), self.PATH, {"remove": True})[1]["in_use"], None)

    def floors(self, keys, member):
        """Somebody's floors, whose membership of the organisation GitHub says is `member` (or a status it refuses with)."""
        def github(req, timeout=None):
            self.assertEqual(req.full_url, "https://api.github.com/user/memberships/orgs/example")
            if isinstance(member, int):
                raise urllib.error.HTTPError(req.full_url, member, "no", {}, io.BytesIO())
            return io.BytesIO(json.dumps(member).encode())
        mine = app.Floors("t", serving=served.Fixed([SHOP]), deciding=True, whoami=lambda: dict(ME))
        mine.ai_keys, mine.way = keys, lambda: github
        return mine

    def test_an_organisations_is_its_owners_alone_and_a_persons_their_own(self):
        keys, runs = made(), {"state": "active", "role": "admin", "organization": {"id": 22, "login": "Example"}}
        for member in ({**runs, "role": "member"}, {**runs, "state": "pending"}, {**runs, "organization": {"id": 23, "login": "another"}}, {}, 403, 404):
            mine = self.floors(keys, member)
            self.assertEqual(post(mine, "/api/v1/keys", {"key": KEY, "of": "example"})[0], 409, member)
            self.assertEqual(mine.keys("example"), {"here": True, "level": "organisation", "may": False, "key": None})
        self.assertEqual(post(self.floors(keys, 500), "/api/v1/keys", {"key": KEY, "of": "example"})[0], 409)
        self.assertIsNone(keys.look("organisation", 22))
        mine = self.floors(keys, runs)
        self.assertEqual(post(mine, "/api/v1/keys", {"key": KEY, "of": "example"})[0], 200)
        self.assertEqual(post(mine, "/api/v1/keys", {"key": OTHER})[1]["key"]["last4"], "wxyz")
        self.assertEqual([keys.look(*one)["last4"] for one in (("organisation", 22), ("person", 7))], ["abcd", "wxyz"])
        self.assertEqual(app.answer(mine, "/api/v1/keys?of=example", {})[1]["key"]["last4"], "abcd")


class WithoutAws(unittest.TestCase):
    def test_the_one_key_is_taken_from_the_start_and_said_plainly(self):
        environ = {"FACTORY_AI_KEY": KEY}
        one = ai_keys.given(environ)
        self.assertEqual((environ, one.given), ({}, {"kind": "anthropic", "last4": "abcd"}))
        self.assertEqual(project(one, push=True).keys(SHOP), {"here": False, "given": one.given})
        self.assertEqual(post(project(one, admin=True), WhoMay.PATH, {"key": KEY})[0], 409)
        with tempfile.TemporaryDirectory() as folder:
            file = pathlib.Path(folder, "key")
            file.write_text(OTHER + "\n")
            self.assertEqual(ai_keys.given({"FACTORY_AI_KEY_FILE": str(file)}).given["last4"], "wxyz")
            for wrong in ({"FACTORY_AI_KEY": KEY, "FACTORY_AI_KEY_FILE": str(file)}, {"FACTORY_AI_KEY_FILE": folder}, {"FACTORY_AI_KEY": "nonsense-" + KEY}):
                with self.assertRaises(ValueError) as e:
                    ai_keys.given(wrong)
                self.assertNotIn(KEY, str(e.exception))
        self.assertIsNone(ai_keys.given({}))

    def test_a_floor_given_it_both_ways_does_not_start(self):
        said = io.StringIO()
        with mock.patch.dict(os.environ, {"FACTORY_AI_KEY": KEY, "AWS_REGION": "eu-west-2"}), mock.patch("sys.stderr", said):
            self.assertEqual(app.build(["--repo", SHOP, "--ai-keys", "alias/made-up"]), 2)
        self.assertNotIn(KEY, said.getvalue())


if __name__ == "__main__":
    unittest.main()
