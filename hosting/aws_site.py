#!/usr/bin/env python3
"""The project's two small static sites on AWS (S3 behind CloudFront), and the interest form's backend: set up,
published and taken away the same way every time. See docs/SITES.md.

    python3 hosting/aws_site.py create org --domain openfactoryfloor.org --zone ZONEID [--www] [--plan]
    python3 hosting/aws_site.py publish org --from site/out/org [--bucket B --distribution ID] [--plan]
    python3 hosting/aws_site.py contact com --zone ZONEID [--per-hour 20] [--per-day 100] [--plan]
    python3 hosting/aws_site.py recipient com [--plan]          (reads the address from standard input)
    python3 hosting/aws_site.py publisher org --repo openfactoryfloor/factory [--subject-prefix PREFIX] [--make-provider] [--plan]
    python3 hosting/aws_site.py logs org [--days 90] [--plan]      or      logs org --off [--plan]
    python3 hosting/aws_site.py list
    python3 hosting/aws_site.py delete org [--yes]

It drives the `aws` command you are already signed in with (AWS_PROFILE and AWS_REGION choose the account and the
region the bucket and the form's function live in, and the form sends its email from; the certificate is always in
us-east-1, where CloudFront wants it). It holds no secret of its own; the one it makes (below) it never shows. Everything it makes is named `factory-site-NAME…` and is tagged
project=factory and factory-site=NAME, or, where AWS gives a thing no tags (an origin access control, a CloudFront
function, a response-headers policy), says so in its description. A second run adopts only what is its own, and
puts it back as it makes it; anything of the same name that is not its own stops everything, and nothing is
changed.

`create NAME` makes a PRIVATE bucket (no public access of any kind, encrypted, versioned), a certificate for the
domain (and `www.` with --www) validated by DNS in the given Route 53 zone, and a CloudFront distribution that
alone may read the bucket. It serves HTTPS only (plain http is redirected), TLS 1.2 or later, HTTP/2 and 3,
compressed, with a response-headers policy (HSTS, nosniff, no framing, a referrer policy and a strict
Content-Security-Policy for what the sites load: their own files, and nothing from anywhere else), a CloudFront Function that serves /path/ from /path/index.html and sends www. to the bare name, and its own 404
page. Last, the A and AAAA records for the name (and www.) point at it. Stopped anywhere, it carries on when run
again.

`publish NAME --from DIR` puts the built files in the bucket (only those that changed), each with its content type
and how long it may be cached (fingerprinted files a year, everything else five minutes), removes what is no longer
there, and asks CloudFront to forget what it holds.

`contact NAME --zone ZONEID` makes the form's backend (hosting/contact/handler.py) for a site already made: the SES
identity for the site's domain (Easy DKIM, its three records written to the zone), a small DynamoDB table of
counters that caps what the form sends (20 emails an hour and 100 a day unless --per-hour/--per-day say otherwise),
the function (arm64, 256 MB, 10 seconds, at most 3 at once, which bounds what the function itself can cost), its
role (send email as contact@DOMAIN, count in its own table and write its own log, nothing else), its log (kept 90
days), its function URL, and on the site's
distribution a way to it: `/api/contact`, uncached, with a header carrying a secret only CloudFront and the function
know, so a request that goes round the site is refused. The secret is made here, kept only in the function's
settings and the distribution's, and never printed or written down. `recipient NAME` sets who receives the
messages, reading the address from standard input: never from an argument, and never said back.

`publisher NAME --repo OWNER/REPO` makes the role GitHub Actions takes, by OIDC, to publish the site: only from that
repository's main branch, and only to list, put and delete files in that site's bucket and invalidate that
distribution. Run again, it brings the role's trust up to what was asked, and says so, or changes nothing if it already
matches. If GitHub Actions is refused with "Not authorized to perform sts:AssumeRoleWithWebIdentity", the repository
uses GitHub's subject that carries numeric ids: find it with `gh api repos/OWNER/REPO/actions/oidc/customization/sub`
and pass its `sub_claim_prefix` (such as repo:OWNER@123/REPO@456) as `--subject-prefix`. This tool never asks GitHub.

`logs NAME [--days N]` keeps the site's access logs: a second PRIVATE bucket, `factory-site-NAME-logs-ACCOUNT` (no
public access of any kind, encrypted, ACLs off, nothing over plain http, every log due for removal N days after it
was written, which S3 does by itself, usually within a day or so of that: 90 unless --days says otherwise, at most 400; a later run without --days keeps what was set), and
CloudFront's standard logging (v2) delivering to it through CloudWatch Logs' delivery (a delivery source for the
distribution, a delivery destination for the bucket and a delivery joining them, all in us-east-1, where CloudFront's
are). Each request's time, address asked for and query string, result, size, the visitor's IP address, the page that
linked there and the browser or program's own description of itself are logged; cookies never are. Only whoever holds
the account's own credentials can read them: the bucket's policy lets the log delivery service add files and nobody
read them, and the publishing role is given nothing of it. `logs NAME --off` removes the delivery: no new logs are
kept; those already kept stay until they lapse, or until `delete` removes the bucket.

`delete NAME` says what it would remove and removes nothing; `delete NAME --yes [--zone ZONEID]` removes it all, in a
safe order, and only if every part is this tool's own (with --zone, the A and AAAA records that point at it too),
the logs' delivery, their bucket and every log in it among them. It leaves the form's log group, the DNS record that
proved the certificate and GitHub's OIDC provider, and says so.

`--plan` (create, publish, contact, recipient, publisher, logs) asks AWS nothing at all and changes nothing: it prints every `aws`
command a first run would send, in order, as an account in which nothing of the site is there yet would answer.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import secrets
import shlex
import sys
import tempfile
import urllib.parse
import zipfile

_spec = importlib.util.spec_from_file_location("aws_serverless", pathlib.Path(__file__).with_name("aws_serverless.py"))
serverless = importlib.util.module_from_spec(_spec)      # the floors' tools, beside this one: their `aws` command, its rules and its words are used, not copied
_spec.loader.exec_module(serverless)
floor = serverless.floor

Stop = floor.Stop
ROOT = pathlib.Path(__file__).resolve().parent.parent
PREFIX = "factory-site-"
NAME = re.compile(r"[a-z][a-z0-9-]{0,19}")
DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]")
REPO = floor.REPO
ZONE = floor.ZONE
# What GitHub calls a sub_claim_prefix for a repository: repo:OWNER/REPO, or, for newer repositories, the same with
# each name's numeric id (repo:OWNER@123/REPO@456). Nothing else: no wildcard, no space, no further colon.
SUBJECT_PREFIX = re.compile(r"repo:([A-Za-z0-9][A-Za-z0-9-]{0,38})(?:@([0-9]{1,20}))?/([A-Za-z0-9._-]{1,100})(?:@([0-9]{1,20}))?")
CERT_REGION = "us-east-1"                                # CloudFront takes certificates from here only
CLOUDFRONT_ZONE = "Z2FDTNDATAQYW2"                       # the hosted zone every CloudFront address is in, for an alias record (the same in every account)
CACHING_OPTIMIZED = "658327ea-f89d-4fab-a63d-7e88639e58f6"      # AWS's own cache policy that keeps what the bucket says (Cache-Control), and compresses
GITHUB_OIDC = "token.actions.githubusercontent.com"
CONTACT_MEMORY, CONTACT_TIMEOUT, CONTACT_COPIES, CONTACT_LOG_DAYS = 256, 10, 3, 90
CACHING_DISABLED = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"       # AWS's own cache policy that caches nothing
ALL_BUT_HOST = "b689b0a8-53d0-40ab-baf2-68738e2966ac"           # AWS's own origin request policy: every viewer header but Host (a function URL refuses a Host not its own)
API_PATH, CONTACT_ORIGIN, SECRET_HEADER = "/api/contact", "contact", "x-origin-secret"
RUNTIME = "python3.13"
PUBLIC = serverless.PUBLIC                               # the two leaves that make a function URL public, first the one that opens nothing by itself
SES_LEAVE, LOG_LEAVE, SITE_LEAVE, COUNT_LEAVE = "send-as-contact", "write-own-log", "publish-own-site", "count-own-messages"
PER_HOUR, PER_DAY = 20, 100                              # what the form may send, at most, unless `contact` is told otherwise
# The access logs (`logs`). How long they are kept unless told otherwise: the .com's privacy page says this number,
# and a test holds the two together.
LOG_DAYS, LOG_DAYS_MOST = 90, 400
LOG_REGION = "us-east-1"                                 # CloudFront's log delivery is set up here, wherever the bucket is
# What is logged of each request: CloudFront's standard fields, in its own order, all but cs(Cookie). The sites set
# no cookies, and none is ever logged. (The query string, cs-uri-query, is a standard field: the sites take nothing
# personal in one.)
LOG_FIELDS = ("date", "time", "x-edge-location", "sc-bytes", "c-ip", "cs-method", "cs(Host)", "cs-uri-stem", "sc-status", "cs(Referer)", "cs(User-Agent)",
              "cs-uri-query", "x-edge-result-type", "x-edge-request-id", "x-host-header", "cs-protocol", "cs-bytes", "time-taken", "x-forwarded-for",
              "ssl-protocol", "ssl-cipher", "x-edge-response-result-type", "cs-protocol-version", "fle-status", "fle-encrypted-fields", "c-port",
              "time-to-first-byte", "x-edge-detailed-result-type", "sc-content-type", "sc-content-len", "sc-range-start", "sc-range-end")
LOG_FORMAT = "json"                                      # one JSON object a line: no field can run into the next (AWS cannot change it once made)
LOG_SUFFIX = "{DistributionId}/{yyyy}/{MM}/{dd}/{HH}"    # under AWSLogs/ACCOUNT/CloudFront/, which CloudFront puts first by itself
LOG_PART = {"Key": "factory-site-part", "Value": "logs"}       # what tells the logs' bucket from a site's own
# EVERYTHING this tool ever asks of AWS, service by service. A command that is not here is refused by the tool's
# own hand before it is run, whatever is written further down. It cannot read an object, run a function, send an
# email, or ask anything of a service that is not named. (Beside these it asks
# the `aws` command which version it is, once, as `contact` begins, and of nobody but the command itself.)
ASKS = {
    "sts": ("get-caller-identity",),
    "s3api": ("head-bucket", "get-bucket-tagging", "create-bucket", "put-public-access-block", "put-bucket-encryption", "put-bucket-versioning",
              "put-bucket-lifecycle-configuration", "put-bucket-tagging", "put-bucket-policy", "list-objects-v2", "put-object", "delete-objects",
              "list-object-versions", "delete-bucket", "get-bucket-lifecycle-configuration"),
    "cloudfront": ("list-distributions", "get-distribution", "get-distribution-config", "list-tags-for-resource", "create-distribution-with-tags",
                   "update-distribution", "delete-distribution", "create-invalidation",
                   "list-origin-access-controls", "get-origin-access-control", "create-origin-access-control", "delete-origin-access-control",
                   "list-functions", "describe-function", "create-function", "update-function", "publish-function", "delete-function",
                   "list-response-headers-policies", "get-response-headers-policy", "create-response-headers-policy", "update-response-headers-policy",
                   "delete-response-headers-policy"),
    "acm": ("list-certificates", "describe-certificate", "list-tags-for-certificate", "request-certificate", "delete-certificate"),
    "route53": ("get-hosted-zone", "list-resource-record-sets", "change-resource-record-sets"),
    "sesv2": ("get-account", "get-email-identity", "create-email-identity"),
    "dynamodb": ("describe-table", "list-tags-of-resource", "describe-time-to-live", "create-table", "update-time-to-live", "delete-table"),
    "lambda": ("get-function", "get-function-configuration", "create-function", "update-function-code", "update-function-configuration",
               "put-function-concurrency", "get-function-url-config", "create-function-url-config", "get-policy", "add-permission",
               "delete-function-url-config", "delete-function"),
    "iam": ("get-role", "list-role-policies", "list-attached-role-policies", "create-role", "put-role-policy", "update-assume-role-policy",
            "delete-role-policy", "delete-role", "list-open-id-connect-providers", "create-open-id-connect-provider"),
    "logs": ("describe-log-groups", "list-tags-for-resource", "create-log-group", "put-retention-policy",
             "get-delivery-source", "get-delivery-destination", "describe-deliveries", "put-delivery-source", "put-delivery-destination", "create-delivery",
             "update-delivery-configuration", "delete-delivery", "delete-delivery-source", "delete-delivery-destination"),
}
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml",
         ".xml": "application/xml", ".txt": "text/plain; charset=utf-8", ".md": "text/markdown; charset=utf-8", ".json": "application/json", ".png": "image/png", ".ico": "image/x-icon",
         ".woff2": "font/woff2", ".webmanifest": "application/manifest+json", ".mp4": "video/mp4", ".webm": "video/webm"}
FINGERPRINTED = re.compile(r"\.[0-9a-f]{10}\.[a-z0-9]+$")
LONG, SHORT = "public, max-age=31536000, immutable", "public, max-age=300"
BUCKET_RULE = {"ID": "old-copies", "Status": "Enabled", "Filter": {}, "NoncurrentVersionExpiration": {"NoncurrentDays": 30},
               "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1}}


class NotOurs(Stop):
    """Something of the site's name is there, and this tool did not make it."""


class Aws(serverless.Aws):
    """The `aws` command, held to this tool's own list (ASKS) and to nothing else.

    It also keeps the values that must never be shown (the origin secret, the form's recipient): those this tool
    makes or is given (`hide`), and those it reads back from AWS, found in every answer as it arrives. A command
    that fails is reported without any of them, whatever AWS or the `aws` command said: the one place where every
    command is run is the one place they are taken out."""
    asks = ASKS

    def hide(self, *values) -> None:
        held = self.__dict__.setdefault("hidden", set())
        held.update(v for v in values if isinstance(v, str) and len(v) >= 6)

    def __call__(self, *args, **kw):
        try:
            answer = super().__call__(*args, **kw)
        except Stop as e:
            words = str(e)
            for value in sorted(self.__dict__.get("hidden", ()), key=len, reverse=True):
                words = words.replace(value, "(not shown)")
            raise Stop(words) from None
        self.hide(*found_secrets(answer))
        return answer


