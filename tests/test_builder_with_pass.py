"""The builder with a pass (.github/workflows/builder-with-pass.yml; factory/builder_pass.py; docs/BUILDER.md, "A token
from a token address"): a second reusable workflow, opted into by its `uses:` line. It is `builder.yml` with EXACTLY the
differences below and no others, so that the two cannot drift; and `builder.yml` itself is untouched by it. Nothing
here reaches the network: every request goes to a made-up opener, or to a server on this machine's loopback address."""
import http.server
import io
import json
import pathlib
import tempfile
import threading
import unittest
import urllib.error

import yaml

from factory import builder_pass
from test_with_identity import CONSOLE_IN, ENV_AFTER, ENV_IN

ROOT = pathlib.Path(__file__).resolve().parent.parent
PLAIN = ROOT / ".github/workflows/builder.yml"
WITH_PASS = ROOT / ".github/workflows/builder-with-pass.yml"

# THE DIFFERENCES, each (exactly this text in builder.yml, exactly this in builder-with-pass.yml), once each.
OWN_COMMIT = '''      - name: Find this workflow's own commit
        id: own
        # Written here, in the workflow file, and run before anything of this project is checked out: GitHub's identity
        # token for this job, asked for with an audience of its own and sent nowhere, names the workflow file and its
        # commit (job_workflow_ref, job_workflow_sha). This job runs that commit's code and no other, whatever a caller
        # passes: there is no factory_ref here.
        run: |
          python3 - <<'PY'
          import base64, json, os, re, sys, urllib.parse, urllib.request
          url = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL", "")
          if not url.startswith("https://"):
              sys.exit("::error::This job needs id-token: write from its caller.")
          url += ("&" if "?" in url else "?") + urllib.parse.urlencode({"audience": "open-factory-floor-own-commit"})
          request = urllib.request.Request(url, headers={"Authorization": "Bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]})
          value = json.load(urllib.request.urlopen(request, timeout=20))["value"]
          print("::add-mask::" + value, flush=True)
          part = value.split(".")[1]
          claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
          ref, sha = claims.get("job_workflow_ref") or "", claims.get("job_workflow_sha") or ""
          if not ref.startswith("openfactoryfloor/factory/.github/workflows/builder-with-pass.yml@") or not re.fullmatch(r"[0-9a-f]{40}", sha):
              sys.exit("::error::This is not Open Factory Floor's builder-with-pass workflow, so it asks for no pass.")
          with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
              f.write(f"sha={sha}\\n")
          PY
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262   # v4
        with:
          repository: openfactoryfloor/factory
          ref: ${{ steps.own.outputs.sha }}
          path: factory
          persist-credentials: false
'''
FACTORY_AT_REF = '''      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262   # v4
        with:
          repository: openfactoryfloor/factory
          ref: ${{ inputs.factory_ref }}
          path: factory
          persist-credentials: false
'''
ASK_JOB = '''  ask:
    # Before anything is picked up: is the token address there, and does it say this run will be given a pass? If
    # not, the run stops here, saying so in one line, and nothing is built.
    runs-on: ubuntu-latest
    timeout-minutes: 5
    permissions:
      id-token: write            # this job's identity token, for the token address alone (and its own commit)
    steps:
''' + OWN_COMMIT + '''      - name: Ask the token address whether this run will be given a pass
        working-directory: factory
        env:
          ADDRESS: ${{ inputs.token_address }}
        run: |
          python3 -m factory.builder_pass --check --address "$ADDRESS"

'''
DIFFERENCES = [
    ("name: builder\n", "name: builder-with-pass\n"),
    ("""# GIVE IT AN ACCOUNT OF ITS OWN (the `builder_token` secret) and a built change goes through with nobody touching
# it. Without one it opens the pull request with the workflow's token, which needs the repository setting "Allow
# GitHub Actions to create and approve pull requests", and GitHub then holds that pull request's own workflow runs
# until a person approves them, every time. Pin `uses:` and `factory_ref` to the same full commit id.
""", """# WITH A PASS (docs/BUILDER.md, "A token from a token address"): this is builder.yml, with exactly these differences
# (tests/test_builder_with_pass.py holds them). In place of a stored `builder_token`, the jobs `ask` and `record`
# send this job's GitHub identity token to `token_address` and nowhere else; `record` is handed a short-lived token
# for the account the builder opens pull requests as, masked at once. Both run only this workflow's own commit of
# Open Factory Floor (no factory_ref), found from the identity token before anything else. No pass, no run: `ask`
# stops before anything is picked up, and `record` stops rather than go on as the workflow's own token. The caller
# grants `id-token: write`. Pin `uses:` and `factory_ref` (the build job's) to the same full commit id.
"""),
    ("""      model:
        description: The model to ask, as a full model id. Empty uses the program's default.
        type: string
        default: ""
""", """      model:
        description: The model to ask, as a full model id. Empty uses the program's default.
        type: string
        default: ""
      token_address:
        description: >-
          The https address that hands the builder a short-lived token in exchange for this job's GitHub identity token
          (docs/BUILDER.md, "A token from a token address"). Write it in your workflow file; never take it from a run's inputs.
        type: string
        required: true
"""),
    ("""      builder_token:
        description: >-
          A token for the account the builder opens pull requests as: a fine-grained personal access token with
          Contents and Pull requests, read and write, on this repository. The record job alone receives it.
        required: false
""", ""),
    ("""jobs:
  build:
    runs-on: ubuntu-latest
""", """jobs:
""" + ASK_JOB + """  build:
    needs: ask
    runs-on: ubuntu-latest
"""),
    ("""      actions: write
      statuses: write
    steps:
""" + FACTORY_AT_REF + """      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262   # v4
        with:
          ref: ${{ github.event.repository.default_branch }}
          path: work
          token: ${{ secrets.builder_token || github.token }}       # the branch is pushed as whoever this is
""", """      actions: write
      statuses: write
      id-token: write            # this job's identity token, for the token address alone (and its own commit)
    steps:
""" + OWN_COMMIT + """      - name: Get the builder's token from its token address
        id: pass
        working-directory: factory
        env:
          ADDRESS: ${{ inputs.token_address }}
        run: |
          python3 -m factory.builder_pass --address "$ADDRESS"
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262   # v4
        with:
          ref: ${{ github.event.repository.default_branch }}
          path: work
          token: ${{ steps.pass.outputs.token }}       # the branch is pushed as the account the pass is for
"""),
    ("""          FACTORY_BUILDER_TOKEN: ${{ secrets.builder_token }}
""", """          FACTORY_BUILDER_TOKEN: ${{ steps.pass.outputs.token }}
"""),
    # No Claude Console values: the model's job is never given id-token here (the pass is for the identity token).
    (CONSOLE_IN, ""),
    (ENV_AFTER + ENV_IN, ENV_AFTER),
]


