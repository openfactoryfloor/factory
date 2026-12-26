"""Asking for an update (factory/update_ask.py, the last step of .github/workflows/merger-with-pass.yml, v0.121.0):
one POST of the job's identity token to the update address and nowhere else, handed nothing, and never failing the
run. Nothing leaves the machine: GitHub's token service and the address are made up."""
import io
import json
import pathlib
import unittest
import urllib.error

import yaml

from factory import update_ask

ROOT = pathlib.Path(__file__).resolve().parent.parent
ADDRESS = "https://updates.example.com/update-ask"
IDENTITY = "aaaa.bbbb.cccc"
ENV = {"ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.actions.example.com/?x=1", "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "runner-bearer"}


class Answer:
    def __init__(self, status, body):
        self.status, self._body = status, body

    def read(self, most=-1):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Opener:
    def __init__(self, answer=(200, b'{"update":"opened"}'), refuse=None):
        self.sent, self.answer, self.refuse = [], answer, refuse

    def __call__(self, request):
        self.sent.append(request)
        if request.full_url.startswith("https://token.actions.example.com/"):
            return Answer(200, json.dumps({"value": IDENTITY}).encode())
        if self.refuse is not None:
            raise self.refuse
        return Answer(*self.answer)


def run(opener, environ=ENV, address=ADDRESS):
    out = io.StringIO()
    code = update_ask.main(["--address", address], environ=environ, opener=opener, out=out)
    return code, out.getvalue()


class TheAsk(unittest.TestCase):
    def test_one_post_to_the_address_with_the_identity_token_and_an_empty_body(self):
        opener = Opener()
        code, said = run(opener)
        self.assertEqual(code, 0)
        token_ask, post = opener.sent
        self.assertIn("audience=https%3A%2F%2Fupdates.example.com%2Fupdate-ask", token_ask.full_url)
        self.assertEqual((post.full_url, post.get_method(), post.data), (ADDRESS, "POST", b""))
        self.assertEqual(post.get_header("Authorization"), "Bearer " + IDENTITY)
        self.assertIn("::add-mask::" + IDENTITY, said)                   # masked at once
        self.assertIn("::notice::" + update_ask.SAID, said)
        self.assertNotIn(IDENTITY, said.replace("::add-mask::" + IDENTITY, ""))

    def test_anything_but_opened_says_nothing_and_never_fails(self):
        cases = {"no": Opener((200, b'{"update":"none"}')), "refused": Opener(refuse=urllib.error.HTTPError(ADDRESS, 403, "no", None, io.BytesIO(b"{}"))),
                 "not json": Opener((200, b"<html>")), "unreached": Opener(refuse=TimeoutError()), "other status": Opener((202, b'{"update":"opened"}')),
                 "more": Opener((200, b'{"update":"opened","token":"ghs_x"}'))}
        for name, opener in cases.items():
            with self.subTest(name):
                code, said = run(opener)
                self.assertEqual(code, 0)
                self.assertNotIn("::notice::", said)
                self.assertNotIn("::error::", said)

    def test_no_identity_token_no_address_or_a_bad_address_asks_nothing_and_never_fails(self):
        for environ, address in (({}, ADDRESS), (ENV, ""), (ENV, "http://updates.example.com/x"), (ENV, "https://u:p@updates.example.com/x"),
                                 (ENV, ADDRESS + "?a=1")):
            with self.subTest(address=address, environ=bool(environ)):
                opener = Opener()
                code, said = run(opener, environ, address)
                self.assertEqual(code, 0)
                self.assertFalse([one for one in opener.sent if one.full_url.startswith("https://updates.")])
                self.assertEqual(said, "")
        self.assertEqual(update_ask.main(["--nonsense"], environ=ENV, opener=Opener(), out=io.StringIO()), 0)


class TheStep(unittest.TestCase):
    def test_last_in_the_sweep_only_and_never_failing_the_run(self):
        flow = yaml.safe_load((ROOT / ".github/workflows/merger-with-pass.yml").read_text())
        step = flow["jobs"]["merge"]["steps"][-1]
        self.assertIn("factory.update_ask", step["run"])
        self.assertTrue(step["run"].strip().endswith("|| true"))
        self.assertIs(step["continue-on-error"], True)
        self.assertEqual(step["if"], "${{ !cancelled() && inputs.sweep && inputs.update_address != '' }}")
        self.assertEqual(step["env"], {"ADDRESS": "${{ inputs.update_address }}"})       # no token of anybody's, no secret
        self.assertEqual(flow[True]["workflow_call"]["inputs"]["update_address"]["default"], "")
        self.assertNotIn("update_address", (flow[True]["workflow_call"].get("secrets") or {}))
        starter = yaml.safe_load((ROOT / "starter/factory-merger-with-pass.yml").read_text())
        self.assertEqual(starter["jobs"]["merge"]["with"]["update_address"], "")       # empty: nothing is asked
        self.assertEqual(starter["jobs"]["merge"]["with"]["sweep"], "${{ github.event_name == 'schedule' }}")

    def test_the_plain_merger_never_asks(self):
        self.assertNotIn("update", (ROOT / ".github/workflows/merger.yml").read_text().replace("updated", ""))