def found_secrets(answer) -> list:
    """The origin secret and the recipient wherever an answer holds them: a function's settings, a distribution's
    origin headers."""
    out, todo = [], [answer]
    while todo:
        one = todo.pop()
        if isinstance(one, dict):
            if one.get("HeaderName") == SECRET_HEADER:
                out.append(one.get("HeaderValue"))
            for key in ("ORIGIN_SECRET", "RECIPIENT"):
                if isinstance(one.get(key), str):
                    out.append(one[key])
            todo.extend(one.values())
        elif isinstance(one, list):
            todo.extend(one)
    return out


def tags(name: str) -> list[dict]:
    return [*floor.TAGS, {"Key": "factory-site", "Value": name}]


def ours(found, name: str) -> bool:
    """Whether a thing's tags say it is this tool's, for this site. Tags as a list of Key/Value or as a mapping."""
    if isinstance(found, dict):
        found = [{"Key": k, "Value": v} for k, v in found.items()]
    held = {t.get("Key"): t.get("Value") for t in found or [] if isinstance(t, dict)}
    return held.get("project") == "factory" and held.get("factory-site") == name


def marker(name: str) -> str:
    """What this tool writes as the description of a thing AWS gives no tags."""
    return f"Made by hosting/aws_site.py for the site {name}"


def bucket_name(name: str, account: str) -> str:
    return f"{PREFIX}{name}-{account}"


def thing_name(name: str) -> str:
    return PREFIX + name


def contact_name(name: str) -> str:
    return f"{PREFIX}{name}-contact"


def publisher_name(name: str) -> str:
    return f"{PREFIX}{name}-publisher"


def log_name(name: str) -> str:
    return "/aws/lambda/" + contact_name(name)


def logs_bucket_name(name: str, account: str) -> str:
    """The bucket the site's access logs are kept in."""
    return f"{PREFIX}{name}-logs-{account}"


def delivery_source_name(name: str) -> str:
    return thing_name(name)


def delivery_destination_name(name: str) -> str:
    return f"{PREFIX}{name}-logs"


def logs_tags(name: str) -> list[dict]:
    return [*tags(name), LOG_PART]


def logs_ours(found, name: str) -> bool:
    """Tagged as this site's logs' bucket: the site's tags and the part's."""
    if isinstance(found, dict):
        found = [{"Key": k, "Value": v} for k, v in found.items()]
    return ours(found, name) and any(isinstance(t, dict) and t.get("Key") == LOG_PART["Key"] and t.get("Value") == LOG_PART["Value"] for t in found or [])


def names(domain: str, www: bool) -> list[str]:
    return [domain, "www." + domain] if www else [domain]


# The rules the sites are served with.

# The sites whose pages play a clip of their own (site/build.py's {{clip:…}}: the .org home's recording of the floor).
# Only they may load media, and only their own.
PLAYS_CLIPS = {"org"}


def csp(name: str) -> str:
    """The Content-Security-Policy: what the built sites really load (site/build.py), and nothing else. Their own
    stylesheet, script, pictures and fonts, and, on a site that plays a clip, their own clips; no inline script or
    style; nothing framed, nothing framing them; no form posted anywhere (the form sends by script, to its own site's
    /api/contact)."""
    media = "media-src 'self'; " if name in PLAYS_CLIPS else ""
    return ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; " + media + "font-src 'self'; manifest-src 'self'; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; upgrade-insecure-requests")


def headers_policy(name: str) -> dict:
    return {"Name": thing_name(name), "Comment": marker(name),
            "SecurityHeadersConfig": {
                "StrictTransportSecurity": {"Override": True, "AccessControlMaxAgeSec": 63072000, "IncludeSubdomains": False, "Preload": False},
                "ContentTypeOptions": {"Override": True},
                "FrameOptions": {"Override": True, "FrameOption": "DENY"},
                "ReferrerPolicy": {"Override": True, "ReferrerPolicy": "strict-origin-when-cross-origin"},
                "ContentSecurityPolicy": {"Override": True, "ContentSecurityPolicy": csp(name)}},
            "CustomHeadersConfig": {"Quantity": 2, "Items": [
                {"Header": "Permissions-Policy", "Value": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()", "Override": True},
                {"Header": "Cross-Origin-Opener-Policy", "Value": "same-origin", "Override": True}]}}


def function_code(domain: str) -> str:
    """The CloudFront Function, run on every request before the cache: www. goes to the bare name; /path/ is
    served from /path/index.html; /path with no dot in its last part goes to /path/; a redirect keeps the query
    string; /api/… is never touched (it has a behaviour of its own, which this function does not run on, but it is
    left alone here too). `domain` is written in, so no Host header can choose where anybody is sent."""
    return ("function query(q) {\n"
            "  var parts = [];\n"
            "  for (var k in q) {\n"
            "    var all = q[k].multiValue ? q[k].multiValue : [q[k]];\n"
            "    for (var i = 0; i < all.length; i++) parts.push(all[i].value === '' ? k : k + '=' + all[i].value);\n"
            "  }\n"
            "  return parts.length ? '?' + parts.join('&') : '';\n"
            "}\n"
            "function handler(event) {\n"
            "  var request = event.request;\n"
            "  var host = request.headers.host ? request.headers.host.value.toLowerCase() : '';\n"
            "  var uri = request.uri;\n"
            "  if (uri.indexOf('/api/') === 0) {\n"
            "    return request;\n"
            "  }\n"
            f"  if (host.indexOf('www.') === 0) {{\n"
            f"    return {{statusCode: 301, statusDescription: 'Moved Permanently', headers: {{location: {{value: 'https://{domain}' + uri + query(request.querystring)}}}}}};\n"
            "  }\n"
            "  if (uri.endsWith('/')) {\n"
            "    request.uri = uri + 'index.html';\n"
            "  } else if (uri.lastIndexOf('.') < uri.lastIndexOf('/')) {\n"
            f"    return {{statusCode: 301, statusDescription: 'Moved Permanently', headers: {{location: {{value: 'https://{domain}' + uri + '/' + query(request.querystring)}}}}}};\n"
            "  }\n"
            "  return request;\n"
            "}\n")


def code_mark(name: str, code: str) -> str:
    return f"{marker(name)}, code {hashlib.sha256(code.encode()).hexdigest()[:12]}"


def bucket_policy(bucket: str, distribution_arn: str) -> dict:
    """The bucket's one reader: this distribution, through its origin access control. And nothing over plain http."""
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "OnlyThisDistributionReads", "Effect": "Allow", "Principal": {"Service": "cloudfront.amazonaws.com"}, "Action": "s3:GetObject",
         "Resource": f"arn:aws:s3:::{bucket}/*", "Condition": {"StringEquals": {"AWS:SourceArn": distribution_arn}}},
        {"Sid": "OnlyOverTLS", "Effect": "Deny", "Principal": "*", "Action": "s3:*", "Resource": [f"arn:aws:s3:::{bucket}", f"arn:aws:s3:::{bucket}/*"],
         "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}


def distribution_config(name: str, domain: str, www: bool, bucket: str, region: str, oac: str, cert: str, function_arn: str, policy: str, caller: str | None = None) -> dict:
    origin = f"{bucket}.s3.{region}.amazonaws.com"
    aliases = names(domain, www)
    errors = [{"ErrorCode": code, "ResponsePagePath": "/404.html", "ResponseCode": "404", "ErrorCachingMinTTL": 60} for code in (403, 404)]
    return {"CallerReference": caller or f"{PREFIX}{name}", "Comment": f"factory-site {name}", "Enabled": True,
            "Aliases": {"Quantity": len(aliases), "Items": aliases}, "DefaultRootObject": "index.html",
            "Origins": {"Quantity": 1, "Items": [{"Id": "site", "DomainName": origin, "OriginPath": "", "S3OriginConfig": {"OriginAccessIdentity": ""},
                                                  "OriginAccessControlId": oac, "CustomHeaders": {"Quantity": 0}}]},
            "DefaultCacheBehavior": {"TargetOriginId": "site", "ViewerProtocolPolicy": "redirect-to-https", "Compress": True, "CachePolicyId": CACHING_OPTIMIZED,
                                     "ResponseHeadersPolicyId": policy,
                                     "AllowedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"], "CachedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]}},
                                     "FunctionAssociations": {"Quantity": 1, "Items": [{"EventType": "viewer-request", "FunctionARN": function_arn}]},
                                     "LambdaFunctionAssociations": {"Quantity": 0}, "FieldLevelEncryptionId": "", "SmoothStreaming": False},
            "CustomErrorResponses": {"Quantity": len(errors), "Items": errors},
            "ViewerCertificate": {"ACMCertificateArn": cert, "SSLSupportMethod": "sni-only", "MinimumProtocolVersion": "TLSv1.2_2021", "CloudFrontDefaultCertificate": False},
            "HttpVersion": "http2and3", "IsIPV6Enabled": True, "PriceClass": "PriceClass_100",
            "Logging": {"Enabled": False, "IncludeCookies": False, "Bucket": "", "Prefix": ""},
            "Restrictions": {"GeoRestriction": {"RestrictionType": "none", "Quantity": 0}}, "WebACLId": ""}


def shape(config: dict) -> dict:
    """What of a distribution's settings this tool sets and compares: AWS adds many of its own to what it answers."""
    def items(v):
        return sorted(json.dumps(i, sort_keys=True) for i in ((v or {}).get("Items") or []))
    behaviour = config.get("DefaultCacheBehavior") or {}
    origins = sorted((o.get("Id"), o.get("DomainName"), o.get("OriginAccessControlId") or "", o.get("OriginPath") or "",
                      tuple(sorted(h.get("HeaderName", "") for h in (o.get("CustomHeaders") or {}).get("Items") or [])),
                      ((o.get("CustomOriginConfig") or {}).get("OriginProtocolPolicy") or "")) for o in (config.get("Origins") or {}).get("Items") or [])
    others = sorted((b.get("PathPattern"), b.get("TargetOriginId"), b.get("ViewerProtocolPolicy"), b.get("CachePolicyId"), b.get("OriginRequestPolicyId"),
                     tuple(sorted((b.get("AllowedMethods") or {}).get("Items") or [])), len((b.get("FunctionAssociations") or {}).get("Items") or []))
                    for b in (config.get("CacheBehaviors") or {}).get("Items") or [])
    cert = config.get("ViewerCertificate") or {}
    return {"aliases": sorted((config.get("Aliases") or {}).get("Items") or []), "root": config.get("DefaultRootObject"), "origins": origins,
            "viewer": behaviour.get("ViewerProtocolPolicy"), "compress": behaviour.get("Compress"), "cache": behaviour.get("CachePolicyId"),
            "headers": behaviour.get("ResponseHeadersPolicyId"), "methods": sorted((behaviour.get("AllowedMethods") or {}).get("Items") or []),
            "functions": items(behaviour.get("FunctionAssociations")), "lambdas": items(behaviour.get("LambdaFunctionAssociations")),
            "errors": sorted((e.get("ErrorCode"), e.get("ResponsePagePath"), str(e.get("ResponseCode"))) for e in (config.get("CustomErrorResponses") or {}).get("Items") or []),
            "cert": (cert.get("ACMCertificateArn"), cert.get("SSLSupportMethod"), cert.get("MinimumProtocolVersion")), "http": config.get("HttpVersion"),
            "ipv6": config.get("IsIPV6Enabled"), "enabled": config.get("Enabled"), "comment": config.get("Comment"), "waf": config.get("WebACLId") or "",
            "behaviours": others,
            # The distribution's own (legacy) logging stays off, and cookies are never logged: `logs` delivers through CloudWatch Logs instead.
            "logging": (bool((config.get("Logging") or {}).get("Enabled")), bool((config.get("Logging") or {}).get("IncludeCookies")))}


# Finding what is there. Each answers what it found, or None, and stops everything at a thing of the site's name
# that is not this tool's.

def account_and_region(aws: Aws) -> tuple[str, str]:
    return aws.account(), aws.region()


def bucket_state(aws: Aws, name: str, account: str) -> str:
    """"absent", "ours", or "unfinished" (made by this tool, and stopped before its tags went on: empty, untagged)."""
    bucket, owner = bucket_name(name, account), ("--expected-bucket-owner", account)
    if aws("s3api", "head-bucket", "--bucket", bucket, *owner, missing=("404", "Not Found", "NoSuchBucket")) is None:
        return "absent"
    held = (aws("s3api", "get-bucket-tagging", "--bucket", bucket, *owner, missing=("NoSuchTagSet",)) or {}).get("TagSet") or []
    if ours(held, name):
        return "ours"
    inside = aws("s3api", "list-object-versions", "--bucket", bucket, *owner, "--max-items", "1")
    if held or inside.get("Versions") or inside.get("DeleteMarkers"):
        raise NotOurs(f"There is already a bucket called {bucket} that this tool did not make (it is not tagged project=factory, factory-site={name}). Nothing was changed.")
    return "unfinished"


def find_oac(aws: Aws, name: str) -> dict | None:
    for one in (aws("cloudfront", "list-origin-access-controls").get("OriginAccessControlList") or {}).get("Items") or []:
        if one.get("Name") == thing_name(name):
            if one.get("Description") != marker(name) or one.get("OriginAccessControlOriginType") != "s3" or one.get("SigningBehavior") != "always":
                raise NotOurs(f"There is already an origin access control called {thing_name(name)} that this tool did not make. Nothing was changed.")
            return one
    return None


def find_function(aws: Aws, name: str) -> dict | None:
    """The site's CloudFront function: as it is being written (DEVELOPMENT), and the description of what runs (LIVE)."""
    found = aws("cloudfront", "describe-function", "--name", thing_name(name), missing=("NoSuchFunctionExists",))
    if found is None:
        return None
    summary = found.get("FunctionSummary") or {}
    comment = (summary.get("FunctionConfig") or {}).get("Comment") or ""
    if not comment.startswith(marker(name) + ", code "):
        raise NotOurs(f"There is already a CloudFront function called {thing_name(name)} that this tool did not make. Nothing was changed.")
    live = aws("cloudfront", "describe-function", "--name", thing_name(name), "--stage", "LIVE", missing=("NoSuchFunctionExists",))
    return {"etag": found.get("ETag"), "comment": comment, "arn": (summary.get("FunctionMetadata") or {}).get("FunctionARN"),
            "live": (((live or {}).get("FunctionSummary") or {}).get("FunctionConfig") or {}).get("Comment")}