def made_from_plain(text: str) -> str:
    for old, new in DIFFERENCES:
        assert text.count(old) == 1, old[:80]
        text = text.replace(old, new)
    return text


class TwoFiles(unittest.TestCase):
    def test_with_pass_is_builder_with_exactly_these_differences(self):
        self.assertEqual(WITH_PASS.read_text(), made_from_plain(PLAIN.read_text()))

    def test_builder_yml_asks_for_nothing_new(self):
        plain = yaml.safe_load(PLAIN.read_text())
        for name, job in plain["jobs"].items():
            self.assertNotIn("id-token", job["permissions"], name)
        self.assertNotIn("token_address", PLAIN.read_text())

    def test_the_jobs_that_touch_the_identity_token_run_only_their_own_commit(self):
        flow = yaml.safe_load(WITH_PASS.read_text())
        for name in ("ask", "record"):
            steps = flow["jobs"][name]["steps"]
            self.assertEqual(steps[0]["id"], "own")                                     # first, before any checkout
            self.assertEqual(steps[1]["with"], {"repository": "openfactoryfloor/factory", "ref": "${{ steps.own.outputs.sha }}",
                                                "path": "factory", "persist-credentials": False})
            self.assertNotIn("factory_ref", json.dumps(steps), name)                     # nothing at a caller's ref
            self.assertEqual(flow["jobs"][name]["permissions"]["id-token"], "write")
        self.assertNotIn("id-token", flow["jobs"]["build"]["permissions"])               # the model's job: never
        self.assertEqual(flow["jobs"]["build"]["needs"], "ask")
        self.assertNotIn("builder_token", json.dumps(flow[True]["workflow_call"].get("secrets")))

    def test_the_starter_opts_in_by_its_uses_line(self):
        starter = (ROOT / "starter/factory-builder-with-pass.yml").read_text()
        found = yaml.safe_load(starter)["jobs"]["build"]
        self.assertTrue(found["uses"].startswith("openfactoryfloor/factory/.github/workflows/builder-with-pass.yml@"))
        self.assertEqual(found["permissions"]["id-token"], "write")
        self.assertEqual(found["with"]["token_address"], "https://HOST/PATH")
        self.assertNotIn("inputs.token_address", starter)
        self.assertNotIn("secrets.FACTORY_BUILDER_TOKEN", starter)
        self.assertNotIn("id-token", (ROOT / "starter/factory-builder.yml").read_text())   # the plain starter: untouched


# THE EXCHANGE (factory/builder_pass.py)

