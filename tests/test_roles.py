"""What role a person holds, on a floor given FACTORY_ROLES (factory/roles.py; app.Floors.role): the mark the floor
reads itself, the office it asks only where the mark is, everything doubtful closed, the token nowhere it should not
be; and a floor without the setting exactly as it was. AWS, GitHub and the office are made up, and so is every token."""
import ast
import json
import os
import pathlib
import subprocess
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import made_up_aws  # noqa: E402
import made_up_http as httperror  # noqa: E402
import test_floor_shell as shell  # noqa: E402
import test_listed as tl  # noqa: E402
import test_on_lambda as lam  # noqa: E402
from factory import app, reach, roles, store  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
ORG, LOGIN = 7001, "example"
TOKEN = "ghu_" + "MARKEDmadeUpToken0123456789"                # searched for in everything said
OFFICE = {"FACTORY_ROLES": "factory-floor-roles"}      # (the made-up AWS has one table, factory-floor: the marks have names of their own in it)
MARK = f"roleson/{ORG}"


class Office:
    """The office's function, made up, behind Lambda's Invoke. `says`: the answer, or an exception."""

    def __init__(self, says=None, headers=None, status=200):
        self.says, self.headers, self.status, self.asked = says, headers, status, []

    def __call__(self, req, timeout=None):
        self.asked.append((req.full_url, dict(req.header_items()), json.loads(req.data), timeout))
        if isinstance(self.says, BaseException):
            raise self.says
        return made_up_aws.Resp(self.says, self.headers, self.status)


class Asked(unittest.TestCase):
    def setUp(self):
        self.said, self.marks = [], store.Memory()

    def ask(self, office, token=TOKEN, account=ORG, login=LOGIN):
        made = roles.Roles("example-service-roles", self.marks, "eu-west-2", access=lambda: dict(made_up_aws.ACCESS), opener=office, say=self.said.append)
        return made.ask(account, login, token)

    def test_with_no_mark_roles_are_off_and_the_office_is_not_called(self):
        office = Office(AssertionError("called"))
        self.assertEqual(self.ask(office), "off")
        self.assertEqual((office.asked, self.said), ([], []))

    def test_an_accounts_name_is_any_the_floor_itself_takes(self):
        """A name with an underscore or a dot is no fault: off with no mark, and the office's answer with one."""
        self.assertEqual(roles.LOGIN.pattern, reach.ACCOUNT.pattern)
        for login in ("example_shop", "example.shop", "_example", "a" * 100):
            self.assertEqual(self.ask(Office(AssertionError("called")), login=login), "off", login)
        self.marks.put(MARK, {"on": True})
        for login in ("example_shop", "example.shop"):
            office = Office({"who": "member"})
            self.assertEqual(self.ask(office, login=login), "member", login)
            self.assertEqual(office.asked[0][2]["who"]["login"], login)
        self.assertEqual(self.said, [])

    def test_with_the_mark_whatever_it_holds_the_office_is_asked_once_and_waited_for(self):
        for value, until in (({"on": True}, None), ({}, None), ({"on": False}, None), ({"on": True}, 5)):      # (the last lapsed long ago: still there)
            self.marks.put(MARK, value, until)
            for word in ("owner", "manager", "member", "none"):
                office = Office({"who": word})
                self.assertEqual(self.ask(office), word)
                (url, headers, sent, timeout), = office.asked
                self.assertEqual(url, "https://lambda.eu-west-2.amazonaws.com/2015-03-31/functions/example-service-roles/invocations")
                self.assertEqual({k.lower(): v for k, v in headers.items()}["x-amz-invocation-type"], "RequestResponse")
                self.assertEqual((sent, timeout), ({"who": {"account": ORG, "login": LOGIN, "token": TOKEN}}, roles.TIMEOUT))
                self.assertNotIn(TOKEN, url + json.dumps(headers))
        self.assertEqual(self.said, [])

    def test_a_mark_that_cannot_be_read_is_unknown_and_the_office_is_not_called(self):
        for no in (store.Refused(TOKEN), store.Missing("x"), store.Unreachable("x"), store.unusable(), RuntimeError(TOKEN)):
            self.said, office = [], Office({"who": "owner"})
            with mock.patch.object(self.marks, "there", side_effect=no):
                self.assertEqual(self.ask(office), "unknown")
            self.assertEqual((office.asked, self.said), ([], [f"roles.mark {ORG}"]))

    def test_every_other_answer_of_the_offices_is_unknown_a_missing_record_and_off_among_them(self):
        self.marks.put(MARK, {"on": True})
        loud = json.dumps({"errorMessage": TOKEN}).encode()
        for office in (Office({"who": "unknown"}), Office({"who": "off"}), Office({"who": "Owner"}), Office({"who": None}), Office({"who": ["owner"]}), Office({"who": "owner", "more": 1}),
                       Office({"office": "refused"}), Office({}), Office([]), Office(b"null"), Office(b""), Office(b"not json " + TOKEN.encode()), Office(b'"owner"'), Office(b" " * 1001),
                       Office({"who": "owner"}, {"X-Amz-Function-Error": "Unhandled"}), Office(loud, {"X-Amz-Function-Error": "Unhandled"}), Office({"who": "owner"}, status=202),
                       Office(httperror.HTTPError("u", 403, TOKEN, {}, None)), Office(urllib.error.URLError(TOKEN)), Office(TimeoutError()), Office(ValueError(TOKEN))):
            self.said = []
            self.assertEqual(self.ask(office), "unknown", office.says)
            self.assertEqual(len(office.asked), 1)                       # never asked again by itself
            self.assertIn(self.said, ([f"roles.office {ORG}"], [f"roles.answer {ORG}"]))

    def test_only_an_access_token_is_sent_and_only_for_an_account_by_its_number(self):
        self.marks.put(MARK, {"on": True})
        office = Office({"who": "owner"})
        for token in (None, "", "ghr_" + "a" * 40, "gho_" + "a" * 40, "ghs_" + "a" * 40, "ghu_short", TOKEN + "\n", "ghu_" + "a" * 4093, TOKEN.encode()):
            self.assertEqual(self.ask(office, token), "unknown", token)
        for account in (None, 0, -1, True, str(ORG), float(ORG)):
            self.assertEqual(self.ask(office, account=account), "unknown", account)
        for login in (None, "", "a/b", "a\n", "a b", ".a", "a" * 101):
            self.assertEqual(self.ask(office, login=login), "unknown", login)
        self.assertEqual(office.asked, [])
        self.assertNotIn("MARKED", " ".join(self.said) + repr(roles.Roles("abc-roles", self.marks, "eu-west-2")))