def find_policy(aws: Aws, name: str) -> dict | None:
    for one in (aws("cloudfront", "list-response-headers-policies", "--type", "custom").get("ResponseHeadersPolicyList") or {}).get("Items") or []:
        policy = one.get("ResponseHeadersPolicy") or {}
        config = policy.get("ResponseHeadersPolicyConfig") or {}
        if config.get("Name") == thing_name(name):
            if config.get("Comment") != marker(name):
                raise NotOurs(f"There is already a response-headers policy called {thing_name(name)} that this tool did not make. Nothing was changed.")
            return {"id": policy.get("Id"), "config": config}
    return None


def find_cert(aws: Aws, name: str, domain: str | None) -> str | None:
    """This site's certificate in us-east-1: the one tagged as this site's. One for the domain that is not this
    tool's is left alone, and does not stop anything."""
    for one in aws("acm", "list-certificates", "--region", CERT_REGION).get("CertificateSummaryList") or []:
        if domain and one.get("DomainName") != domain:
            continue
        arn = one.get("CertificateArn")
        if ours(aws("acm", "list-tags-for-certificate", "--certificate-arn", arn, "--region", CERT_REGION).get("Tags"), name):
            return arn
    return None


def find_distribution(aws: Aws, name: str) -> dict | None:
    """This site's distribution, found by its comment, and only if its tags say it is this tool's."""
    for one in (aws("cloudfront", "list-distributions").get("DistributionList") or {}).get("Items") or []:
        if one.get("Comment") != f"factory-site {name}":
            continue
        held = (aws("cloudfront", "list-tags-for-resource", "--resource", one["ARN"]).get("Tags") or {}).get("Items") or []
        if not ours(held, name):
            raise NotOurs(f"There is already a CloudFront distribution ({one.get('Id')}) that says it is the site {name}, and is not tagged as this tool's. Nothing was changed.")
        return {"id": one["Id"], "arn": one["ARN"], "domain": one.get("DomainName"), "status": one.get("Status"), "enabled": one.get("Enabled"),
                "aliases": (one.get("Aliases") or {}).get("Items") or []}
    return None


def records(aws: Aws, zone: str, name: str) -> list[dict]:
    """The zone's records of exactly this name, of every type."""
    there = aws("route53", "list-resource-record-sets", "--hosted-zone-id", zone, "--start-record-name", name, "--max-items", "10").get("ResourceRecordSets") or []
    return [r for r in there if r.get("Name", "").rstrip(".").lower() == name.rstrip(".").lower()]


def alias_points(record: dict) -> str:
    return ((record.get("AliasTarget") or {}).get("DNSName") or "").rstrip(".").lower()


def zone_covers(aws: Aws, zone: str, domain: str) -> None:
    held = ((aws("route53", "get-hosted-zone", "--id", zone).get("HostedZone") or {}).get("Name") or "").rstrip(".").lower()
    if not held or not (domain == held or domain.endswith("." + held)):
        raise Stop(f"The zone {zone} is for {held or 'no name'}, not {domain}. Nothing was changed: give the zone that holds {domain}.")


def dns_free(aws: Aws, zone: str, domain: str, www: bool, target: str | None) -> None:
    """Before anything is made: the names the site will answer at either have no A or AAAA record, or one that
    already points at this site's distribution. Anything else is somebody's, and is never written over."""
    for host in names(domain, www):
        for record in records(aws, zone, host):
            if record.get("Type") in ("A", "AAAA", "CNAME") and not (record.get("Type") != "CNAME" and target and alias_points(record) == target.rstrip(".").lower()):
                raise Stop(f"The zone already has a {record.get('Type')} record for {host} that does not point at this site. Nothing was changed: remove it, or choose another name.")


# Making each part.

def ensure_bucket(aws: Aws, name: str, account: str, region: str, state: str) -> str:
    bucket, owner = bucket_name(name, account), ("--expected-bucket-owner", account)
    if state == "absent":
        aws("s3api", "create-bucket", "--bucket", bucket, "--object-ownership", "BucketOwnerEnforced",
            *(["--create-bucket-configuration", f"LocationConstraint={region}"] if region != "us-east-1" else []))
    # Private, encrypted, versioned, old copies kept a month: written whole every run, as this tool makes them.
    # The tags go on last: a run stopped before them is finished by the next.
    aws("s3api", "put-public-access-block", "--bucket", bucket, *owner, "--public-access-block-configuration",
        "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true")
    aws("s3api", "put-bucket-encryption", "--bucket", bucket, *owner, "--server-side-encryption-configuration",
        json.dumps({"Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}, "BucketKeyEnabled": True}]}))
    aws("s3api", "put-bucket-versioning", "--bucket", bucket, *owner, "--versioning-configuration", "Status=Enabled")
    aws("s3api", "put-bucket-lifecycle-configuration", "--bucket", bucket, *owner, "--lifecycle-configuration", json.dumps({"Rules": [BUCKET_RULE]}))
    if state != "ours":
        aws("s3api", "put-bucket-tagging", "--bucket", bucket, *owner, "--tagging", json.dumps({"TagSet": tags(name)}))
        aws.say(f"Made the bucket {bucket}: private, encrypted, versioned." if state == "absent" else f"Finished the bucket {bucket}, which an earlier run made.")
    return bucket


def ensure_cert(aws: Aws, name: str, domain: str, www: bool, zone: str, cert: str | None, tries: int = 60) -> str:
    """The certificate, requested if there is none, proved by DNS records written to the zone, and waited for."""
    if cert is None:
        token = hashlib.sha256(f"{name} {domain} {www}".encode()).hexdigest()[:32]
        cert = aws("acm", "request-certificate", "--domain-name", domain, *(["--subject-alternative-names", "www." + domain] if www else []), "--validation-method", "DNS",
                   "--idempotency-token", token, "--tags", *(f"Key={t['Key']},Value={t['Value']}" for t in tags(name)), "--region", CERT_REGION)["CertificateArn"]
        aws.say(f"Asked for a certificate for {' and '.join(names(domain, www))}.")
    written = False
    for _ in range(tries):
        said = aws("acm", "describe-certificate", "--certificate-arn", cert, "--region", CERT_REGION).get("Certificate") or {}
        if said.get("Status") == "ISSUED":
            return cert
        if said.get("Status") not in ("PENDING_VALIDATION", None):
            raise Stop(f"The certificate {cert} is {said.get('Status')}, and cannot be used. Look at it in the ACM console (us-east-1); `delete {name} --yes` removes it with the rest.")
        proofs = [o.get("ResourceRecord") for o in said.get("DomainValidationOptions") or []]
        if not written and proofs and all(proofs):
            wanted = {(p["Name"], p["Type"], p["Value"]) for p in proofs}
            for record_name, kind, value in sorted(wanted):
                for there in records(aws, zone, record_name):
                    held = [v.get("Value", "").rstrip(".") for v in there.get("ResourceRecords") or []]
                    if there.get("Type") == kind and held != [value.rstrip(".")]:
                        raise Stop(f"The zone already has {record_name} saying something else. Nothing was written: remove it, and run this again.")
            aws("route53", "change-resource-record-sets", "--hosted-zone-id", zone, "--change-batch", json.dumps({"Comment": marker(name), "Changes": [
                {"Action": "UPSERT", "ResourceRecordSet": {"Name": n, "Type": k, "TTL": 300, "ResourceRecords": [{"Value": v}]}} for n, k, v in sorted(wanted)]}))
            aws.say("Wrote the DNS record that proves the domain is yours. Waiting for the certificate (usually a few minutes)…")
            written = True
        aws.sleep(10)
    raise Stop(f"The certificate is not issued yet. Run `create` again with the same words in a few minutes: it carries on from here.")


def ensure_oac(aws: Aws, name: str, found: dict | None) -> str:
    if found:
        return found["Id"]
    made = aws("cloudfront", "create-origin-access-control", "--origin-access-control-config", json.dumps({
        "Name": thing_name(name), "Description": marker(name), "SigningProtocol": "sigv4", "SigningBehavior": "always", "OriginAccessControlOriginType": "s3"}))
    return made["OriginAccessControl"]["Id"]


def code_file(code: str) -> str:
    """The function's code, in a file of its own for the `aws` command to read (fileb://)."""
    handle, path = tempfile.mkstemp(prefix="factory-site-", suffix=".js")
    with os.fdopen(handle, "w", encoding="utf-8") as f:
        f.write(code)
    return path


def ensure_function(aws: Aws, name: str, domain: str, found: dict | None) -> str:
    code = function_code(domain)
    config = json.dumps({"Comment": code_mark(name, code), "Runtime": "cloudfront-js-2.0"})
    if found and found["live"] == code_mark(name, code):
        return found["arn"]                              # what runs is this code already
    path = code_file(code)
    try:
        if found is None:
            made = aws("cloudfront", "create-function", "--name", thing_name(name), "--function-config", config, "--function-code", f"fileb://{path}")
            etag = made.get("ETag")
        elif found["comment"] != code_mark(name, code):
            etag = aws("cloudfront", "update-function", "--name", thing_name(name), "--if-match", found["etag"], "--function-config", config, "--function-code", f"fileb://{path}").get("ETag")
        else:
            etag = found["etag"]
    finally:
        os.unlink(path)
    published = aws("cloudfront", "publish-function", "--name", thing_name(name), "--if-match", etag)
    return ((published.get("FunctionSummary") or {}).get("FunctionMetadata") or {}).get("FunctionARN") or (found or {}).get("arn")


def ensure_policy(aws: Aws, name: str, found: dict | None) -> str:
    wanted = headers_policy(name)
    if found is None:
        return aws("cloudfront", "create-response-headers-policy", "--response-headers-policy-config", json.dumps(wanted))["ResponseHeadersPolicy"]["Id"]
    held = found["config"]
    if (held.get("SecurityHeadersConfig"), held.get("CustomHeadersConfig")) != (wanted["SecurityHeadersConfig"], wanted["CustomHeadersConfig"]):
        etag = aws("cloudfront", "get-response-headers-policy", "--id", found["id"]).get("ETag")
        aws("cloudfront", "update-response-headers-policy", "--id", found["id"], "--if-match", etag, "--response-headers-policy-config", json.dumps(wanted))
        aws.say("Rewrote the site's response headers as this tool makes them.")
    return found["id"]


def distribution_reads_ours(aws: Aws, found: dict, origin: str) -> dict:
    """A distribution of this site's that is there: asked before anything is made, it must read from this site's
    bucket (and the form's function) only. -> its settings, with its ETag."""
    held = aws("cloudfront", "get-distribution-config", "--id", found["id"])
    for one in ((held.get("DistributionConfig") or {}).get("Origins") or {}).get("Items") or []:
        if one.get("Id") not in ("site", CONTACT_ORIGIN) or (one.get("Id") == "site" and one.get("DomainName") != origin):
            raise NotOurs(f"The distribution {found['id']} reads from {one.get('DomainName')}, not from this site's bucket. Nothing was changed.")
    return held


def ensure_distribution(aws: Aws, name: str, wanted: dict, found: dict | None, held: dict | None = None, form_secret: str | None = None) -> dict:
    if found is None:
        made = aws("cloudfront", "create-distribution-with-tags", "--distribution-config-with-tags", json.dumps({"DistributionConfig": wanted, "Tags": {"Items": tags(name)}}))["Distribution"]
        aws.say(f"Made the CloudFront distribution {made['Id']} ({made['DomainName']}). It takes a few minutes to reach every edge.")
        return {"id": made["Id"], "arn": made["ARN"], "domain": made["DomainName"]}
    held = held or distribution_reads_ours(aws, found, wanted["Origins"]["Items"][0]["DomainName"])
    config = held.get("DistributionConfig") or {}
    host, secret = contact_way(config)
    repaired = bool(host and form_secret and secret != form_secret)
    if host:                                             # the form's way through, which `contact` added, is kept, with the secret the function holds
        wanted = with_contact(wanted, host, form_secret or secret, wanted["DefaultCacheBehavior"]["ResponseHeadersPolicyId"])
    if shape(config) != shape(wanted) or repaired:
        aws("cloudfront", "update-distribution", "--id", found["id"], "--if-match", held["ETag"], "--distribution-config",
            json.dumps({**wanted, "CallerReference": config.get("CallerReference") or wanted["CallerReference"]}))
        aws.say(f"Put the distribution {found['id']} back as this tool makes it" + (", with the form's secret as the function holds it." if repaired else "."))
    return found


def ensure_aliases(aws: Aws, zone: str, domain: str, www: bool, target: str) -> None:
    changes = []
    for host in names(domain, www):
        held = {r.get("Type"): r for r in records(aws, zone, host)}
        for kind in ("A", "AAAA"):
            if kind in held and alias_points(held[kind]) == target.rstrip(".").lower():
                continue
            changes.append({"Action": "UPSERT", "ResourceRecordSet": {"Name": host, "Type": kind,
                                                                       "AliasTarget": {"HostedZoneId": CLOUDFRONT_ZONE, "DNSName": target, "EvaluateTargetHealth": False}}})
    if changes:
        aws("route53", "change-resource-record-sets", "--hosted-zone-id", zone, "--change-batch", json.dumps({"Comment": "factory-site", "Changes": changes}))


def create(aws: Aws, name: str, domain: str, zone: str, www: bool) -> int:
    account, region = account_and_region(aws)
    zone_covers(aws, zone, domain)
    # EVERYTHING THAT CAN BE REFUSED IS ASKED FIRST, and only asked. A refusal leaves nothing half made.
    state = bucket_state(aws, name, account)
    oac, function, policy = find_oac(aws, name), find_function(aws, name), find_policy(aws, name)
    cert, there = find_cert(aws, name, domain), find_distribution(aws, name)
    held = distribution_reads_ours(aws, there, f"{bucket_name(name, account)}.s3.{region}.amazonaws.com") if there else None
    form = aws("lambda", "get-function-configuration", "--function-name", contact_name(name), missing=("ResourceNotFoundException",)) if there else None
    form_secret = (((form or {}).get("Environment") or {}).get("Variables") or {}).get("ORIGIN_SECRET")
    if there and sorted(there["aliases"]) != sorted(names(domain, www)) and there["aliases"]:
        aws.say(f"The site {name} answered at {', '.join(there['aliases'])}; it is being put back to {', '.join(names(domain, www))}.")
    dns_free(aws, zone, domain, www, there["domain"] if there else None)
    # MADE FROM HERE ON, each only if it is not there (and put back as this tool makes it if it is).
    bucket = ensure_bucket(aws, name, account, region, state)
    cert = ensure_cert(aws, name, domain, www, zone, cert)
    oac_id = ensure_oac(aws, name, oac)
    function_arn = ensure_function(aws, name, domain, function)
    policy_id = ensure_policy(aws, name, policy)
    dist = ensure_distribution(aws, name, distribution_config(name, domain, www, bucket, region, oac_id, cert, function_arn, policy_id), there, held, form_secret)
    aws("s3api", "put-bucket-policy", "--bucket", bucket, "--expected-bucket-owner", account, "--policy", json.dumps(bucket_policy(bucket, dist["arn"])))
    ensure_aliases(aws, zone, domain, www, dist["domain"])
    aws.say(f"The site {name} is at https://{domain}/" + (f" (and https://www.{domain}/ sends people there)" if www else "") + ". It is empty until it is published:")
    aws.say(f"  python3 hosting/aws_site.py publish {name} --from site/out/{name} --bucket {bucket} --distribution {dist['id']}")
    aws.say(f"Its bucket is {bucket} and its distribution {dist['id']}: the workflow that publishes it is given these two (docs/SITES.md).")
    return 0


# Publishing.

def local_files(src: pathlib.Path) -> dict[str, dict]:
    if not (src / "index.html").is_file() or not (src / "404.html").is_file():
        raise Stop(f"{src} has no index.html and 404.html: it is not a built site. Build it with `python3 site/build.py` first.")
    found = {}
    for path in sorted(src.rglob("*")):
        if path.is_symlink():
            raise Stop(f"{path} is a symbolic link. Nothing was published: a built site has none.")
        if not path.is_file():
            continue
        key = path.relative_to(src).as_posix()
        kind = TYPES.get(path.suffix.lower())
        if kind is None:
            raise Stop(f"{key}: this tool does not know what kind of file a {path.suffix or 'file with no ending'} is, so it would be served wrongly. Nothing was published.")
        data = path.read_bytes()
        cache = LONG if FINGERPRINTED.search(key) else SHORT
        found[key] = {"path": str(path), "md5": hashlib.md5(data).hexdigest(), "type": kind, "cache": cache}
    return found


def publish(aws: Aws, name: str, src: pathlib.Path, bucket: str | None = None, distribution: str | None = None) -> int:
    files = local_files(src)
    account = aws.account()
    if bucket is None or distribution is None:
        if bucket_state(aws, name, account) != "ours":
            raise Stop(f"There is no site called {name} here yet: make it with `create {name} …`.")
        found = find_distribution(aws, name)
        if found is None:
            raise Stop(f"The site {name} has no distribution yet: run `create {name} …` again to finish it.")
        bucket, distribution = bucket_name(name, account), found["id"]
    elif bucket != bucket_name(name, account):
        raise Stop(f"{bucket} is not the site {name}'s bucket ({bucket_name(name, account)}). Nothing was written or removed.")
    else:
        held_tags = (aws("s3api", "get-bucket-tagging", "--bucket", bucket, "--expected-bucket-owner", account, missing=("NoSuchTagSet",)) or {}).get("TagSet") or []
        if not ours(held_tags, name):
            raise Stop(f"The bucket {bucket} is not tagged as the site {name}'s (project=factory, factory-site={name}). Nothing was written or removed.")
    owner = ("--expected-bucket-owner", account)
    held = {o["Key"]: o.get("ETag", "").strip('"') for o in aws("s3api", "list-objects-v2", "--bucket", bucket, *owner).get("Contents") or []}
    # The fingerprinted files first, the pages last: a page is never served before what it names is there.
    order = sorted(files, key=lambda k: (0 if FINGERPRINTED.search(k) else 2 if k.endswith(".html") else 1, k))
    sent = 0
    for key in order:
        one = files[key]
        if held.get(key) == one["md5"]:
            continue
        aws("s3api", "put-object", "--bucket", bucket, *owner, "--key", key, "--body", one["path"], "--content-type", one["type"], "--cache-control", one["cache"])
        sent += 1
    gone = sorted(set(held) - set(files))
    for start in range(0, len(gone), 1000):
        aws("s3api", "delete-objects", "--bucket", bucket, *owner, "--delete", json.dumps({"Objects": [{"Key": k} for k in gone[start:start + 1000]], "Quiet": True}))
    if sent or gone:
        aws("cloudfront", "create-invalidation", "--distribution-id", distribution, "--paths", "/*")
        aws.say(f"Published {name}: {sent} file{'' if sent == 1 else 's'} sent, {len(gone)} removed, {len(files) - sent} unchanged. CloudFront was told to forget what it held; "
                "people see the new pages within a few minutes.")
    else:
        aws.say(f"{name}: nothing has changed since it was last published. Nothing was sent.")
    return 0


# The form's backend.

def zipped() -> tuple[str, str]:
    """(a zip of hosting/contact/handler.py, the same bytes every time; its SHA-256 as Lambda writes it)."""
    code = (ROOT / "hosting" / "contact" / "handler.py").read_bytes()
    handle, path = tempfile.mkstemp(prefix="factory-site-contact-", suffix=".zip")
    os.close(handle)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        info = zipfile.ZipInfo("handler.py", date_time=(1980, 1, 1, 0, 0, 0))
        info.external_attr, info.compress_type = 0o644 << 16, zipfile.ZIP_DEFLATED
        z.writestr(info, code)
    return path, base64.b64encode(hashlib.sha256(pathlib.Path(path).read_bytes()).digest()).decode()


def lambda_trust(account: str) -> dict:
    return {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole",
                                                    "Condition": {"StringEquals": {"aws:SourceAccount": account}}}]}


def role_leaves(domain: str, log_arn: str, table_arn: str, identity_arn: str) -> dict:
    """The form's role: its own log; counting in its own table; and sending email from the domain's SES identity,
    as contact@DOMAIN and no other address. (For SES v2's SendEmail the identity is the one resource AWS requires
    a policy to name; a configuration set is named only when one is used, and none is.)"""
    return {LOG_LEAVE: {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"], "Resource": f"{log_arn}:*"}]},
            COUNT_LEAVE: {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "dynamodb:UpdateItem", "Resource": table_arn}]},
            SES_LEAVE: {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "ses:SendEmail", "Resource": identity_arn,
                                                                 "Condition": {"StringEquals": {"ses:FromAddress": f"contact@{domain}"}}}]}}


