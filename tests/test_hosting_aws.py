"""hosting/aws_floor.py: floors on AWS made and updated the same way every time. AWS itself is made up here."""
import contextlib
import importlib.util
import io
import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("aws_floor", ROOT / "hosting" / "aws_floor.py")
floor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(floor)

ACCOUNT, REGION = "123456789012", "eu-west-2"


class Done:
    def __init__(self, out="", code=0, err=""):
        self.stdout, self.returncode, self.stderr = out if isinstance(out, str) else json.dumps(out), code, err


def service(name, version="0.56.0", status="RUNNING", **env):
    return {"ServiceName": "factory-floor-" + name, "ServiceArn": "arn:svc/" + name, "Status": status, "SourceConfiguration": {
        "AuthenticationConfiguration": {"AccessRoleArn": "arn:pull"}, "AutoDeploymentsEnabled": False, "ImageRepository": {
            "ImageIdentifier": f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/factory-app:{version}", "ImageRepositoryType": "ECR", "ImageConfiguration": {"Port": "8080", "RuntimeEnvironmentVariables": {
                "FACTORY_HOSTED": f"https://{name}.floor.example.com", "FACTORY_SIGN_IN": "Iv23abcdefgh", "GITHUB_REPOSITORY": "example/" + name,
                "FACTORY_KEEP": f"s3://factory-floor-keep-{ACCOUNT}/{name}", "AWS_REGION": REGION, **env}}}}}