class TheMarkRead(unittest.TestCase):
    """`there`: False only when the store said that nothing is under the name."""

    def dynamo(self, answer):
        def opener(req, timeout=None):
            if isinstance(answer, BaseException):
                raise answer
            return made_up_aws.Resp(answer)
        return store.Dynamo("example-service", "eu-west-2", roles.SPACE, access=lambda: dict(made_up_aws.ACCESS), opener=opener)

    def test_dynamodb(self):
        self.assertIs(self.dynamo({}).there(MARK), False)
        for item in ({}, {"name": {"S": "x"}}, {"value": {"S": "not json"}}, {"value": {"S": "{}"}, "version": {"S": "v"}, "until": {"N": "5"}}):
            self.assertIs(self.dynamo({"Item": item}).there(MARK), True, item)          # there, whatever it holds
        for answer in ({"Other": 1}, [], b"no", OSError("x"), httperror.HTTPError("u", 400, "no", {}, None)):
            with self.assertRaises(store.StoreError):
                self.dynamo(answer).there(MARK)

    def test_memory_means_the_same(self):
        held = store.Memory(clock=lambda: 100.0)
        self.assertIs(held.there(MARK), False)
        held.put(MARK, {}, until=5)
        self.assertIs(held.there(MARK), True)


class OnTheFloor(unittest.TestCase):
    """A listed floor on Lambda, as test_listed's, whose list says each account's number."""

    def start(self, says=None, mark=False, number=ORG, **settings):
        self.floor = tl.Floor(self, **{**OFFICE, **settings})
        real = reach.reachable
        patch = mock.patch.object(reach, "reachable", lambda hub: (lambda found: found._replace(installations=tuple(one._replace(number=number) for one in found.installations)))(real(hub)))
        patch.start()
        self.addCleanup(patch.stop)
        self.mine = self.floor.sign_in()[2]
        self.floor.floors(self.mine).token = TOKEN
        self.office = Office(says)
        made = self.floor.copy.signins.roles
        if made is not None:
            made.opener = lambda req, timeout=None: self.office(req, timeout)
        if mark:
            self.mark()

    def mark(self):
        store.named("dynamodb://factory-floor", os.environ, space=roles.SPACE).put(MARK, {"on": True})

    def role(self, of="example", mine=None):
        return self.floor.ask(mine or self.mine, "/api/v1/role?of=" + of)

    def test_a_floor_without_the_setting_has_no_roles_asks_nothing_and_says_nothing_of_them(self):
        self.start(FACTORY_ROLES=None)
        self.assertIsNone(self.floor.copy.signins.roles)
        asked = len(self.floor.world.table.asked)
        self.assertEqual(self.role()[0], 404)
        self.assertNotIn("roles", self.floor.ask(self.mine, "/api/v1/me")[1])
        self.assertFalse([one for one in self.floor.world.table.asked[asked:] if "roleson" in json.dumps(one, default=str)])

    def test_an_account_without_the_mark_is_off_and_one_with_it_is_the_offices_answer(self):
        self.start({"who": "manager"})
        self.assertIs(self.floor.ask(self.mine, "/api/v1/me")[1]["roles"], True)
        self.assertEqual(self.role(), (200, {"account": "example", "role": "off"}))
        self.assertEqual(self.office.asked, [])
        self.mark()
        self.floor.later(roles.KEPT_SECONDS + 1)
        self.assertEqual(self.role("Example"), (200, {"account": "example", "role": "manager"}))
        self.assertEqual(self.office.asked[0][2], {"who": {"account": ORG, "login": "example", "token": TOKEN}})
        self.assertNotIn(TOKEN, self.floor.world.log())

    def test_an_answer_is_kept_five_minutes_and_unknown_for_seconds(self):
        self.start({"who": "owner"}, mark=True)
        for _ in range(3):
            self.role()
        self.floor.later(roles.KEPT_SECONDS - 1)
        self.role()
        self.assertEqual(len(self.office.asked), 1)
        self.floor.later(2)
        self.office.says = TimeoutError()
        self.assertEqual(self.role()[1]["role"], "unknown")              # and never the role held before
        self.assertEqual(self.role()[1]["role"], "unknown")
        self.assertEqual(len(self.office.asked), 2)
        self.floor.later(roles.UNKNOWN_SECONDS + 1)
        self.office.says = {"who": "member"}
        self.assertEqual(self.role()[1]["role"], "member")

    def test_what_one_session_was_told_is_no_other_sessions(self):
        self.start({"who": "owner"}, mark=True)
        self.assertEqual(self.role()[1]["role"], "owner")
        other = self.floor.sign_in()[2]
        self.floor.floors(other).token = TOKEN + "2"
        self.office.says = {"who": "none"}
        self.assertEqual(self.role(mine=other)[1]["role"], "none")
        self.assertEqual(self.role()[1]["role"], "owner")
        self.assertEqual(self.office.asked[1][2]["who"]["token"], TOKEN + "2")
        self.assertEqual(self.floor.ask(None, "/api/v1/role?of=example")[0], 401)

    def test_an_account_github_does_not_list_or_gives_no_number_for_is_not_answered_about(self):
        self.start({"who": "owner"}, mark=True)
        for of in ("elsewhere", "", "example&of=example", "example/x"):
            self.assertEqual(self.role(of)[0], 404, of)
        self.doCleanups()
        self.start({"who": "owner"}, mark=True, number=None)
        self.assertEqual(self.role()[0], 404)
        self.assertEqual(self.office.asked, [])

    def test_nothing_obeys_a_role_yet(self):
        """Whatever the office says, everything else answers as on a floor without the setting."""
        def everything():
            return [self.floor.listing(self.mine), self.floor.about(self.mine, tl.SHOP), self.floor.ask(self.mine, "/api/v1/repositories")[1]["repositories"]]
        self.start(FACTORY_ROLES=None)
        before = everything()
        self.doCleanups()
        for word in ("none", "unknown", "member"):
            self.start({"who": word}, mark=True)
            self.assertEqual(self.role()[1]["role"], word)
            self.assertEqual(everything(), before, word)
            self.doCleanups()

    def test_the_page_is_never_sent_a_number(self):
        self.start({"who": "owner"}, mark=True)
        self.assertNotIn(str(ORG), json.dumps([self.role(), self.floor.ask(self.mine, "/api/v1/repositories")]))