def table_there(aws: Aws, name: str) -> str:
    """How the form's table of counters stands: "absent", "ours", or "unfinished" (this tool's, made, and stopped
    before what lapses was set to be removed). A table of its name that is not this tool's, or not of the shape
    it makes, stops everything."""
    table = contact_name(name)
    found = aws("dynamodb", "describe-table", "--table-name", table, missing=("ResourceNotFoundException",))
    if found is None:
        return "absent"
    said = found.get("Table") or {}
    held = aws("dynamodb", "list-tags-of-resource", "--resource-arn", said.get("TableArn") or "").get("Tags") or []
    if not ours(held, name) or said.get("KeySchema") != [{"AttributeName": "window", "KeyType": "HASH"}] \
            or (said.get("BillingModeSummary") or {}).get("BillingMode", "PAY_PER_REQUEST") != "PAY_PER_REQUEST":
        raise NotOurs(f"There is already a table called {table} that this tool did not make, or not as it makes one. Nothing was changed.")
    lapses = aws("dynamodb", "describe-time-to-live", "--table-name", table).get("TimeToLiveDescription") or {}
    return "ours" if lapses.get("TimeToLiveStatus") in ("ENABLED", "ENABLING") and lapses.get("AttributeName") == "until" else "unfinished"


def ensure_table(aws: Aws, name: str, state: str) -> None:
    """The counters: one item an hour and one a day, each removed by DynamoDB itself once it has lapsed. Paid for by
    the request, so it costs nothing standing still."""
    table = contact_name(name)
    if state == "absent":
        aws("dynamodb", "create-table", "--table-name", table, "--billing-mode", "PAY_PER_REQUEST", "--attribute-definitions", "AttributeName=window,AttributeType=S",
            "--key-schema", "AttributeName=window,KeyType=HASH", "--tags", *(f"Key={t['Key']},Value={t['Value']}" for t in tags(name)))
    if state != "ours":
        for _ in range(40):
            if (aws("dynamodb", "describe-table", "--table-name", table).get("Table") or {}).get("TableStatus") == "ACTIVE":
                break
            aws.sleep(3)
        else:
            raise Stop(f"The table {table} is still being made after two minutes. Run `contact` again in a moment: it carries on from here.")
        aws("dynamodb", "update-time-to-live", "--table-name", table, "--time-to-live-specification", "Enabled=true,AttributeName=until")
        aws.say(f"Made the table {table}, which counts what the form sends." if state == "absent" else f"Finished the table {table}, which an earlier run made.")


def role_there(aws: Aws, role: str, name: str, leaves: tuple) -> dict | None:
    found = aws("iam", "get-role", "--role-name", role, missing=("NoSuchEntity",))
    if found is None:
        return None
    inline = aws("iam", "list-role-policies", "--role-name", role).get("PolicyNames") or []
    attached = aws("iam", "list-attached-role-policies", "--role-name", role).get("AttachedPolicies") or []
    if not ours((found.get("Role") or {}).get("Tags"), name) or attached or set(inline) - set(leaves):
        raise NotOurs(f"There is already a role called {role} that this tool did not make, or that allows other things. Nothing was changed.")
    trust = found["Role"].get("AssumeRolePolicyDocument")
    if isinstance(trust, str):                              # the API gives it URL-encoded; the `aws` command usually decodes it
        trust = json.loads(urllib.parse.unquote(trust))
    return {"arn": found["Role"]["Arn"], "inline": inline, "trust": trust}


def log_there(aws: Aws, name: str, account: str, region: str) -> dict | None:
    log = log_name(name)
    found = next((g for g in aws("logs", "describe-log-groups", "--log-group-name-prefix", log).get("logGroups") or [] if g.get("logGroupName") == log), None)
    if found is None:
        return None
    if not ours(aws("logs", "list-tags-for-resource", "--resource-arn", f"arn:aws:logs:{region}:{account}:log-group:{log}").get("tags"), name):
        raise NotOurs(f"There is already a log group {log} that this tool did not make. Nothing was changed.")
    return found


def function_there(aws: Aws, name: str) -> dict | None:
    found = aws("lambda", "get-function", "--function-name", contact_name(name), missing=("ResourceNotFoundException",))
    if found is None:
        return None
    if not ours(found.get("Tags"), name) or (found.get("Configuration") or {}).get("PackageType", "Zip") != "Zip":
        raise NotOurs(f"There is already a function called {contact_name(name)} that this tool did not make. Nothing was changed.")
    return found


def identity_there(aws: Aws, domain: str, name: str) -> dict | None:
    """The SES identity for the domain: None, or what SES says of it, with `ours`. One that is not this tool's is
    used only if it is already verified, and is never changed."""
    found = aws("sesv2", "get-email-identity", "--email-identity", domain, missing=("NotFoundException",))
    if found is None:
        return None
    mine = ours(found.get("Tags"), name)
    if not mine and not found.get("VerifiedForSendingStatus"):
        raise NotOurs(f"There is already an SES identity for {domain} that this tool did not make, and it is not verified for sending. Nothing was changed: "
                      "verify it yourself in the SES console, or remove it, and run this again.")
    return {**found, "ours": mine}


def wait_ready(aws: Aws, fn: str, tries: int = 60) -> dict:
    for _ in range(tries):
        config = aws("lambda", "get-function-configuration", "--function-name", fn)
        if config.get("State", "Active") in ("Active", "Inactive") and config.get("LastUpdateStatus", "Successful") == "Successful":
            return config
        if config.get("State") == "Failed" or config.get("LastUpdateStatus") == "Failed":
            raise Stop(f"Lambda could not make {fn} ready ({config.get('StateReasonCode') or config.get('LastUpdateStatusReasonCode') or 'no reason given'}).")
        aws.sleep(5)
    raise Stop(f"{fn} is still not ready. Run this again in a moment: it carries on from here.")


def bare(dist: dict) -> str | None:
    """The name a site answers at, without www."""
    return next((a for a in dist.get("aliases") or [] if not a.startswith("www.")), None)


def ensure_identity(aws: Aws, name: str, domain: str, zone: str, found: dict | None, tries: int = 30) -> bool:
    """The domain's SES identity, with Easy DKIM: made if there is none, its three DKIM records written to the
    zone, and waited for a while. -> whether SES says it may send from the domain yet."""
    if found is None:
        found = aws("sesv2", "create-email-identity", "--email-identity", domain, "--tags", *(f"Key={t['Key']},Value={t['Value']}" for t in tags(name)))
        aws.say(f"Made the SES identity for {domain}, signed by Easy DKIM.")
    if found.get("VerifiedForSendingStatus"):
        return True
    if found.get("ours", True):
        wanted = [(f"{t}._domainkey.{domain}", f"{t}.dkim.amazonses.com") for t in (found.get("DkimAttributes") or {}).get("Tokens") or []]
        changes = []
        for host, value in wanted:
            there = [r for r in records(aws, zone, host) if r.get("Type") == "CNAME"]
            held = [v.get("Value", "").rstrip(".") for r in there for v in r.get("ResourceRecords") or []]
            if there and held != [value]:
                raise Stop(f"The zone already has {host} saying something else. Nothing was written: remove it, and run this again.")
            if not there:
                changes.append({"Action": "UPSERT", "ResourceRecordSet": {"Name": host, "Type": "CNAME", "TTL": 1800, "ResourceRecords": [{"Value": value}]}})
        if changes:
            aws("route53", "change-resource-record-sets", "--hosted-zone-id", zone, "--change-batch", json.dumps({"Comment": marker(name), "Changes": changes}))
            aws.say(f"Wrote the {len(changes)} DKIM records that let SES send as {domain}. Waiting for SES to see them…")
    for _ in range(tries):
        now = aws("sesv2", "get-email-identity", "--email-identity", domain)
        if now.get("VerifiedForSendingStatus"):
            return True
        aws.sleep(10)
    return False