class Cloud:
    """As much of AWS as the tool asks of. Remembers every command that changes something."""

    def __init__(self, *services, images=("0.56.0", "0.57.0")):
        self.services, self.images, self.did, self.roles, self.bucket, self.zone, self.domains = {s["ServiceName"]: s for s in services}, set(images), [], {"AppRunnerECRAccessRole"}, False, [], {}
        self.inline, self.rolls_back, self.owner_asked, self.tagged = {}, False, [], False
        self.other_tags, self.holds, self.rules, self.stops_at = [], False, [], None      # of the bucket; and a command at which the run is cut short

    def __call__(self, cmd, capture_output=True, text=True, input=None):
        a = cmd[1:]
        arg = lambda flag: a[a.index(flag) + 1]      # noqa: E731
        what = " ".join(a[:2])
        if what == "configure get":
            return Done("")
        if what == "sts get-caller-identity":
            return Done(ACCOUNT)
        if what == "apprunner list-services":
            return Done({"ServiceSummaryList": [{"ServiceName": n, "ServiceArn": s["ServiceArn"]} for n, s in self.services.items()] + [{"ServiceName": "someone-elses", "ServiceArn": "arn:other"}]})
        if what == "apprunner describe-service":
            found = next(s for s in self.services.values() if s["ServiceArn"] == arg("--service-arn"))
            return Done(found["Status"]) if "--query" in a else Done({"Service": found})
        if what == "ecr describe-images":
            return Done({"imageDetails": [{}]}) if arg("--image-ids").split("=")[1] in self.images else Done(code=254, err="An error occurred (ImageNotFoundException)")
        if what == "s3api head-bucket":
            self.owner_asked.append(arg("--expected-bucket-owner"))
            return Done() if self.bucket else Done(code=254, err="An error occurred (404) when calling the HeadBucket operation: Not Found")
        if what == "s3api get-bucket-tagging":
            tags = [*([{"Key": "project", "Value": "factory"}] if self.tagged else []), *self.other_tags]
            return Done({"TagSet": tags}) if tags else Done(code=254, err="An error occurred (NoSuchTagSet)")
        if what == "s3api list-object-versions":
            self.owner_asked.append(arg("--expected-bucket-owner"))
            return Done({"Versions": [{"Key": "shop/p.json"}]} if self.holds else {"RequestCharged": None})
        if what == "s3api get-bucket-lifecycle-configuration":
            self.owner_asked.append(arg("--expected-bucket-owner"))
            return Done({"Rules": self.rules}) if self.rules else Done(code=254, err="An error occurred (NoSuchLifecycleConfiguration)")
        if what == self.stops_at:
            return Done(code=254, err="An error occurred (ServiceUnavailable)")
        if what == "iam get-role":
            return Done({"Role": {"Arn": "arn:role/" + arg("--role-name")}}) if arg("--role-name") in self.roles else Done(code=254, err="An error occurred (NoSuchEntity)")
        if what == "iam list-role-policies":
            return Done({"PolicyNames": self.inline.get(arg("--role-name"), [])})
        if what == "iam list-attached-role-policies":
            return Done({"AttachedPolicies": []})
        if what == "apprunner list-auto-scaling-configurations":
            return Done({"AutoScalingConfigurationSummaryList": []})
        if what == "apprunner describe-custom-domains":
            arn = arg("--service-arn")
            return Done({"DNSTarget": "abc.awsapprunner.com", "CustomDomains": [{"DomainName": d, "CertificateValidationRecords": [{"Name": "_x." + d + ".", "Type": "CNAME", "Value": "_y.acm-validations.aws."}]}
                                                                                 for d in self.domains.get(arn, [])]})
        if what == "route53 list-resource-record-sets":
            return Done({"ResourceRecordSets": [r for r in self.zone if r["Name"] >= arg("--start-record-name")][:1]})
        self.did.append(a[:-2])                          # without the trailing --output json
        if what == "s3api create-bucket":
            self.bucket = True
        if what == "s3api put-bucket-tagging":
            self.tagged = True
        if what == "s3api put-bucket-lifecycle-configuration":
            self.rules = json.loads(arg("--lifecycle-configuration"))["Rules"]
        if what == "iam create-role":
            self.roles.add(arg("--role-name"))
            return Done({"Role": {"Arn": "arn:role/" + arg("--role-name")}})
        if what == "apprunner create-auto-scaling-configuration":
            return Done({"AutoScalingConfiguration": {"AutoScalingConfigurationArn": "arn:one"}})
        if what == "apprunner create-service":
            name = arg("--service-name")
            self.services[name] = {"ServiceName": name, "ServiceArn": "arn:svc/" + name[len("factory-floor-"):], "Status": "RUNNING", "SourceConfiguration": json.loads(arg("--source-configuration"))}
            return Done({"Service": self.services[name]})
        if what == "apprunner associate-custom-domain":
            self.domains.setdefault(arg("--service-arn"), []).append(arg("--domain-name"))
        if what == "apprunner update-service":
            found = next(s for s in self.services.values() if s["ServiceArn"] == arg("--service-arn"))
            if not self.rolls_back:
                found["SourceConfiguration"] = json.loads(arg("--source-configuration"))
        return Done({})


def run(cloud, *argv):
    said, err = [], io.StringIO()
    with contextlib.redirect_stderr(err):
        code = floor.main(list(argv), floor.Aws(run=cloud, say=said.append, sleep=lambda s: None))
    return code, "\n".join(said) + err.getvalue()


def env_of(cloud, name):
    return cloud.services["factory-floor-" + name]["SourceConfiguration"]["ImageRepository"]["ImageConfiguration"]["RuntimeEnvironmentVariables"]


class Lists(unittest.TestCase):
    def test_only_floors_are_listed_with_what_matters_about_each(self):
        code, said = run(Cloud(service("shop"), service("trial", FACTORY_DECIDE="1")), "list")
        self.assertEqual(code, 0)
        self.assertNotIn("someone-elses", said)
        shop, trial = said.splitlines()
        self.assertIn("looks", shop)
        self.assertIn("https://shop.floor.example.com", shop)
        self.assertIn("decides", trial)


