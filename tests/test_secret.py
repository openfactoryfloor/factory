"""Reading the GitHub App's client secret from AWS Secrets Manager (factory/secret.py), for a server that cannot be
handed it in its environment: the one request it makes, what it does when that is refused or cannot be made, and
that nothing of the secret or of AWS's answer is ever said. Secrets Manager is made up."""
import contextlib
import io
import os
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import made_up_aws  # noqa: E402
from factory import app, secret  # noqa: E402

VALUE = "made-up-client-secret-0123456789abcdef"
ARN = "arn:aws:secretsmanager:eu-west-2:123456789012:secret:floor/sign-in-AbCdEf"
ENV = {"AWS_REGION": "eu-west-2"}


class Fetching(unittest.TestCase):
    def setUp(self):
        self.aws = made_up_aws.Secrets({"floor/sign-in": VALUE, ARN: VALUE})

    def fetch(self, named="floor/sign-in", env=ENV):
        return secret.fetch(named, env, access=lambda: made_up_aws.ACCESS, opener=self.aws)

    def test_it_asks_secrets_manager_for_the_one_secret_by_name_or_by_arn_and_hands_back_its_value(self):
        self.assertEqual(self.fetch(), VALUE)            # (the made-up Secrets Manager checks the address, the target, the signature's service and the body)
        self.assertEqual(self.fetch(ARN, env={}), VALUE)      # an ARN says its own region
        self.assertEqual(self.aws.asked, [("floor/sign-in", secret.TIMEOUT), (ARN, secret.TIMEOUT)])

    def test_a_refusal_is_said_by_its_kind_alone_and_is_not_asked_again(self):
        for how in ("AccessDeniedException", "ResourceNotFoundException", "InvalidRequestException", "DecryptionFailure"):
            self.aws.how, self.aws.asked = how, []
            with self.assertRaises(secret.Refused) as said:
                self.fetch()
            self.assertIn(f"Secrets Manager refused ({how})", str(said.exception))
            self.assertEqual(len(self.aws.asked), 1)
            for never in (VALUE, made_up_aws.AWS_WORDS, made_up_aws.ACCESS["secret"]):
                self.assertNotIn(never, str(said.exception))
            self.assertIsNone(said.exception.__cause__)
            self.assertTrue(said.exception.__suppress_context__)      # nothing of AWS's answer rides along with it

    def test_a_secret_that_is_not_there_is_refused(self):
        with self.assertRaises(secret.Refused):
            self.fetch("floor/another")

    def test_what_may_mend_itself_is_asked_once_more_and_then_said(self):
        for how, words in (("down", "could not be reached (URLError)"), ("ThrottlingException", "will not just now (ThrottlingException)"), ("InternalServiceError", "will not just now (InternalServiceError)"),
                           ("SomethingNew", "will not just now (HTTP 400)")):
            self.aws.how, self.aws.asked = how, []
            with self.assertRaises(secret.Unreachable) as said:
                self.fetch()
            self.assertIn(words, str(said.exception))
            self.assertEqual(len(self.aws.asked), 2, how)
            for never in (VALUE, made_up_aws.AWS_WORDS, made_up_aws.ACCESS["secret"]):
                self.assertNotIn(never, str(said.exception))

    def test_a_first_try_that_failed_and_a_second_that_did_not_is_the_value(self):
        self.aws.how, self.aws.times = "down", 1
        self.assertEqual(self.fetch(), VALUE)
        self.assertEqual(len(self.aws.asked), 2)

    def test_bytes_in_place_of_text_and_names_that_are_not_names_are_refused(self):
        self.aws.held["floor/bytes"] = b"bytes"
        with self.assertRaises(secret.Refused) as said:
            self.fetch("floor/bytes")
        self.assertIn("is not text", str(said.exception))
        asked = len(self.aws.asked)
        for named, env in (("", ENV), ("two words", ENV), ("a\nb", ENV), ("arn:aws:s3:::bucket", ENV), ("floor/sign-in", {}), ("floor/sign-in", {"AWS_REGION": "nowhere"})):
            with self.assertRaises(secret.Refused):
                self.fetch(named, env)
        self.assertEqual(len(self.aws.asked), asked)     # and Secrets Manager was not asked about any of them

    def test_access_that_cannot_be_had_is_said_without_its_words(self):
        def no_access():
            raise RuntimeError(made_up_aws.ACCESS["secret"])
        with self.assertRaises(secret.Unreachable) as said:
            secret.fetch("floor/sign-in", ENV, access=no_access, opener=self.aws)
        self.assertEqual(str(said.exception), "This server's AWS access could not be read (RuntimeError).")


class AContainerToo(unittest.TestCase):
    """The same setting on a server that listens (a container): it starts with the secret it read, or not at all."""
    HOSTED = ["--hosted", "https://floor.example.com", "--sign-in", "Iv1.0123456789abcdef", "--repo", "example/shop"]

    def start(self, aws, **env):
        out, made = io.StringIO(), []

        def signins(*a, **how):
            made.append(how)
            raise OSError("stop here: nothing is listened on in a test")
        real = secret.fetch
        with mock.patch.dict(os.environ, {"AWS_REGION": "eu-west-2", **env}, clear=True), contextlib.redirect_stderr(out), contextlib.redirect_stdout(out), \
                mock.patch.object(app, "SignIns", signins), mock.patch.object(secret, "fetch", lambda named, environ: real(named, environ, access=lambda: made_up_aws.ACCESS, opener=aws)):
            code = app.main(self.HOSTED)
        return code, out.getvalue(), made

    def test_it_starts_signing_people_in_with_one_click_by_the_secret_it_read(self):
        aws = made_up_aws.Secrets({"floor/sign-in": VALUE})
        code, said, made = self.start(aws, FACTORY_SIGN_IN_SECRET_FROM="floor/sign-in")
        self.assertEqual((made[0]["secret"], aws.asked), (VALUE, [("floor/sign-in", secret.TIMEOUT)]))
        self.assertNotIn(VALUE, said)

    def test_it_does_not_start_when_the_secret_cannot_be_read_or_both_settings_are_given(self):
        aws = made_up_aws.Secrets({"floor/sign-in": VALUE})
        aws.how = "AccessDeniedException"
        code, said, made = self.start(aws, FACTORY_SIGN_IN_SECRET_FROM="floor/sign-in")
        self.assertEqual((code, made), (2, []))
        self.assertIn("Nothing was started: people sign in here with one click or not at all.", said)
        aws.how = None
        code, said, made = self.start(aws, FACTORY_SIGN_IN_SECRET_FROM="floor/sign-in", FACTORY_SIGN_IN_SECRET=VALUE)
        self.assertEqual((code, made), (2, []))
        self.assertIn("were both given: give one", said)
        self.assertNotIn(VALUE, said)

    def test_without_the_setting_secrets_manager_is_never_asked(self):
        aws = made_up_aws.Secrets({"floor/sign-in": VALUE})
        code, said, made = self.start(aws)
        self.assertEqual((made[0]["secret"], aws.asked), ("", []))


if __name__ == "__main__":
    unittest.main()