class Start(unittest.TestCase):
    refused = tl.Settings.refused

    def test_what_cannot_be_is_refused_at_start(self):
        listed = {"FACTORY_PROJECTS": "store", "GITHUB_REPOSITORY": None}
        self.refused("goes with --projects store", **OFFICE)
        for name in ("roles", "-roles", "ab-roles", "example-service", "arn:aws:lambda:eu-west-2:000000000000:function:a-roles", "example service-roles", "example-roles\n", "a" * 59 + "-roles"):
            self.refused("takes the name of the account service's function for roles", **listed, FACTORY_ROLES=name)

    def test_the_table_is_the_services_own_and_only_its_marks_are_read(self):
        self.assertEqual(roles.table_of("example-service-roles"), "example-service")
        tree = ast.parse((ROOT / "factory" / "roles.py").read_text(encoding="utf-8"))
        self.assertEqual([ast.unparse(one) for one in ast.walk(tree) if isinstance(one, ast.Call) and "self.store" in ast.unparse(one.func)], ["self.store.there(f'roleson/{account}')"])

    def test_nothing_loads_it_but_a_floor_given_the_setting(self):
        done = subprocess.run([sys.executable, "-c", "import sys; from factory import app, on_lambda, shared; print('factory.roles' in sys.modules)"], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "False"), done.stderr)


