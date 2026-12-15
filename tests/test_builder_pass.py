"""The builder's token from a token address (factory/builder_pass.py; docs/BUILDER.md, "A token from a token address").
Nothing here reaches the network: every request goes to a made-up opener, which records it."""
import io
import json
import pathlib
import tempfile
import unittest
import urllib.error

import yaml

from factory import builder_pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
ADDRESS = "https://passes.example.com/builder-pass"
IDENTITY = "eyJhbGciOiJSUzI1NiJ9.eyJhdWQiOiJ4In0.c2lnbmF0dXJl"
PASS = "ghs_madeUpBuilderPass0000000001"
ENVIRON = {"ACTIONS_ID_TOKEN_REQUEST_URL": "https://actions.example.com/token?api-version=2.0",
           "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "made-up-request-token"}


class _Answer:
    def __init__(self, status, body):
        self.status, self.body = status, body

    def read(self, _=None):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Opener:
    """Answers GitHub's identity token request and the address's, and records every request it is asked to make."""

    def __init__(self, answer=(200, {"token": PASS, "expires_at": "2026-12-15T13:00:00Z"}), identity=IDENTITY):
        self.asked, self.answer, self.identity = [], answer, identity

    def __call__(self, request):
        self.asked.append((request.get_method(), request.full_url, dict(request.header_items()), request.data))
        if request.full_url.startswith(ENVIRON["ACTIONS_ID_TOKEN_REQUEST_URL"]):
            return _Answer(200, json.dumps({"value": self.identity}).encode())
        status, said = self.answer
        if isinstance(said, Exception):
            raise said
        if status != 200:
            raise urllib.error.HTTPError(request.full_url, status, "no", {}, io.BytesIO(b"{}"))
        return _Answer(status, json.dumps(said).encode() if not isinstance(said, bytes) else said)


def run(address=ADDRESS, opener=None, environ=None):
    opener = opener or Opener()
    out = io.StringIO()
    with tempfile.NamedTemporaryFile("w+", delete=False) as f:
        output = f.name
    code = builder_pass.main(["--address", address], {**ENVIRON, "GITHUB_OUTPUT": output, **(environ or {})}, opener, out)
    return code, out.getvalue(), pathlib.Path(output).read_text(), opener


class TheExchange(unittest.TestCase):
    def test_the_identity_token_goes_to_the_address_alone_with_it_as_audience(self):
        code, said, output, opener = run()
        self.assertEqual(code, 0)
        (m1, u1, h1, _), (m2, u2, h2, body) = opener.asked
        self.assertEqual((m1, u1), ("GET", ENVIRON["ACTIONS_ID_TOKEN_REQUEST_URL"] + "&audience=https%3A%2F%2Fpasses.example.com%2Fbuilder-pass"))
        self.assertEqual(h1["Authorization"], "Bearer made-up-request-token")
        self.assertEqual((m2, u2, h2["Authorization"], body), ("POST", ADDRESS, "Bearer " + IDENTITY, b""))
        self.assertEqual(len(opener.asked), 2)                                       # sent nowhere else
        self.assertEqual(output, f"token={PASS}\n")

    def test_both_are_masked_before_anything_else_and_never_printed(self):
        code, said, output, opener = run()
        lines = said.splitlines()
        self.assertEqual(lines, [f"::add-mask::{IDENTITY}", f"::add-mask::{PASS}"])
        self.assertNotIn(PASS, said.replace(f"::add-mask::{PASS}", ""))

    def test_an_address_of_another_form_is_never_asked(self):
        for address in ("http://passes.example.com/x", "https://user:pw@passes.example.com/x", "https://passes.example.com/x?y=1",
                        "https://passes.example.com/x#y", "https:///x", "", "https://passes.example.com/ x", "https://" + "a" * 600):
            with self.subTest(address=address):
                code, said, output, opener = run(address)
                self.assertEqual((code, output, opener.asked), (0, "", []))
                self.assertIn("::warning::", said)

    def test_a_redirect_is_never_followed(self):
        class Redirecting(Opener):
            def __call__(self, request):
                if request.full_url == ADDRESS:
                    self.asked.append(("POST", ADDRESS, {}, b""))
                    raise builder_pass.PassError("The token address answered with a redirect, which is never followed.")
                return super().__call__(request)
        code, said, output, opener = run(opener=Redirecting())
        self.assertEqual(output, "")
        self.assertIn("redirect", said)
        handler = builder_pass._NoRedirect()
        with self.assertRaises(builder_pass.PassError):
            handler.redirect_request(None, None, 302, "Found", {}, "https://elsewhere.example.com/")

    def test_anything_amiss_is_a_warning_and_no_token(self):
        for answer in ((403, {}), (200, {"token": "short"}), (200, {"token": "has space in it 0000000"}), (200, {}), (200, b"not json"),
                       (200, OSError("down"))):
            with self.subTest(answer=answer):
                code, said, output, opener = run(opener=Opener(answer))
                self.assertEqual((code, output), (0, ""))
                self.assertIn("::warning::", said)
                self.assertNotIn(IDENTITY, said.replace(f"::add-mask::{IDENTITY}", ""))

    def test_without_id_token_write_nothing_is_sent(self):
        code, said, output, opener = run(environ={"ACTIONS_ID_TOKEN_REQUEST_URL": "", "ACTIONS_ID_TOKEN_REQUEST_TOKEN": ""})
        self.assertEqual((output, opener.asked), ("", []))
        self.assertIn("id-token: write", said)


class TheWorkflow(unittest.TestCase):
    def setUp(self):
        self.flow = yaml.safe_load((ROOT / ".github/workflows/builder.yml").read_text())
        self.record = self.flow["jobs"]["record"]

    def test_off_unless_set_and_a_stored_token_wins(self):
        self.assertEqual(self.flow[True]["workflow_call"]["inputs"]["token_address"]["default"], "")
        step = next(one for one in self.record["steps"] if one.get("id") == "pass")
        self.assertEqual(step["if"], "inputs.token_address != '' && env.HAS_BUILDER_TOKEN != 'true'")
        self.assertEqual(self.record["env"]["HAS_BUILDER_TOKEN"], "${{ secrets.builder_token != '' }}")
        self.assertEqual(step["env"], {"ADDRESS": "${{ inputs.token_address }}"})
        self.assertEqual(step["run"].strip(), 'python3 -m factory.builder_pass --address "$ADDRESS"')

    def test_the_token_is_used_exactly_where_builder_token_is(self):
        work = next(one for one in self.record["steps"] if (one.get("with") or {}).get("path") == "work")
        self.assertEqual(work["with"]["token"], "${{ secrets.builder_token || steps.pass.outputs.token || github.token }}")
        recording = next(one for one in self.record["steps"] if "FACTORY_BUILDER_TOKEN" in (one.get("env") or {}))
        self.assertEqual(recording["env"]["FACTORY_BUILDER_TOKEN"], "${{ secrets.builder_token || steps.pass.outputs.token }}")
        names = [one.get("id") or (one.get("with") or {}).get("path") for one in self.record["steps"]]
        self.assertLess(names.index("pass"), names.index("work"))                    # before the branch is checked out

    def test_only_the_record_job_may_ask_for_an_identity_token(self):
        self.assertEqual(self.record["permissions"].get("id-token"), "write")
        self.assertNotIn("id-token", self.flow["jobs"]["build"]["permissions"])     # the job with the model's credential never
        self.assertEqual(self.flow["permissions"], {})

    def test_the_starter_grants_it_and_writes_the_address_in_the_file(self):
        starter = (ROOT / "starter/factory-builder.yml").read_text()
        self.assertEqual(yaml.safe_load(starter)["jobs"]["build"]["permissions"]["id-token"], "write")
        self.assertIn("# token_address: https://HOST/PATH", starter)
        self.assertNotIn("inputs.token_address", starter)                           # never from a run's inputs


if __name__ == "__main__":
    unittest.main()