class Updates(unittest.TestCase):
    def setUp(self):
        import os
        os.environ["AWS_REGION"] = REGION

    def test_a_new_version_changes_the_version_and_nothing_else(self):
        cloud = Cloud(service("shop"), service("trial", FACTORY_DECIDE="1"))
        before = {n: dict(env_of(cloud, n)) for n in ("shop", "trial")}
        self.assertEqual(run(cloud, "update", "--all", "--version", "0.57.0")[0], 0)
        for n in ("shop", "trial"):
            source = cloud.services["factory-floor-" + n]["SourceConfiguration"]
            self.assertTrue(source["ImageRepository"]["ImageIdentifier"].endswith(":0.57.0"))
            self.assertEqual(env_of(cloud, n), before[n])                       # deciding, keeping, the address: all as they were
            self.assertEqual((source["AuthenticationConfiguration"], source["ImageRepository"]["ImageConfiguration"]["Port"]), ({"AccessRoleArn": "arn:pull"}, "8080"))
        self.assertEqual([d[1] for d in cloud.did], ["update-service", "update-service"])

    def test_deciding_is_turned_on_and_off_for_named_floors_only(self):
        cloud = Cloud(service("shop"), service("trial", FACTORY_DECIDE="1"))
        self.assertEqual(run(cloud, "update", "shop", "--decide", "on")[0], 0)
        self.assertEqual((env_of(cloud, "shop").get("FACTORY_DECIDE"), env_of(cloud, "trial").get("FACTORY_DECIDE")), ("1", "1"))
        self.assertEqual(run(cloud, "update", "trial", "--decide", "off")[0], 0)
        self.assertNotIn("FACTORY_DECIDE", env_of(cloud, "trial"))
        code, said = run(cloud, "update", "--all", "--decide", "on")
        self.assertEqual(code, 2)
        self.assertIn("never for --all", said)
        self.assertNotIn("FACTORY_DECIDE", env_of(cloud, "trial"))

    def test_nothing_is_touched_when_anything_is_not_as_it_should_be(self):
        for cloud, argv, words in ((Cloud(service("shop")), ("update", "--all", "--version", "0.99.0"), "no image"),
                                   (Cloud(service("shop"), service("trial", status="OPERATION_IN_PROGRESS")), ("update", "--all", "--version", "0.57.0"), "not running"),
                                   (Cloud(service("shop")), ("update", "shop", "nosuch", "--version", "0.57.0"), "No such floor: nosuch"),
                                   (Cloud(service("shop")), ("update", "--version", "0.57.0"), "Which floors"),
                                   (Cloud(service("shop")), ("update", "shop"), "Update what"),
                                   (Cloud(service("shop")), ("update", "shop", "--all", "--version", "0.57.0"), "not both"),
                                   (Cloud(service("shop")), ("update", "shop", "--version", "latest"), "looks like")):
            code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.did), (2, []), argv)
            self.assertIn(words, said)

    def test_a_change_app_runner_undid_is_not_called_done(self):
        cloud = Cloud(service("shop"), service("trial"))
        cloud.rolls_back = True                          # the new version will not start: App Runner puts the old one back
        code, said = run(cloud, "update", "--all", "--version", "0.57.0")
        self.assertEqual(code, 2)
        self.assertIn("did not take", said)
        self.assertNotIn("signed out", said)
        self.assertEqual(len(cloud.did), 1)              # and the next floor was not tried

    def test_a_service_named_like_a_floor_that_is_not_one_is_passed_over(self):
        odd = {"ServiceName": "factory-floor-odd", "ServiceArn": "arn:svc/odd", "Status": "RUNNING", "SourceConfiguration": {"CodeRepository": {}}}
        cloud = Cloud(service("shop"), odd)
        code, said = run(cloud, "list")
        self.assertEqual((code, len(said.splitlines())), (0, 1))

    def test_a_floor_already_so_is_left_alone(self):
        cloud = Cloud(service("shop"))
        code, said = run(cloud, "update", "shop", "--version", "0.56.0")
        self.assertEqual((code, cloud.did), (0, []))
        self.assertIn("already so", said)