def with_contact(config: dict, host: str, secret: str, policy: str | None) -> dict:
    """A distribution's settings with the form's way through: an origin for the function's address, carrying the
    secret header, and a behaviour that sends `/api/contact` to it uncached. Anything else is left as it is."""
    config = json.loads(json.dumps(config))
    origins = [o for o in (config.get("Origins") or {}).get("Items") or [] if o.get("Id") != CONTACT_ORIGIN]
    origins.append({"Id": CONTACT_ORIGIN, "DomainName": host, "OriginPath": "", "CustomHeaders": {"Quantity": 1, "Items": [{"HeaderName": SECRET_HEADER, "HeaderValue": secret}]},
                    "CustomOriginConfig": {"HTTPPort": 80, "HTTPSPort": 443, "OriginProtocolPolicy": "https-only", "OriginSslProtocols": {"Quantity": 1, "Items": ["TLSv1.2"]},
                                           "OriginReadTimeout": 30, "OriginKeepaliveTimeout": 5},
                    "ConnectionAttempts": 3, "ConnectionTimeout": 10})
    config["Origins"] = {"Quantity": len(origins), "Items": origins}
    behaviours = [b for b in (config.get("CacheBehaviors") or {}).get("Items") or [] if b.get("PathPattern") != API_PATH]
    every = ["GET", "HEAD", "OPTIONS", "PUT", "PATCH", "POST", "DELETE"]      # CloudFront lets POST through only with all seven; the function answers 405 to the rest
    behaviours.append({"PathPattern": API_PATH, "TargetOriginId": CONTACT_ORIGIN, "ViewerProtocolPolicy": "https-only", "Compress": False,
                       "CachePolicyId": CACHING_DISABLED, "OriginRequestPolicyId": ALL_BUT_HOST,
                       **({"ResponseHeadersPolicyId": policy} if policy else {}),
                       "AllowedMethods": {"Quantity": 7, "Items": every, "CachedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]}},
                       "FunctionAssociations": {"Quantity": 0}, "LambdaFunctionAssociations": {"Quantity": 0}, "FieldLevelEncryptionId": "", "SmoothStreaming": False})
    config["CacheBehaviors"] = {"Quantity": len(behaviours), "Items": behaviours}
    return config


def contact_way(config: dict) -> tuple[str | None, str | None]:
    """(the form's address, its secret) as a distribution's settings hold them, or (None, None)."""
    for origin in (config.get("Origins") or {}).get("Items") or []:
        if origin.get("Id") == CONTACT_ORIGIN:
            header = next((h.get("HeaderValue") for h in (origin.get("CustomHeaders") or {}).get("Items") or [] if h.get("HeaderName") == SECRET_HEADER), None)
            return origin.get("DomainName"), header
    return None, None


def contact(aws: Aws, name: str, zone: str, plan: bool = False, per_hour: int | None = None, per_day: int | None = None) -> int:
    serverless.new_enough(aws)                           # first: can the `aws` command finish what it begins (the last step needs a recent one)?
    account, region = account_and_region(aws)
    dist = find_distribution(aws, name)
    if dist is None:
        raise Stop(f"There is no site called {name} here yet: make it with `create {name} …` first. The form is reached through the site's own address.")
    domain = bare(dist)
    if not domain:
        raise Stop(f"The site {name} answers at no name yet: run `create {name} …` again to finish it.")
    zone_covers(aws, zone, domain)
    fn = role = contact_name(name)
    log_arn = f"arn:aws:logs:{region}:{account}:log-group:{log_name(name)}"
    # Asked first, only asked: anything of these names that is not this tool's stops everything here.
    log, held_role, there = log_there(aws, name, account, region), role_there(aws, role, name, (LOG_LEAVE, SES_LEAVE, COUNT_LEAVE)), function_there(aws, name)
    table = table_there(aws, name)
    identity = identity_there(aws, domain, name)
    production = bool(aws("sesv2", "get-account").get("ProductionAccessEnabled"))
    address = aws("lambda", "get-function-url-config", "--function-name", fn, missing=("ResourceNotFoundException",)) if there else None
    allowed = aws("lambda", "get-policy", "--function-name", fn, missing=("ResourceNotFoundException",)) if there else None
    held_env = dict((((there or {}).get("Configuration") or {}).get("Environment") or {}).get("Variables") or {})
    # The secret CloudFront adds to every request it passes on: the one the function already holds, or a new one.
    # Never printed, never written to a file, never in --plan.
    secret = held_env.get("ORIGIN_SECRET") or ("(a new secret, not shown)" if plan else secrets.token_urlsafe(48))
    aws.hide(secret)                                     # from here on no failure of any command can show it
    caps = {"PER_HOUR": str(per_hour if per_hour is not None else held_env.get("PER_HOUR") or PER_HOUR),
            "PER_DAY": str(per_day if per_day is not None else held_env.get("PER_DAY") or PER_DAY)}
    return made_contact(aws, name, zone, domain, dist, fn, role, log_arn, account, log, held_role, there, identity, production, address, allowed, held_env, secret, table, caps)


def made_contact(aws, name, zone, domain, dist, fn, role, log_arn, account, log, held_role, there, identity, production, address, allowed, held_env, secret, table, caps) -> int:
    region = aws.region()
    verified = ensure_identity(aws, name, domain, zone, identity)
    ensure_table(aws, name, table)
    if log is None:
        aws("logs", "create-log-group", "--log-group-name", log_name(name), "--tags", ",".join(f"{t['Key']}={t['Value']}" for t in tags(name)))
    if not log or log.get("retentionInDays") != CONTACT_LOG_DAYS:
        aws("logs", "put-retention-policy", "--log-group-name", log_name(name), "--retention-in-days", str(CONTACT_LOG_DAYS))
    if held_role is None:
        role_arn = aws("iam", "create-role", "--role-name", role, "--description", f"The form of the site {name}: send as contact@{domain}, write its own log",
                       "--assume-role-policy-document", json.dumps(lambda_trust(account)), "--tags", json.dumps(tags(name)))["Role"]["Arn"]
    else:
        role_arn = held_role["arn"]
        aws("iam", "update-assume-role-policy", "--role-name", role, "--policy-document", json.dumps(lambda_trust(account)))
    table_arn = f"arn:aws:dynamodb:{region}:{account}:table/{contact_name(name)}"
    for leave, document in role_leaves(domain, log_arn, table_arn, f"arn:aws:ses:{region}:{account}:identity/{domain}").items():
        aws("iam", "put-role-policy", "--role-name", role, "--policy-name", leave, "--policy-document", json.dumps(document))
    env = {**held_env, "ORIGIN_SECRET": secret, "SITE_DOMAIN": domain, "TABLE_NAME": contact_name(name), **caps}      # RECIPIENT, when the owner has set it, is kept as it is
    path, sha = zipped()
    try:
        if there is None:
            asked = ["lambda", "create-function", "--function-name", fn, "--description", f"The form of the site {name} (hosting/contact/handler.py)",
                     "--runtime", RUNTIME, "--handler", "handler.lambda_handler", "--role", role_arn, "--zip-file", f"fileb://{path}", "--architectures", "arm64",
                     "--memory-size", str(CONTACT_MEMORY), "--timeout", str(CONTACT_TIMEOUT), "--environment", json.dumps({"Variables": env}),
                     "--tags", ",".join(f"{t['Key']}={t['Value']}" for t in tags(name))]
            for _ in range(6):                           # a role just made takes a moment before Lambda may take it
                if aws(*asked, missing=("InvalidParameterValueException",)) is not None:
                    break
                aws.sleep(10)
            else:
                raise Stop(f"Lambda would not make {fn}: it could not take the role {role} after a minute. Nothing answers anywhere. Run `contact` again in a minute.")
            aws.say(f"Made the function {fn}.")
        else:
            config = there.get("Configuration") or {}
            if config.get("CodeSha256") != sha:
                aws("lambda", "update-function-code", "--function-name", fn, "--zip-file", f"fileb://{path}")
                wait_ready(aws, fn)
                aws.say(f"Sent {fn} the code as it is now.")
            if held_env != env or config.get("MemorySize") != CONTACT_MEMORY or config.get("Timeout") != CONTACT_TIMEOUT or config.get("Runtime") != RUNTIME:
                aws("lambda", "update-function-configuration", "--function-name", fn, "--environment", json.dumps({"Variables": env}), "--memory-size", str(CONTACT_MEMORY),
                    "--timeout", str(CONTACT_TIMEOUT), "--runtime", RUNTIME, "--role", role_arn)
    finally:
        os.unlink(path)
    wait_ready(aws, fn)
    aws("lambda", "put-function-concurrency", "--function-name", fn, "--reserved-concurrent-executions", str(CONTACT_COPIES))      # before it has an address
    if address is None:
        address = aws("lambda", "create-function-url-config", "--function-name", fn, "--auth-type", "NONE")
    found = floor.ADDRESS.fullmatch(str(address.get("FunctionUrl") or ""))
    if not found:
        raise Stop(f"Lambda did not say what {fn}'s address is. Run `contact` again.")
    host = found.group(1)
    try:
        held = [one.get("Sid") for one in json.loads((allowed or {}).get("Policy") or "{}").get("Statement") or []]
    except ValueError:
        held = []
    for sid, how in PUBLIC:                              # both are needed: lambda:InvokeFunctionUrl for auth NONE, and lambda:InvokeFunction through the URL
        if sid not in held:
            aws("lambda", "add-permission", "--function-name", fn, "--statement-id", sid, *how)
    # The site's own way to it: /api/contact, through CloudFront, with the secret. Only this tool's distribution.
    current = aws("cloudfront", "get-distribution-config", "--id", dist["id"])
    config = current.get("DistributionConfig") or {}
    if contact_way(config) != (host, secret) or shape(config) != shape(with_contact(config, host, secret, behaviour_policy(config))):
        aws("cloudfront", "update-distribution", "--id", dist["id"], "--if-match", current["ETag"], "--distribution-config",
            json.dumps(with_contact(config, host, secret, behaviour_policy(config))))
        aws.say(f"The site's distribution now sends {API_PATH} to the form, uncached. It takes CloudFront a few minutes to reach every edge.")
    recipient = bool(env.get("RECIPIENT"))
    aws.say(f"The form of https://{domain}/ sends to the function {fn} through {API_PATH}. A request that did not come through the site is refused.")
    aws.say(f"It sends at most {caps['PER_HOUR']} emails an hour and {caps['PER_DAY']} a day (`contact {name} --zone {zone} --per-hour N --per-day N` changes that). "
            f"At most {CONTACT_COPIES} copies of the function run at once, which bounds what the function itself can cost. A flood of messages can still use up the "
            "allowance, and real people are then told to try later until the hour or the day has passed.")
    aws.say(f"It sends email as contact@{domain} through Amazon SES in {aws.region()}." + ("" if verified else
            f" SES has not yet verified {domain} (the DKIM records can take up to a few hours to be seen): until it has, nothing can be sent. Run `contact {name} --zone {zone}` again later to check."))
    if not production:
        aws.say(f"THIS ACCOUNT'S SES IS IN THE SANDBOX in {aws.region()}: it may send only to addresses verified in SES, so mail to the recipient is refused unless that address is "
                "verified too. Ask for production access in the SES console (Account dashboard, Request production access), or verify the recipient's address there.")
    aws.say("The recipient is set." if recipient else "Nobody receives the messages yet: until a recipient is set, the form answers that it cannot take messages.")
    aws.say(f"To {'change' if recipient else 'set'} who receives them, run this and type the address when it asks (it is never an argument, never printed, and every other setting is kept):")
    aws.say(f"  python3 hosting/aws_site.py recipient {name}")
    return 0


def behaviour_policy(config: dict) -> str | None:
    """The response-headers policy the site's pages are served with: the form's answers are given the same."""
    return (config.get("DefaultCacheBehavior") or {}).get("ResponseHeadersPolicyId") or None


def recipient(aws: Aws, name: str, address: str) -> int:
    """Set who receives the form's messages: merged into the function's settings, everything else kept."""
    fn = contact_name(name)
    there = function_there(aws, name)
    if there is None:
        raise Stop(f"The site {name} has no form yet: make it with `contact {name} --zone …` first.")
    config = aws("lambda", "get-function-configuration", "--function-name", fn)
    env = dict(((config.get("Environment") or {}).get("Variables") or {}))
    aws.hide(address)
    env["RECIPIENT"] = address
    aws("lambda", "update-function-configuration", "--function-name", fn, "--environment", json.dumps({"Variables": env}))
    wait_ready(aws, fn)
    aws.say("recipient set")
    return 0


# The role the publishing workflow takes.

def oidc_provider(aws: Aws, account: str, make: bool) -> str:
    for one in aws("iam", "list-open-id-connect-providers").get("OpenIDConnectProviderList") or []:
        if str(one.get("Arn", "")).endswith(f":oidc-provider/{GITHUB_OIDC}"):
            return one["Arn"]
    if not make:
        raise Stop("This account has no OpenID Connect provider for GitHub Actions yet, so no workflow can take a role in it. Nothing was made. "
                   "Add it once for the whole account (it is shared by every role that trusts GitHub), and run this again:\n"
                   f"  aws iam create-open-id-connect-provider --url https://{GITHUB_OIDC} --client-id-list sts.amazonaws.com\n"
                   "or give --make-provider and this tool adds exactly that.")
    made = aws("iam", "create-open-id-connect-provider", "--url", f"https://{GITHUB_OIDC}", "--client-id-list", "sts.amazonaws.com", "--tags", json.dumps(floor.TAGS))
    aws.say(f"Added GitHub Actions' OpenID Connect provider to the account ({GITHUB_OIDC}).")
    return made["OpenIDConnectProviderArn"]


def subject_prefix(repo: str, prefix: str | None) -> str:
    """The start of the token subject GitHub gives this repository's workflows: repo:OWNER/REPO unless told otherwise.
    What is told must be exactly that, or that with both names' numeric ids, for the same OWNER/REPO."""
    if prefix is None:
        return f"repo:{repo}"
    found = SUBJECT_PREFIX.fullmatch(prefix)
    owner, name = repo.split("/", 1)
    if (not found or bool(found.group(2)) != bool(found.group(4))
            or found.group(1).lower() != owner.lower() or found.group(3).lower() != name.lower()):
        raise Stop(f"--subject-prefix is the sub_claim_prefix GitHub gives {repo}: repo:{repo}, or repo:{owner}@ID/{name}@ID with both numeric ids "
                   f"(see `gh api repos/{repo}/actions/oidc/customization/sub`). Nothing was asked of AWS.")
    return prefix


def publisher_trust(provider: str, prefix: str) -> dict:
    return {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Federated": provider}, "Action": "sts:AssumeRoleWithWebIdentity",
                                                    "Condition": {"StringEquals": {f"{GITHUB_OIDC}:aud": "sts.amazonaws.com", f"{GITHUB_OIDC}:sub": f"{prefix}:ref:refs/heads/main"}}}]}