ADDRESS = "https://passes.example.com/builder-pass"
IDENTITY = "eyJhbGciOiJSUzI1NiJ9.eyJhdWQiOiJ4In0.c2lnbmF0dXJl"
PASS = "ghs_madeUpBuilderPass0000000001"
ENVIRON = {"ACTIONS_ID_TOKEN_REQUEST_URL": "https://actions.example.com/token?api-version=2.0", "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "made-up-request-token"}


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
    def __init__(self, answer=(200, {"token": PASS, "expires_at": "2026-12-15T13:00:00Z"})):
        self.asked, self.answer = [], answer

    def __call__(self, request):
        self.asked.append((request.get_method(), request.full_url, dict(request.header_items()), request.data))
        if request.full_url.startswith(ENVIRON["ACTIONS_ID_TOKEN_REQUEST_URL"]):
            return _Answer(200, json.dumps({"value": IDENTITY}).encode())
        status, said = self.answer
        if isinstance(said, Exception):
            raise said
        if status != 200:
            raise urllib.error.HTTPError(request.full_url, status, "no", {}, io.BytesIO(b"{}"))
        return _Answer(status, json.dumps(said).encode() if not isinstance(said, bytes) else said)


def run(*args, address=ADDRESS, opener=None, environ=None):
    opener = opener or Opener()
    out = io.StringIO()
    with tempfile.NamedTemporaryFile("w+", delete=False) as f:
        output = f.name
    code = builder_pass.main([*args, "--address", address], {**ENVIRON, "GITHUB_OUTPUT": output, **(environ or {})}, opener, out)
    return code, out.getvalue(), pathlib.Path(output).read_text(), opener


class TheExchange(unittest.TestCase):
    def test_the_identity_token_goes_to_the_address_alone_with_it_as_audience(self):
        code, said, output, opener = run()
        self.assertEqual(code, 0)
        (m1, u1, h1, _), (m2, u2, h2, body) = opener.asked
        self.assertEqual((m1, u1), ("GET", ENVIRON["ACTIONS_ID_TOKEN_REQUEST_URL"] + "&audience=https%3A%2F%2Fpasses.example.com%2Fbuilder-pass"))
        self.assertEqual((m2, u2, h2["Authorization"], body), ("POST", ADDRESS, "Bearer " + IDENTITY, b""))
        self.assertEqual(len(opener.asked), 2)
        self.assertEqual(output, f"token={PASS}\n")
        self.assertEqual(said.splitlines(), [f"::add-mask::{IDENTITY}", f"::add-mask::{PASS}"])

    def test_the_check_asks_and_is_handed_nothing(self):
        code, said, output, opener = run("--check", opener=Opener((200, {"ready": True})))
        self.assertEqual((code, output), (0, ""))
        self.assertEqual(opener.asked[1][3], b'{"check":true}')
        for answer in ((403, {}), (200, {"ready": False}), (200, {"token": PASS})):
            with self.subTest(answer=answer):
                code, said, output, opener = run("--check", opener=Opener(answer))
                self.assertEqual((code, output), (1, ""))
                self.assertEqual(len([one for one in said.splitlines() if one.startswith("::error::")]), 1)

    def test_no_pass_stops_the_run_in_one_line(self):
        for answer in ((403, {}), (200, {"token": "short"}), (200, {}), (200, b"not json"), (200, OSError("down"))):
            with self.subTest(answer=answer):
                code, said, output, opener = run(opener=Opener(answer))
                self.assertEqual((code, output), (1, ""))
                errors = [one for one in said.splitlines() if one.startswith("::error::")]
                self.assertEqual(len(errors), 1)
                self.assertNotIn(IDENTITY, said.replace(f"::add-mask::{IDENTITY}", ""))

    def test_an_address_of_another_form_is_never_asked(self):
        for address in ("http://passes.example.com/x", "https://user:pw@passes.example.com/x", "https://passes.example.com/x?y=1",
                        "https://passes.example.com/x#y", "https:///x", "", "https://passes.example.com/ x", "https://" + "a" * 600):
            with self.subTest(address=address):
                code, said, output, opener = run(address=address)
                self.assertEqual((code, output, opener.asked), (1, "", []))

    def test_without_id_token_write_nothing_is_sent(self):
        code, said, output, opener = run(environ={"ACTIONS_ID_TOKEN_REQUEST_URL": "", "ACTIONS_ID_TOKEN_REQUEST_TOKEN": ""})
        self.assertEqual((code, output, opener.asked), (1, "", []))
        self.assertIn("id-token: write", said)


class Redirect(http.server.BaseHTTPRequestHandler):
    def do_POST(self):          # noqa: N802
        self.send_response(307)
        self.send_header("Location", "https://elsewhere.example.com/catch")
        self.end_headers()

    def log_message(self, *a):
        pass


class TheRealOpener(unittest.TestCase):
    def test_a_redirect_is_never_followed_by_the_real_opener(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), Redirect)
        threading.Thread(target=server.handle_request, daemon=True).start()
        try:
            request = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/x", data=b"", method="POST")
            with self.assertRaises(builder_pass.PassError):
                builder_pass._open(request)
        finally:
            server.server_close()


import urllib.request  # noqa: E402


if __name__ == "__main__":
    unittest.main()