class Creates(unittest.TestCase):
    ARGS = ("create", "shop", "--repo", "example/shop", "--address", "https://shop.floor.example.com", "--client-id", "Iv23abcdefgh", "--version", "0.57.0")

    def setUp(self):
        import os
        os.environ["AWS_REGION"] = REGION

    def test_a_floor_is_made_with_a_folder_and_a_role_of_its_own_and_one_copy(self):
        cloud = Cloud()
        code, said = run(cloud, *self.ARGS)
        self.assertEqual(code, 0, said)
        by = {" ".join(d[:2]): d for d in cloud.did}
        policy = json.loads(by["iam put-role-policy"][by["iam put-role-policy"].index("--policy-document") + 1])
        self.assertEqual(policy["Statement"][0]["Resource"], f"arn:aws:s3:::factory-floor-keep-{ACCOUNT}/shop/*")
        self.assertEqual((len(policy["Statement"]), policy["Statement"][0]["Action"], policy["Statement"][0]["Condition"]),
                         (1, ["s3:GetObject", "s3:PutObject"], {"StringEquals": {"s3:ResourceAccount": ACCOUNT}}))
        for d in cloud.did:                              # every word to the bucket says whose it must be
            if d[0] == "s3api" and d[1] != "create-bucket":
                self.assertEqual(d[d.index("--expected-bucket-owner") + 1], ACCOUNT, d[1])
        self.assertIn("BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true", by["s3api put-public-access-block"])
        made = by["apprunner create-service"]
        self.assertEqual(json.loads(made[made.index("--instance-configuration") + 1])["InstanceRoleArn"], "arn:role/factory-floor-shop")
        self.assertEqual(made[made.index("--auto-scaling-configuration-arn") + 1], "arn:one")
        self.assertEqual(env_of(cloud, "shop"), {"FACTORY_HOSTED": "https://shop.floor.example.com", "FACTORY_SIGN_IN": "Iv23abcdefgh", "GITHUB_REPOSITORY": "example/shop",
                                                 "FACTORY_KEEP": f"s3://factory-floor-keep-{ACCOUNT}/shop", "AWS_REGION": REGION})       # it only looks unless asked
        self.assertIn("CNAME  shop.floor.example.com.  ->  abc.awsapprunner.com", said)      # no zone given: the records are printed
        self.assertIn("install the GitHub App on example/shop", said)
        self.assertNotIn("route53 change-resource-record-sets", by)

    def test_run_again_it_carries_on_and_makes_nothing_twice(self):
        cloud = Cloud()
        run(cloud, *self.ARGS)
        first = len(cloud.did)
        code, said = run(cloud, *self.ARGS, "--zone", "Z0123456789ABC")
        self.assertEqual(code, 0, said)
        again = [" ".join(d[:2]) for d in cloud.did[first:]]
        self.assertEqual(again, ["iam put-role-policy", "route53 change-resource-record-sets"])      # the role's leave is said again; nothing is made
        self.assertIn("already there", said)

    def test_a_bucket_already_there_is_left_as_its_owner_has_it_and_must_be_this_accounts(self):
        cloud = Cloud()
        cloud.bucket = cloud.tagged = True
        self.assertEqual(run(cloud, *self.ARGS)[0], 0)
        self.assertEqual([d[1] for d in cloud.did if d[0] == "s3api"], [])
        self.assertEqual(cloud.owner_asked, [ACCOUNT])
        theirs = Cloud()                                 # ours, with tags and rules its owner has added since: still ours, still left alone
        theirs.bucket = theirs.tagged = theirs.holds = True
        theirs.other_tags, theirs.rules = [{"Key": "team", "Value": "platform"}], [{"ID": "their-own"}]
        self.assertEqual(run(theirs, *self.ARGS)[0], 0)
        self.assertEqual([d[1] for d in theirs.did if d[0] == "s3api"], [])

    def test_a_bucket_whose_setting_up_was_cut_short_is_finished(self):
        cloud = Cloud()
        cloud.bucket = True                              # made, but stopped before its settings: it has no tag of ours yet
        self.assertEqual(run(cloud, *self.ARGS)[0], 0)
        self.assertEqual([d[1] for d in cloud.did if d[0] == "s3api"], ["put-public-access-block", "put-bucket-versioning", "put-bucket-lifecycle-configuration", "put-bucket-tagging"])
        self.assertEqual(set(cloud.owner_asked), {ACCOUNT})

    def test_stopped_anywhere_in_the_buckets_setting_up_the_next_run_finishes_it(self):
        settings = ["put-public-access-block", "put-bucket-versioning", "put-bucket-lifecycle-configuration", "put-bucket-tagging"]
        for at in settings:
            cloud = Cloud()
            cloud.stops_at = "s3api " + at
            code, said = run(cloud, *self.ARGS)
            self.assertEqual(code, 2, at)
            self.assertTrue(cloud.bucket and not cloud.tagged, at)           # made, and not marked as finished
            self.assertNotIn("apprunner create-service", [" ".join(d[:2]) for d in cloud.did])
            cloud.stops_at, first = None, len(cloud.did)
            code, said = run(cloud, *self.ARGS)
            self.assertEqual(code, 0, said)
            again = [d[1] for d in cloud.did[first:] if d[0] == "s3api"]
            self.assertEqual(again, settings, at)                            # every setting, and never a second bucket
            self.assertIn("Finished setting up the bucket", said)
            self.assertTrue(cloud.tagged)

    def test_a_bucket_of_the_name_that_this_tool_did_not_make_is_never_taken_over(self):
        def someone_elses(**how):
            cloud = Cloud()
            cloud.bucket = True
            for k, v in how.items():
                setattr(cloud, k, v)
            return cloud
        for how in ({"holds": True},                                                     # something is kept in it
                    {"other_tags": [{"Key": "team", "Value": "platform"}]},              # tagged by somebody, not by this tool
                    {"other_tags": [{"Key": "project", "Value": "something-else"}]},
                    {"rules": [{"ID": "their-own"}]},                                    # a rule this tool does not set
                    {"rules": [{"ID": "old-versions"}, {"ID": "their-own"}]}):
            cloud = someone_elses(**how)
            code, said = run(cloud, *self.ARGS)
            self.assertEqual((code, cloud.did), (2, []), how)                            # nothing written over, and nothing else made either
            self.assertIn("did not make", said)
            self.assertIn("put the tag project=factory back", said)
        ours = someone_elses(rules=[{"ID": "old-versions"}])                             # stopped just before the tag: this tool's own rule and nothing else
        self.assertEqual(run(ours, *self.ARGS)[0], 0)
        self.assertTrue(ours.tagged)

    def test_what_can_be_refused_is_asked_before_anything_is_made(self):
        role = Cloud()
        role.roles.add("factory-floor-shop")
        role.inline["factory-floor-shop"] = ["something-wider"]
        bucket = Cloud()
        bucket.bucket = bucket.holds = True
        zone = Cloud()
        zone.zone = [{"Name": "shop.floor.example.com.", "Type": "CNAME", "ResourceRecords": [{"Value": "old.awsapprunner.com"}]}]
        for cloud, more, words in ((role, (), "allows other things"), (bucket, (), "did not make"), (zone, ("--zone", "Z0123456789ABC"), "saying something else")):
            code, said = run(cloud, *self.ARGS, *more)
            self.assertEqual((code, cloud.did), (2, []), words)              # no bucket, no role, no service
            self.assertIn(words, said)
            self.assertFalse(cloud.bucket and not (cloud is bucket))
        other = Cloud()                                  # a neighbouring name in the zone is not this one
        other.zone = [{"Name": "shop.floor.example.com.zz.", "Type": "A", "ResourceRecords": [{"Value": "192.0.2.1"}]}]
        self.assertEqual(run(other, *self.ARGS, "--zone", "Z0123456789ABC")[0], 0)

    def test_a_role_that_cannot_be_used_stops_it_before_anything_is_made(self):
        cloud = Cloud()
        cloud.roles.add("factory-floor-shop")
        cloud.inline["factory-floor-shop"] = ["something-wider"]
        self.assertEqual(run(cloud, *self.ARGS)[0], 2)
        self.assertEqual(cloud.did, [])

    def test_a_role_of_the_floors_name_that_allows_other_things_is_not_used(self):
        cloud = Cloud()
        cloud.roles.add("factory-floor-shop")
        cloud.inline["factory-floor-shop"] = ["keep-own-folder", "something-wider"]
        code, said = run(cloud, *self.ARGS)
        self.assertEqual(code, 2)
        self.assertIn("allows other things", said)
        self.assertNotIn("apprunner create-service", [" ".join(d[:2]) for d in cloud.did])

    def test_carrying_on_with_a_floor_does_not_claim_to_have_turned_deciding_on(self):
        cloud = Cloud()
        run(cloud, *self.ARGS)
        code, said = run(cloud, *self.ARGS, "--decide")
        self.assertEqual(code, 0)
        self.assertNotIn("Deciding is on", said)
        self.assertNotIn("FACTORY_DECIDE", env_of(cloud, "shop"))

    def test_a_name_in_the_zone_saying_something_else_is_never_overwritten(self):
        cloud = Cloud()
        cloud.zone = [{"Name": "shop.floor.example.com.", "Type": "A", "ResourceRecords": [{"Value": "192.0.2.1"}]}]
        code, said = run(cloud, *self.ARGS, "--zone", "Z0123456789ABC")
        self.assertEqual(code, 2)
        self.assertIn("saying something else", said)
        self.assertEqual(cloud.did, [])                  # asked before anything was made
        late = Cloud()                                   # a name that turns up in the zone after the floor was made is still never written over
        run(late, *self.ARGS)
        late.zone = [{"Name": "_x.shop.floor.example.com.", "Type": "TXT", "ResourceRecords": [{"Value": "\"theirs\""}]}]
        code, said = run(late, *self.ARGS, "--zone", "Z0123456789ABC")
        self.assertEqual(code, 2)
        self.assertIn("saying something else", said)
        self.assertNotIn("route53 change-resource-record-sets", [" ".join(d[:2]) for d in late.did])

    def test_a_name_taken_by_another_project_and_bad_words_are_refused_before_anything_is_made(self):
        taken = Cloud(service("shop"))
        code, said = run(taken, "create", "shop", "--repo", "example/other", "--address", "https://shop.floor.example.com", "--client-id", "Iv23abcdefgh", "--version", "0.57.0")
        self.assertEqual((code, taken.did), (2, []))
        self.assertIn("already a floor called shop", said)
        for swap, words in ((("shop", "Shop!"), "name is"), (("example/shop", "nope"), "OWNER/REPO"), (("https://shop.floor.example.com", "http://shop.example.com"), "https address"),
                            (("Iv23abcdefgh", "ghp_secretlooking"), "client id"), (("0.57.0", "0.99.0"), "no image")):
            cloud = Cloud()
            code, said = run(cloud, *[swap[1] if a == swap[0] else a for a in self.ARGS])
            self.assertEqual((code, cloud.did), (2, []), swap)
            self.assertIn(words, said)