def publisher_leave(bucket: str, distribution_arn: str) -> dict:
    return {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["s3:ListBucket", "s3:GetBucketTagging"], "Resource": f"arn:aws:s3:::{bucket}"},
        {"Effect": "Allow", "Action": ["s3:PutObject", "s3:DeleteObject"], "Resource": f"arn:aws:s3:::{bucket}/*"},
        {"Effect": "Allow", "Action": "cloudfront:CreateInvalidation", "Resource": distribution_arn}]}


def publisher(aws: Aws, name: str, repo: str, make_provider: bool, prefix: str | None = None) -> int:
    prefix = subject_prefix(repo, prefix)
    account = aws.account()
    if bucket_state(aws, name, account) != "ours":
        raise Stop(f"There is no site called {name} here yet: make it with `create {name} …` first.")
    dist = find_distribution(aws, name)
    if dist is None:
        raise Stop(f"The site {name} has no distribution yet: run `create {name} …` again to finish it.")
    role = publisher_name(name)
    held = role_there(aws, role, name, (SITE_LEAVE,))
    provider = oidc_provider(aws, account, make_provider)
    wanted = publisher_trust(provider, prefix)
    trust = json.dumps(wanted)
    if held is None:
        arn = aws("iam", "create-role", "--role-name", role, "--description", f"Publishes the site {name}, from {repo}'s main branch only", "--max-session-duration", "3600",
                  "--assume-role-policy-document", trust, "--tags", json.dumps(tags(name)))["Role"]["Arn"]
    else:
        arn = held["arn"]
        if held.get("trust") != wanted:
            aws("iam", "update-assume-role-policy", "--role-name", role, "--policy-document", trust)
            aws.say(f"Updated who may take the role {role}: now a token whose subject is {prefix}:ref:refs/heads/main.")
    aws("iam", "put-role-policy", "--role-name", role, "--policy-name", SITE_LEAVE, "--policy-document", json.dumps(publisher_leave(bucket_name(name, account), dist["arn"])))
    upper = name.upper().replace("-", "_")
    aws.say(f"The role {arn} may be taken by GitHub Actions running on the main branch of {repo} (token subject {prefix}:ref:refs/heads/main), and by nothing else. It may list, put and delete files in "
            f"{bucket_name(name, account)} and invalidate the distribution {dist['id']}, and do nothing else.")
    aws.say(f"Set these as variables of {repo} (Settings, Secrets and variables, Actions, Variables). None is a secret:")
    aws.say(f"  SITE_{upper}_ROLE={arn}\n  SITE_{upper}_BUCKET={bucket_name(name, account)}\n  SITE_{upper}_DISTRIBUTION={dist['id']}\n  SITE_REGION={aws.region()}")
    return 0


# The access logs.