class TheAccountsNumber(unittest.TestCase):
    def test_it_is_githubs_own_or_none(self):
        for account, number in (({"login": "a", "id": 7}, 7), ({"login": "a"}, None), ({"login": "a", "id": True}, None), ({"login": "a", "id": "7"}, None), ({"login": "a", "id": 0}, None), (None, None)):
            pages = {"installations": [{"id": 1, "account": account}], "repositories": []}
            hub = mock.Mock(spec=["get"], get=lambda path: {"installations": pages["installations"]} if "repositories" not in path else {"repositories": []})
            self.assertEqual(reach.reachable(hub).installations[0].number, number, account)


@unittest.skipUnless(shell.NODE, "no node here")
class ThePage(unittest.TestCase):
    ME = {"login": "someone", "sign_in": True, "signed_in": True}
    REPOS = {"repositories": [], "accounts": ["example"], "kind": "records"}
    SHOW = """const seen = [], line = () => els.panel.children.map(n => n.textContent).slice(1), wait = () => new Promise(r => setTimeout(r, 0));
(async () => { %s console.log(JSON.stringify({seen, controls: els.panel.all().filter(n => ["a", "button", "input", "select"].includes(n.tag)).length, asked})); })();"""

    def test_it_says_the_persons_own_role_and_offers_nothing(self):
        for word, words in (("off", "Roles are not used in this organisation."), ("owner", "You are an owner."), ("manager", "You are a manager."), ("member", "You are a member."),
                            ("none", "You have no role here yet."), ("unknown", "Your role could not be checked just now. Try again shortly."), ("constructor", "Your role could not be checked just now. Try again shortly.")):
            out = shell.run_node("globalThis.api = async p => { asked.push(p); return {role: '%s'}; };" % word + self.SHOW % """goSection("people"); seen.push(line()); await wait(); await wait(); seen.push(line());
              goSection("billing"); goSection("people"); seen.push(line());""", **shell.EVERY, me={**self.ME, "roles": True}, repos=self.REPOS)
            self.assertEqual(out["seen"], [["Checking your role…"], [words], [words]])       # (the last answer is drawn at once)
            self.assertEqual((out["controls"], out["asked"]), (0, ["role?of=example"] * 2))

    def test_with_no_roles_or_for_an_account_not_listed_the_page_is_as_it_was_and_asks_nothing(self):
        for me, repos in ((self.ME, self.REPOS), ({**self.ME, "roles": "yes"}, self.REPOS), ({**self.ME, "roles": True}, {**self.REPOS, "accounts": []})):
            out = shell.run_node(self.SHOW % """goSection("people"); seen.push(els.panel.all().find(n => n.className === "sub").textContent, ...line());""", **shell.EVERY, me=me, repos=repos)
            self.assertEqual((out["seen"], out["asked"]), (["Access is managed on GitHub."], []))

    def test_an_organisations_page_is_in_the_menu_only_when_it_has_something_to_say(self):
        for roles, menu in ((True, ["All projects", "People and roles"]), (False, ["All projects", "Floor"])):
            out = shell.run_node("""showSection("home"); console.log(JSON.stringify(els.sections.all().filter(n => n.tag === "a").map(n => n.textContent).slice(0, 2)));""",
                                 **shell.EVERY, me={**self.ME, "roles": roles}, repos=self.REPOS)
            self.assertEqual(out, menu)


if __name__ == "__main__":
    unittest.main()