class Images(unittest.TestCase):
    def test_an_image_already_there_is_never_pushed_over(self):
        import os
        os.environ["AWS_REGION"] = REGION
        cloud = Cloud()
        code, said = run(cloud, "image", "0.56.0")
        self.assertEqual((code, cloud.did), (0, []))
        self.assertIn("left alone", said)

    def test_an_image_is_made_only_at_a_clean_checkout_of_the_version_it_is_named_for(self):
        import os
        os.environ["AWS_REGION"] = REGION
        here = os.getcwd()
        os.chdir(ROOT)
        try:
            cloud = Cloud(images=())
            code, said = run(cloud, "image", "9.9.9")        # this checkout is not 9.9.9
            self.assertEqual((code, cloud.did), (2, []))
            self.assertIn("not 9.9.9", said)
        finally:
            os.chdir(here)

    def test_an_image_is_built_from_the_tagged_commit_as_git_has_it(self):
        import os
        os.environ["AWS_REGION"] = REGION

        class Ran:
            def __init__(self, out="", code=0, err=""):
                self.stdout, self.returncode, self.stderr = out, code, err

        where = []

        def build(tags="v1.2.3\n", archive=b"TAR", top="/somewhere/factory\n"):
            cloud, did, said = Cloud(images=()), [], []
            del where[:]

            def local(argv, **kw):
                did.append((argv, kw.get("input")))
                where.append((argv[:2], kw.get("cwd")))
                if argv[:2] == ["git", "show"]:
                    return Ran('__version__ = "1.2.3"\n')
                if argv[:2] == ["git", "rev-parse"]:
                    return Ran(top)
                if argv[:2] == ["git", "tag"]:
                    return Ran(tags)
                if argv[:2] == ["git", "archive"]:
                    return Ran(archive)
                if argv[:2] == ["docker", "push"]:
                    cloud.images.add("1.2.3")
                return Ran(b"" if argv[1] == "buildx" else "")
            try:
                code = floor.image(floor.Aws(run=cloud, say=said.append, sleep=lambda s: None), "1.2.3", run=local)
            except floor.Stop as e:
                code, said = 2, [str(e)]
            return code, " ".join(said), did
        code, said, did = build()
        self.assertEqual(code, 0, said)
        built, = [(argv, given) for argv, given in did if argv[:3] == ["docker", "buildx", "build"]]
        self.assertEqual((built[0][-1], built[1]), ("-", b"TAR"))            # the commit as git packed it, not the files lying here
        self.assertIn(["git", "archive", "--format=tar", "HEAD"], [argv for argv, _ in did])
        # Packed at the top of the checkout, whichever directory it was run from: git packs only the directory it is in.
        self.assertIn((["git", "archive"], "/somewhere/factory"), where)
        code, said, did = build(top="")
        self.assertEqual(code, 2)
        self.assertIn("at the top of a checkout", said)
        self.assertFalse([argv for argv, _ in did if argv[0] == "docker"])
        for tags in ("", "v1.2.30\nv0.1.2.3\n", "1.2.3\n"):                 # a later commit that kept the number is not the tagged one
            code, said, did = build(tags=tags)
            self.assertEqual(code, 2)
            self.assertIn("not the one tagged v1.2.3", said)
            self.assertFalse([argv for argv, _ in did if argv[0] == "docker"])
        code, said, did = build(archive=b"")
        self.assertEqual(code, 2)


    def test_run_from_a_directory_inside_the_checkout_the_whole_commit_is_packed(self):
        import os
        import subprocess
        import tempfile
        os.environ["AWS_REGION"] = REGION
        git = lambda *a, at: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=at, capture_output=True, check=True)      # noqa: E731
        with tempfile.TemporaryDirectory() as made:
            top = pathlib.Path(made).resolve()
            (top / "factory").mkdir()
            (top / "hosting").mkdir()
            (top / "factory" / "__init__.py").write_text('__version__ = "1.2.3"\n')
            (top / "hosting" / "Dockerfile").write_text("FROM scratch\n")
            git("init", "-q", at=top)
            git("add", ".", at=top)
            git("commit", "-q", "-m", "one", at=top)
            git("tag", "v1.2.3", at=top)
            cloud, packed = Cloud(images=()), []

            def local(argv, **kw):
                if argv[0] == "git":
                    return subprocess.run(argv, **kw)      # git itself, in the made-up checkout
                if argv[:3] == ["docker", "buildx", "build"]:
                    import io as _io
                    import tarfile
                    packed.extend(tarfile.open(fileobj=_io.BytesIO(kw["input"])).getnames())
                if argv[:2] == ["docker", "push"]:
                    cloud.images.add("1.2.3")
                return Done("")
            here = os.getcwd()
            os.chdir(top / "hosting")
            try:
                code = floor.image(floor.Aws(run=cloud, say=lambda text: None, sleep=lambda s: None), "1.2.3", run=local)
            finally:
                os.chdir(here)
        self.assertEqual(code, 0)
        self.assertIn("hosting/Dockerfile", packed)                          # not only the directory it was run in
        self.assertIn("factory/__init__.py", packed)


if __name__ == "__main__":
    unittest.main()