def logs_rule(days: int) -> dict:
    """Every log removed by S3 itself `days` after it was written (and any older copy a day after, should versioning
    ever be switched on by hand); an upload left unfinished removed after a day."""
    return {"ID": "lapse", "Status": "Enabled", "Filter": {}, "Expiration": {"Days": days}, "NoncurrentVersionExpiration": {"NoncurrentDays": 1},
            "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1}}


def logs_policy(bucket: str, account: str) -> dict:
    """The logs' bucket's policy: CloudWatch Logs' delivery service may add log files under AWSLogs/ACCOUNT/, for this
    account's delivery sources only, and nothing more (the statement AWS itself would write, in the words of "Logs
    sent to Amazon S3", CloudWatch Logs User Guide). Nobody is given leave to read: that is for the account's own
    credentials. And nothing over plain http."""
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "AWSLogDeliveryWrite", "Effect": "Allow", "Principal": {"Service": "delivery.logs.amazonaws.com"}, "Action": "s3:PutObject",
         "Resource": f"arn:aws:s3:::{bucket}/AWSLogs/{account}/*",
         "Condition": {"StringEquals": {"s3:x-amz-acl": "bucket-owner-full-control", "aws:SourceAccount": account},
                       "ArnLike": {"aws:SourceArn": f"arn:aws:logs:{LOG_REGION}:{account}:delivery-source:*"}}},
        {"Sid": "OnlyOverTLS", "Effect": "Deny", "Principal": "*", "Action": "s3:*", "Resource": [f"arn:aws:s3:::{bucket}", f"arn:aws:s3:::{bucket}/*"],
         "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}


def logs_bucket_state(aws: Aws, name: str, account: str) -> tuple[str, int | None]:
    """(how the logs' bucket stands: "absent", "ours" or "unfinished", as for the site's bucket; how many days it
    keeps a log, if it says)."""
    bucket, owner = logs_bucket_name(name, account), ("--expected-bucket-owner", account)
    if aws("s3api", "head-bucket", "--bucket", bucket, *owner, missing=("404", "Not Found", "NoSuchBucket")) is None:
        return "absent", None
    held = (aws("s3api", "get-bucket-tagging", "--bucket", bucket, *owner, missing=("NoSuchTagSet",)) or {}).get("TagSet") or []
    if not logs_ours(held, name):
        inside = aws("s3api", "list-object-versions", "--bucket", bucket, *owner, "--max-items", "1")
        if held or inside.get("Versions") or inside.get("DeleteMarkers"):
            raise NotOurs(f"There is already a bucket called {bucket} that this tool did not make for the site {name}'s logs (it is not tagged project=factory, "
                          f"factory-site={name}, factory-site-part=logs). Nothing was changed.")
        return "unfinished", None
    rules = (aws("s3api", "get-bucket-lifecycle-configuration", "--bucket", bucket, *owner, missing=("NoSuchLifecycleConfiguration",)) or {}).get("Rules") or []
    days = next(((r.get("Expiration") or {}).get("Days") for r in rules if r.get("ID") == "lapse" and r.get("Status") == "Enabled"), None)
    return "ours", days


def logs_delivery(aws: Aws, name: str, account: str, dist_arn: str | None = None) -> dict:
    """The log delivery's three parts as they are: {"source", "destination", "deliveries"}. A part of their names
    that is not this tool's, or that leads anywhere but this site's distribution (`dist_arn`, when the site has one)
    and its logs' bucket, stops everything. AWS gives no tags in these parts' own answers: each part's are asked for
    by its ARN (`list-tags-for-resource`), and an answer that cannot be had stops everything too, changing nothing."""
    where = ("--region", LOG_REGION)

    def held(part: dict) -> dict | None:
        arn = part.get("arn")
        return aws("logs", "list-tags-for-resource", "--resource-arn", arn, *where).get("tags") if arn else None
    source = aws("logs", "get-delivery-source", "--name", delivery_source_name(name), *where, missing=("ResourceNotFoundException",))
    source = (source or {}).get("deliverySource") if source is not None else None
    if source is not None and not ours(held(source), name):
        raise NotOurs(f"There is already a log delivery source called {delivery_source_name(name)} (us-east-1) that this tool did not make. Nothing was changed.")
    if source is not None and dist_arn and (source.get("resourceArns") or []) != [dist_arn]:
        raise NotOurs(f"The log delivery source {delivery_source_name(name)} (us-east-1) is for another distribution, not the site {name}'s. Nothing was changed: "
                      "look at it in the CloudFront console (Logging) or remove it by hand.")
    destination = aws("logs", "get-delivery-destination", "--name", delivery_destination_name(name), *where, missing=("ResourceNotFoundException",))
    destination = (destination or {}).get("deliveryDestination") if destination is not None else None
    bucket_arn = f"arn:aws:s3:::{logs_bucket_name(name, account)}"
    if destination is not None and (not ours(held(destination), name)
                                    or ((destination.get("deliveryDestinationConfiguration") or {}).get("destinationResourceArn") or "").rstrip("/") != bucket_arn):
        raise NotOurs(f"There is already a log delivery destination called {delivery_destination_name(name)} (us-east-1) that this tool did not make, "
                      f"or that leads somewhere other than {logs_bucket_name(name, account)}. Nothing was changed.")
    deliveries = []
    if source is not None:
        for one in aws("logs", "describe-deliveries", "--delivery-source-names", delivery_source_name(name), *where).get("deliveries") or []:
            if one.get("deliverySourceName") != delivery_source_name(name):
                continue
            if not destination or one.get("deliveryDestinationArn") != destination.get("arn") or not ours(held(one), name):
                raise NotOurs(f"The site {name}'s log delivery source sends logs somewhere this tool did not set up (delivery {one.get('id')}). Nothing was changed.")
            deliveries.append(one)
    return {"source": source, "destination": destination, "deliveries": deliveries}


def logs_differ(delivery: dict) -> bool:
    """Whether a delivery of this tool's logs other fields, or to another path, than it now asks for."""
    held = delivery.get("s3DeliveryConfiguration") or {}
    return (tuple(delivery.get("recordFields") or ()) != LOG_FIELDS or not (held.get("suffixPath") or "").endswith(LOG_SUFFIX)
            or bool(held.get("enableHiveCompatiblePath")))


def logs_on(aws: Aws, name: str, days: int | None) -> int:
    account, region = account_and_region(aws)
    dist = find_distribution(aws, name)
    if dist is None:
        raise Stop(f"There is no site called {name} here yet: make it with `create {name} …` first.")
    bucket, owner, where = logs_bucket_name(name, account), ("--expected-bucket-owner", account), ("--region", LOG_REGION)
    # Asked first, only asked: anything of these names that is not this tool's stops everything here.
    state, held_days = logs_bucket_state(aws, name, account)
    parts = logs_delivery(aws, name, account, dist["arn"])
    if parts["destination"] is not None and parts["destination"].get("outputFormat") not in (None, LOG_FORMAT):
        raise Stop(f"The site {name}'s log delivery destination writes {parts['destination'].get('outputFormat')}, not {LOG_FORMAT}, and AWS cannot change that in place. "
                   f"Nothing was changed: run `logs {name} --off`, then this again.")
    keep = days or held_days or LOG_DAYS
    # MADE FROM HERE ON. The bucket first, with its policy, so the delivery has somewhere to write from the start.
    if state == "absent":
        aws("s3api", "create-bucket", "--bucket", bucket, "--object-ownership", "BucketOwnerEnforced",
            *(["--create-bucket-configuration", f"LocationConstraint={region}"] if region != "us-east-1" else []))
    aws("s3api", "put-public-access-block", "--bucket", bucket, *owner, "--public-access-block-configuration",
        "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true")
    aws("s3api", "put-bucket-encryption", "--bucket", bucket, *owner, "--server-side-encryption-configuration",
        json.dumps({"Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}, "BucketKeyEnabled": True}]}))
    aws("s3api", "put-bucket-lifecycle-configuration", "--bucket", bucket, *owner, "--lifecycle-configuration", json.dumps({"Rules": [logs_rule(keep)]}))
    aws("s3api", "put-bucket-policy", "--bucket", bucket, *owner, "--policy", json.dumps(logs_policy(bucket, account)))
    if state != "ours":
        aws("s3api", "put-bucket-tagging", "--bucket", bucket, *owner, "--tagging", json.dumps({"TagSet": logs_tags(name)}))
        aws.say(f"Made the bucket {bucket} for the site's logs: private, encrypted, nobody may read it but the account's own credentials." if state == "absent"
                else f"Finished the bucket {bucket}, which an earlier run made.")
    elif held_days != keep:
        aws.say(f"Logs are now kept about {keep} days" + (f" (they were kept about {held_days})." if held_days else "."))
    marks = ",".join(f"{t['Key']}={t['Value']}" for t in tags(name))
    if parts["source"] is None:
        aws("logs", "put-delivery-source", "--name", delivery_source_name(name), "--resource-arn", dist["arn"], "--log-type", "ACCESS_LOGS", "--tags", marks, *where)
    destination_arn = (parts["destination"] or {}).get("arn") or f"arn:aws:logs:{LOG_REGION}:{account}:delivery-destination:{delivery_destination_name(name)}"
    if parts["destination"] is None:
        aws("logs", "put-delivery-destination", "--name", delivery_destination_name(name), "--output-format", LOG_FORMAT,
            "--delivery-destination-configuration", f"destinationResourceArn=arn:aws:s3:::{bucket}", "--tags", marks, *where)
    where_to = json.dumps({"suffixPath": LOG_SUFFIX, "enableHiveCompatiblePath": False})
    if not parts["deliveries"]:
        aws("logs", "create-delivery", "--delivery-source-name", delivery_source_name(name), "--delivery-destination-arn", destination_arn,
            "--record-fields", *LOG_FIELDS, "--s3-delivery-configuration", where_to, "--tags", marks, *where)
        aws.say(f"CloudFront now delivers the site {name}'s access logs to {bucket}. The first arrive within a few minutes of the first visits.")
    else:
        for one in parts["deliveries"]:
            if logs_differ(one):
                aws("logs", "update-delivery-configuration", "--id", one["id"], "--record-fields", *LOG_FIELDS, "--s3-delivery-configuration", where_to, *where)
                aws.say(f"Put the site {name}'s log delivery back to the fields and path this tool sets (AWS says changes take effect within 12 hours).")
    aws.say(f"The site {name}'s access logs are on, kept about {keep} days in {bucket} (under AWSLogs/{account}/CloudFront/{dist['id']}/, by year, month, day and hour): "
            f"each is due for removal {keep} days after it was written, and S3 removes it by itself, usually within a day or so of that. Each line is one request: its time, the address asked for and its query string, the result and size, the visitor's IP address, "
            "the page that linked there and the browser or program's own description of itself. Never cookies.")
    aws.say("Only the account's own credentials can read them; the publishing role cannot. To read them: "
            f"aws s3 ls s3://{bucket}/AWSLogs/{account}/CloudFront/ --recursive   and   aws s3 cp s3://{bucket}/KEY .")
    if keep != LOG_DAYS:
        aws.say(f"The .com's privacy page says logs are kept about {LOG_DAYS} days. They are now kept about {keep}: change the page (site/src/com-privacy.html) to say so.")
    aws.say(f"To stop keeping them: python3 hosting/aws_site.py logs {name} --off")
    return 0


def logs_off(aws: Aws, name: str) -> int:
    account = aws.account()
    state, held_days = logs_bucket_state(aws, name, account)
    dist = find_distribution(aws, name)
    parts = logs_delivery(aws, name, account, dist["arn"] if dist else None)
    if logs_remove_delivery(aws, name, parts):
        aws.say(f"The site {name}'s access logs are off: CloudFront delivers no new ones (it can take it a few minutes to stop).")
    else:
        aws.say(f"The site {name}'s access logs were already off. Nothing was changed.")
    if state != "absent":
        aws.say(f"The logs already kept stay in {logs_bucket_name(name, account)} until each lapses"
                + (f" (each is due for removal {held_days} days after it was written)" if held_days else "") + f", or until `delete {name} --yes` removes the bucket and every log in it.")
    return 0


def logs_remove_delivery(aws: Aws, name: str, parts: dict) -> bool:
    """The delivery first (logs stop), then its source and its destination, as AWS says to remove them. -> whether
    there was anything to remove."""
    where = ("--region", LOG_REGION)
    for one in parts["deliveries"]:
        aws("logs", "delete-delivery", "--id", one["id"], *where, missing=("ResourceNotFoundException",))
    if parts["source"] is not None:
        aws("logs", "delete-delivery-source", "--name", delivery_source_name(name), *where, missing=("ResourceNotFoundException",))
    if parts["destination"] is not None:
        aws("logs", "delete-delivery-destination", "--name", delivery_destination_name(name), *where, missing=("ResourceNotFoundException",))
    return bool(parts["deliveries"] or parts["source"] is not None or parts["destination"] is not None)


# Seeing and taking away.

def survey(aws: Aws, name: str) -> dict:
    """Every part of a site, as it is now. A part of the site's name that is not this tool's stops everything."""
    account, region = account_and_region(aws)
    dist = find_distribution(aws, name)
    cert = find_cert(aws, name, None)
    domain = None
    if cert:
        domain = ((aws("acm", "describe-certificate", "--certificate-arn", cert, "--region", CERT_REGION).get("Certificate") or {}).get("DomainName"))
    logs_bucket, logs_days = logs_bucket_state(aws, name, account)
    return {"account": account, "region": region, "bucket": bucket_state(aws, name, account), "distribution": dist, "cert": cert, "domain": domain,
            "oac": find_oac(aws, name), "function": find_function(aws, name), "policy": find_policy(aws, name),
            "contact": function_there(aws, name), "contact_role": role_there(aws, contact_name(name), name, (LOG_LEAVE, SES_LEAVE, COUNT_LEAVE)),
            "table": table_there(aws, name) != "absent", "publisher": role_there(aws, publisher_name(name), name, (SITE_LEAVE,)),
            "logs_bucket": logs_bucket, "logs_days": logs_days, "logs": logs_delivery(aws, name, account, dist["arn"] if dist else None)}


def show(aws: Aws) -> int:
    found = []
    for one in (aws("cloudfront", "list-distributions").get("DistributionList") or {}).get("Items") or []:
        comment = one.get("Comment") or ""
        if comment.startswith("factory-site "):
            held = (aws("cloudfront", "list-tags-for-resource", "--resource", one["ARN"]).get("Tags") or {}).get("Items") or []
            name = comment[len("factory-site "):]
            if ours(held, name):
                found.append((name, one))
    if not found:
        aws.say("No sites here yet.")
    account = aws.account() if found else None
    for name, one in sorted(found, key=lambda f: f[0]):
        form = aws("lambda", "get-function-configuration", "--function-name", contact_name(name), missing=("ResourceNotFoundException",))
        aliases = ", ".join((one.get("Aliases") or {}).get("Items") or []) or "(no name yet)"
        has = bool((((form or {}).get("Environment") or {}).get("Variables") or {}).get("RECIPIENT"))      # only whether there is one: never who
        try:
            state, days = logs_bucket_state(aws, name, account)
            logging = bool(logs_delivery(aws, name, account, one["ARN"])["deliveries"])
            kept = f", kept about {days} days" if days else ""
            logs = f"  logs: on{kept}" if logging else f"  logs: off (earlier ones kept{kept})" if state != "absent" else "  logs: off"
        except NotOurs:
            logs = "  logs: something of their names is not this tool's (`logs` says what)"
        aws.say(f"{name:<12} {aliases:<44} {one['Id']:<16} {one.get('Status', ''):<11} {'on' if one.get('Enabled') else 'OFF'}"
                + (f"  form: yes, recipient: {'yes' if has else 'no'}" if form else "  form: no") + logs)
    return 0


def delete(aws: Aws, name: str, yes: bool, zone: str | None = None, tries: int = 60) -> int:
    parts = survey(aws, name)
    account = parts["account"]
    bucket = bucket_name(name, account)
    held = [what for what, there in (("distribution", parts["distribution"]), ("certificate", parts["cert"]), ("bucket", parts["bucket"] != "absent"),
                                     ("origin access control", parts["oac"]), ("CloudFront function", parts["function"]), ("response-headers policy", parts["policy"]),
                                     ("form function", parts["contact"]), ("form role", parts["contact_role"]), ("form's table of counters", parts["table"]),
                                     ("publisher role", parts["publisher"]),
                                     ("access-log delivery", parts["logs"]["source"] is not None or parts["logs"]["destination"] is not None or parts["logs"]["deliveries"]),
                                     ("access-log bucket", parts["logs_bucket"] != "absent")) if there]
    logs_bucket = logs_bucket_name(name, account)
    if not held:
        raise Stop(f"There is no site called {name} here. Nothing was removed.")
    if not yes:
        aws.say(f"The site {name} has: {', '.join(held)}. Every part is this tool's own.")
        aws.say(f"`delete {name} --yes` removes them all: its DNS records, the distribution (switched off first, which takes CloudFront some minutes), the bucket and EVERY file in it "
                "(every older copy too), the certificate, the form's function, role and table of counters, the publisher role"
                + (f", the access logs' delivery, and their bucket {logs_bucket} with EVERY log in it (they cannot be read again once it is gone: "
                   f"copy any you want to keep first, with aws s3 cp s3://{logs_bucket}/ . --recursive)" if parts["logs_bucket"] != "absent" else
                   ", and the access logs' delivery" if "access-log delivery" in held else "") + ". Nothing was removed.")
        return 0
    if logs_remove_delivery(aws, name, parts["logs"]):      # first: no new logs from here on
        aws.say("Removed the access logs' delivery.")
    dist = parts["distribution"]
    if dist:
        # Its names first, so nothing points at a distribution that is going: only records that point at it.
        zone_hint = zone
        if zone_hint is None:
            aws.say(f"No --zone was given, so the DNS records for {', '.join(dist['aliases']) or 'the site'} were left: they point at nothing once the distribution is gone. "
                    "Give --zone to have those that point at it removed.")
        else:
            changes = []
            for host in dist["aliases"]:
                for record in records(aws, zone_hint, host):
                    if record.get("Type") in ("A", "AAAA") and alias_points(record) == (dist["domain"] or "").rstrip(".").lower():
                        changes.append({"Action": "DELETE", "ResourceRecordSet": record})
            if changes:
                aws("route53", "change-resource-record-sets", "--hosted-zone-id", zone_hint, "--change-batch", json.dumps({"Comment": "factory-site", "Changes": changes}))
                aws.say(f"Removed the DNS records that pointed at it ({', '.join(dist['aliases'])}).")
        config = aws("cloudfront", "get-distribution-config", "--id", dist["id"])
        if (config.get("DistributionConfig") or {}).get("Enabled"):
            aws("cloudfront", "update-distribution", "--id", dist["id"], "--if-match", config["ETag"], "--distribution-config", json.dumps({**config["DistributionConfig"], "Enabled": False}))
            aws.say(f"Switched the distribution {dist['id']} off. Waiting for CloudFront to finish (it can take a quarter of an hour)…")
        for _ in range(tries):
            now = aws("cloudfront", "get-distribution", "--id", dist["id"])
            if (now.get("Distribution") or {}).get("Status") == "Deployed":
                break
            aws.sleep(30)
        else:
            raise Stop(f"CloudFront has not yet finished switching {dist['id']} off. Run `delete {name} --yes` again later: it carries on from here.")
        aws("cloudfront", "delete-distribution", "--id", dist["id"], "--if-match", now["ETag"])
        aws.say(f"Removed the distribution {dist['id']}.")
    if parts["function"]:
        etag = aws("cloudfront", "describe-function", "--name", thing_name(name)).get("ETag")
        aws("cloudfront", "delete-function", "--name", thing_name(name), "--if-match", etag)
    if parts["policy"]:
        etag = aws("cloudfront", "get-response-headers-policy", "--id", parts["policy"]["id"]).get("ETag")
        aws("cloudfront", "delete-response-headers-policy", "--id", parts["policy"]["id"], "--if-match", etag)
    if parts["oac"]:
        etag = aws("cloudfront", "get-origin-access-control", "--id", parts["oac"]["Id"]).get("ETag")
        aws("cloudfront", "delete-origin-access-control", "--id", parts["oac"]["Id"], "--if-match", etag)
    if parts["cert"]:
        aws("acm", "delete-certificate", "--certificate-arn", parts["cert"], "--region", CERT_REGION)
    for there, one in ((parts["bucket"], bucket), (parts["logs_bucket"], logs_bucket)):
        if there == "absent":
            continue
        owner = ("--expected-bucket-owner", account)
        while True:
            inside = aws("s3api", "list-object-versions", "--bucket", one, *owner, "--max-items", "1000")
            objects = [{"Key": v["Key"], "VersionId": v["VersionId"]} for v in (inside.get("Versions") or []) + (inside.get("DeleteMarkers") or [])]
            if not objects:
                break
            aws("s3api", "delete-objects", "--bucket", one, *owner, "--delete", json.dumps({"Objects": objects, "Quiet": True}))
        aws("s3api", "delete-bucket", "--bucket", one, *owner)
        aws.say(f"Emptied and removed the bucket {one}" + (", and every access log in it." if one == logs_bucket else "."))
    if parts["contact"]:
        fn = contact_name(name)
        if aws("lambda", "get-function-url-config", "--function-name", fn, missing=("ResourceNotFoundException",)) is not None:
            aws("lambda", "delete-function-url-config", "--function-name", fn)      # first: from here on nobody can reach it
        aws("lambda", "delete-function", "--function-name", fn)
    if parts["table"]:
        aws("dynamodb", "delete-table", "--table-name", contact_name(name))      # it holds only counts of the last day or two
    for role, there in ((contact_name(name), parts["contact_role"]), (publisher_name(name), parts["publisher"])):
        if there:
            for leave in there["inline"]:
                aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", leave, missing=("NoSuchEntity",))
            aws("iam", "delete-role", "--role-name", role, missing=("NoSuchEntity",))
    aws.say(f"Removed the site {name}: {', '.join(held)}.")
    aws.say("Left, and how to remove each if you want to:")
    aws.say(f"  the form's log group {log_name(name)}, if it has one (its lines go by themselves after {CONTACT_LOG_DAYS} days): aws logs delete-log-group --log-group-name {log_name(name)}")
    if parts["domain"]:
        aws.say(f"  the SES identity for {parts['domain']}, if the form made one, and its three DKIM records (names ending ._domainkey.{parts['domain']}): other mail from the domain may rely on them. "
                f"To remove it: aws sesv2 delete-email-identity --email-identity {parts['domain']}")
    aws.say("  the CNAME record in the zone that proved the domain for the certificate: harmless, and found in the Route 53 console under a name starting with an underscore.")
    aws.say(f"  GitHub Actions' OpenID Connect provider ({GITHUB_OIDC}), which other roles in the account may trust.")
    return 0


# --plan: nothing is asked of anybody.

class Ran(floor.Ran):
    pass


class Pretend:
    """AWS for --plan: every command a run would send is printed, in order, and answered as an account would answer
    in which nothing of the site is there yet; or, for the commands that work on a site already made (`site`), in
    which the site is there as `create` leaves it, without a form (or, `form`, with one). What only AWS could say is
    written as a stand-in, in capitals."""
    ACCOUNT = "000000000000"

    def __init__(self, say, region: str, domain: str = "your-domain.example", site: bool = False, form: bool = False, name: str = "SITE"):
        self.say, self.region, self.domain, self.site, self.form, self.name, self.n, self.asked = say, region, domain, site, form, name, 0, {}

    def __call__(self, cmd, capture_output=True, text=True, input=None):
        args = list(cmd[1:-2] if cmd[-2:-1] == ["--output"] else cmd[1:])
        what = " ".join(args[:2])
        if what == "configure get":
            return Ran("")
        self.n += 1
        self.asked[what] = self.asked.get(what, 0) + 1
        self.say(f"{self.n:>3}. aws {shlex.join(args)}")
        if what == serverless.CLI_ASK:
            return Ran("aws-cli/" + ".".join(str(n) for n in serverless.CLI_NEEDS))
        name = self.name
        tagged = [{"Key": "project", "Value": "factory"}, {"Key": "factory-site", "Value": name}]
        dist = {"Id": "DISTRIBUTION-ID", "ARN": f"arn:aws:cloudfront::{self.ACCOUNT}:distribution/DISTRIBUTION-ID", "DomainName": "DISTRIBUTION.cloudfront.net"}
        answers = {
            "sts get-caller-identity": self.ACCOUNT,
            "route53 get-hosted-zone": {"HostedZone": {"Name": self.domain + "."}},
            "route53 list-resource-record-sets": {"ResourceRecordSets": []},
            "cloudfront list-origin-access-controls": {}, "cloudfront list-response-headers-policies": {}, "cloudfront list-distributions": {},
            "acm list-certificates": {}, "logs describe-log-groups": {}, "iam list-open-id-connect-providers": {"OpenIDConnectProviderList": [{"Arn": f"arn:aws:iam::{self.ACCOUNT}:oidc-provider/{GITHUB_OIDC}"}]},
            "acm request-certificate": {"CertificateArn": f"arn:aws:acm:{CERT_REGION}:{self.ACCOUNT}:certificate/CERT-ID"},
            "cloudfront create-origin-access-control": {"OriginAccessControl": {"Id": "OAC-ID"}},
            "cloudfront create-function": {"ETag": "ETAG"},
            "cloudfront publish-function": {"FunctionSummary": {"FunctionMetadata": {"FunctionARN": f"arn:aws:cloudfront::{self.ACCOUNT}:function/FUNCTION"}}},
            "cloudfront create-response-headers-policy": {"ResponseHeadersPolicy": {"Id": "POLICY-ID"}},
            "cloudfront create-distribution-with-tags": {"Distribution": dist},
            "iam create-role": {"Role": {"Arn": f"arn:aws:iam::{self.ACCOUNT}:role/ROLE"}},
            "lambda create-function-url-config": {"FunctionUrl": f"https://url-id.lambda-url.{self.region}.on.aws/"},
            "lambda get-function-configuration": {"State": "Active", "LastUpdateStatus": "Successful",
                                                  "Environment": {"Variables": {"ORIGIN_SECRET": "(the secret, not shown)", "SITE_DOMAIN": self.domain}} if self.form else {}},
            "s3api list-objects-v2": {},
            "sesv2 get-account": {"ProductionAccessEnabled": True},
            "sesv2 create-email-identity": {"DkimAttributes": {"Tokens": ["DKIM-ONE", "DKIM-TWO", "DKIM-THREE"]}},
        }
        if self.site:
            answers.update({
                "s3api head-bucket": {}, "s3api get-bucket-tagging": {"TagSet": tagged},
                "cloudfront list-distributions": {"DistributionList": {"Items": [{**dist, "Comment": f"factory-site {name}", "Status": "Deployed", "Enabled": True,
                                                                                   "Aliases": {"Items": [self.domain, "www." + self.domain]}}]}},
                "cloudfront list-tags-for-resource": {"Tags": {"Items": tagged}},
                "cloudfront get-distribution-config": {"ETag": "ETAG", "DistributionConfig": distribution_config(
                    name, self.domain, True, f"{PREFIX}{name}-{self.ACCOUNT}", self.region, "OAC-ID", "CERT-ARN", "FUNCTION-ARN", "POLICY-ID")},
            })
        if self.form:
            answers["lambda get-function"] = {"Configuration": {"PackageType": "Zip"}, "Tags": {"project": "factory", "factory-site": name}}
        answers["logs describe-deliveries"] = {"deliveries": []}
        if "--bucket" in args and args[args.index("--bucket") + 1] == logs_bucket_name(name, self.ACCOUNT) and what in ("s3api head-bucket", "s3api get-bucket-tagging"):
            return Ran(code=254, err="(--plan) 404 Not Found NoSuchBucket")      # the logs' bucket is not there yet, whatever else is
        if what == "acm describe-certificate":           # asked for the record that proves the domain, then issued
            proof = {"Name": f"_PROOF.{self.domain}.", "Type": "CNAME", "Value": "_PROOF.acm-validations.aws."}
            return Ran({"Certificate": {"Status": "PENDING_VALIDATION", "DomainValidationOptions": [{"ResourceRecord": proof}]}} if self.asked[what] == 1 else {"Certificate": {"Status": "ISSUED"}})
        if what == "dynamodb describe-table" and self.asked.get("dynamodb create-table"):
            return Ran({"Table": {"TableStatus": "ACTIVE"}})
        if what == "sesv2 get-email-identity" and self.asked.get("sesv2 create-email-identity"):
            return Ran({"VerifiedForSendingStatus": True})
        if what in answers:
            return Ran(answers[what])
        if args[1].startswith(("describe-", "get-", "list-", "head-")):
            return Ran(code=254, err="(--plan) NotFound NotFoundException NoSuchEntity ResourceNotFoundException NoSuchFunctionExists 404 Not Found NoSuchBucket NoSuchTagSet")
        return Ran({})


def planned(aws: Aws, domain: str = "your-domain.example", site: bool = False, form: bool = False, name: str = "SITE") -> Aws:
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or ""
    if not re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d", region):
        raise Stop("--plan asks AWS nothing, so it cannot ask your profile which region: set AWS_REGION.")
    say = aws.say
    what = ("an account in which the site is there as `create` leaves it" + (", with its form" if form else ", without a form yet")) if site else "an account in which nothing of the site is there yet"
    say(f"REGION {region} (from AWS_REGION). NOTHING IS ASKED OF AWS AND NOTHING IS CHANGED. What a run would send, in order, for {what}. The account is written "
        f"{Pretend.ACCOUNT}, and what only AWS could say in capitals. A real run asks the first questions for real, and stops, changing nothing, at anything "
        "of the site's name that is not this tool's.")
    return Aws(run=Pretend(say, region, domain, site, form, name), say=lambda text: say("     (it would say: " + text.replace("\n", " ") + ")"), sleep=lambda seconds: None)


def read_address(stream=None) -> str:
    """The recipient's address, from standard input: never an argument, so never in the shell's history."""
    stream = stream or sys.stdin
    if stream.isatty():
        print("The address to send the form's messages to (it is not shown again): ", end="", file=sys.stderr, flush=True)
    address = (stream.readline() or "").strip()
    if not address:
        raise Stop("No address was given on standard input. Nothing was changed.")
    if not handler_rules().EMAIL.fullmatch(address) or len(address) > 200:
        raise Stop("That does not look like an email address. Nothing was changed.")      # (and it is not said back)
    return address


def handler_rules():
    spec = importlib.util.spec_from_file_location("contact_handler", ROOT / "hosting" / "contact" / "handler.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None, aws: Aws | None = None, stdin=None) -> int:
    parser = argparse.ArgumentParser(description="The project's static sites on AWS (S3 behind CloudFront) and the interest form's backend: make, publish, list, take away.")
    sub = parser.add_subparsers(dest="what", required=True)
    sub.add_parser("list", help="the sites in this account, and whether each has a form and a recipient (never who)")
    new = sub.add_parser("create", help="make a site (bucket, certificate, distribution, DNS), or carry on making one")
    new.add_argument("name", help="short name for the site: lower-case letters, digits, dashes (org, com)")
    new.add_argument("--domain", required=True, help="the name it answers at, such as openfactoryfloor.org")
    new.add_argument("--zone", required=True, help="the Route 53 hosted zone id that holds the domain")
    new.add_argument("--www", action="store_true", help="answer at www. too, and send it to the bare name")
    new.add_argument("--plan", action="store_true", help="ask AWS nothing and change nothing: print every aws command a first `create` would send")
    up = sub.add_parser("publish", help="put a built site in its bucket, remove what is gone, and refresh CloudFront")
    up.add_argument("name")
    up.add_argument("--from", dest="src", required=True, help="the built site, such as site/out/org")
    up.add_argument("--bucket", default="", help="the site's bucket (with --distribution: nothing else is looked up)")
    up.add_argument("--distribution", default="", help="the site's CloudFront distribution id")
    up.add_argument("--plan", action="store_true", help="ask AWS nothing and change nothing")
    form = sub.add_parser("contact", help="make the interest form's backend for a site already made, and its way through the site at /api/contact")
    form.add_argument("name")
    form.add_argument("--zone", required=True, help="the Route 53 hosted zone id that holds the site's domain: the SES DKIM records are written there")
    form.add_argument("--per-hour", type=int, default=None, help=f"the most emails the form sends in an hour (default {PER_HOUR}, or what it was set to before)")
    form.add_argument("--per-day", type=int, default=None, help=f"the most emails the form sends in a day (default {PER_DAY}, or what it was set to before)")
    form.add_argument("--plan", action="store_true", help="ask AWS nothing and change nothing")
    who = sub.add_parser("recipient", help="set who receives the form's messages: the address is read from standard input")
    who.add_argument("name")
    who.add_argument("--plan", action="store_true", help="ask AWS nothing and change nothing (the address is not shown)")
    pub = sub.add_parser("publisher", help="make the role GitHub Actions takes to publish a site")
    pub.add_argument("name")
    pub.add_argument("--repo", required=True, help="OWNER/REPO whose main branch may publish")
    pub.add_argument("--subject-prefix", default=None, help="the repository's sub_claim_prefix, from `gh api repos/OWNER/REPO/actions/oidc/customization/sub`, "
                     "when GitHub gives it a subject with numeric ids (repo:OWNER@ID/REPO@ID)")
    pub.add_argument("--make-provider", action="store_true", help="add GitHub Actions' OpenID Connect provider to the account if it has none")
    pub.add_argument("--plan", action="store_true", help="ask AWS nothing and change nothing")
    kept = sub.add_parser("logs", help="keep a site's access logs, in a private bucket of their own, for a number of days; or, with --off, stop")
    kept.add_argument("name")
    kept.add_argument("--days", type=int, default=None, help=f"how many days each log is kept before S3 removes it (1 to {LOG_DAYS_MOST}; default {LOG_DAYS}, or what it was set to before)")
    kept.add_argument("--off", action="store_true", help="stop keeping new logs (those already kept stay until they lapse, or until `delete` removes their bucket)")
    kept.add_argument("--plan", action="store_true", help="ask AWS nothing and change nothing")
    gone = sub.add_parser("delete", help="say what a site has; with --yes, remove it all")
    gone.add_argument("name")
    gone.add_argument("--yes", action="store_true", help="remove it, bucket and files and all")
    gone.add_argument("--zone", default="", help="the Route 53 hosted zone id its names are in: the A and AAAA records that point at its distribution are removed")
    args = parser.parse_args(argv)
    aws = aws or Aws()
    try:
        if args.what == "list":
            return show(aws)
        if not NAME.fullmatch(args.name):
            raise Stop("A site's name is lower-case letters, digits and dashes, starting with a letter, at most 20 long (org, com).")
        if getattr(args, "zone", "") and not ZONE.fullmatch(args.zone):
            raise Stop("--zone is a Route 53 hosted zone id, such as Z0123456789ABCDEFGHIJ.")
        if args.what == "create":
            domain = args.domain.lower().rstrip(".")
            if not DOMAIN.fullmatch(domain) or domain.startswith("www."):
                raise Stop("--domain is the bare name, such as openfactoryfloor.org: no https://, no www., nothing after it.")
            if args.plan:
                aws = planned(aws, domain)
            return create(aws, args.name, domain, args.zone, args.www)
        if args.what == "publish":
            if bool(args.bucket) != bool(args.distribution):
                raise Stop("Give --bucket and --distribution together, or neither.")
            if args.bucket and not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", args.bucket):
                raise Stop("--bucket is a bucket's name.")
            if args.distribution and not re.fullmatch(r"[A-Z0-9]{8,20}", args.distribution):
                raise Stop("--distribution is a CloudFront distribution id, such as E1ABCDEF2GHIJK.")
            if args.plan:
                aws = planned(aws, site=True, name=args.name)
            return publish(aws, args.name, pathlib.Path(args.src), args.bucket or None, args.distribution or None)
        if args.what == "contact":
            for value, words in ((args.per_hour, "--per-hour"), (args.per_day, "--per-day")):
                if value is not None and not 1 <= value <= 10000:
                    raise Stop(f"{words} is a whole number from 1 to 10000.")
            if args.plan:
                aws = planned(aws, site=True, name=args.name)
            return contact(aws, args.name, args.zone, plan=args.plan, per_hour=args.per_hour, per_day=args.per_day)
        if args.what == "recipient":
            address = read_address(stdin)
            if args.plan:
                aws, address = planned(aws, site=True, form=True, name=args.name), "(the address, not shown)"
            return recipient(aws, args.name, address)
        if args.what == "publisher":
            if not REPO.fullmatch(args.repo):
                raise Stop("--repo is OWNER/REPO.")
            prefix = subject_prefix(args.repo, args.subject_prefix)
            if args.plan:
                aws = planned(aws, site=True, name=args.name)
            return publisher(aws, args.name, args.repo, args.make_provider, prefix)
        if args.what == "logs":
            if args.off and args.days is not None:
                raise Stop("--off stops the logs; --days says how long they are kept. Give one or the other.")
            if args.days is not None and not 1 <= args.days <= LOG_DAYS_MOST:
                raise Stop(f"--days is a whole number from 1 to {LOG_DAYS_MOST}.")
            if args.plan:
                aws = planned(aws, site=True, name=args.name)
            return logs_off(aws, args.name) if args.off else logs_on(aws, args.name, args.days)
        return delete(aws, args.name, args.yes, args.zone or None)
    except Stop as e:
        print(str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
