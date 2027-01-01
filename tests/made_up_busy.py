"""A made-up busy project behind a made-up GitHub that keeps tags as GitHub does: an answer with an `ETag`, and
"not modified" (304, free) when the tag sent back still matches. For counting what a reading of the floor costs
(tests/test_read_what_changed.py). Nothing here is a real project.

The shape is that of a busy factory: OPEN changes waiting (some passed, some sent back, some waiting for review),
each with a few commits, statuses, test results and comments; a week of merged changes; a release line whose
workflow has run a few times (held, released); a hopper with requests; and the workflow runs of the week."""
import datetime
import io
import json
import re

from factory import review_gate
import made_up_http as httperror

SHOP = "example/shop"
# The made-up project's own "now", fixed, so that no run of the tests depends on the hour or the day it is run at. The
# floor's readings are told it (tests/test_read_what_changed.py, Floor.timed), moved on with the floor's own clock.
NOW = datetime.datetime(2026, 3, 10, 12, 20, tzinfo=datetime.timezone.utc)
BOT = "github-actions[bot]"
RULES = """
spec: factory/0.1
factory: example
building: example/shop
branch: main
intake:
  - station: testing
    uses: checks
    require: [tests]
  - station: qa
    uses: independent-review
    standard: docs/REVIEW_STANDARD.md
lines:
  - id: api
    workflow: deploy.yml
    feeds: [api/**]
    stations:
      - gate:
          unattended: false
hoppers:
  - id: features
    label: feature
bin:
  label: factory-bin
builder:
  go: factory-go
"""


def at(minutes_ago: float) -> str:
    return (NOW - datetime.timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha(n: int, k: int) -> str:
    return ("cafe" + f"{n:06x}{k:04x}").ljust(40, "e")


class Busy:
    """The project's own state, changed by a test (`edit_comment`, `push`), and served by `GitHub` below."""

    def __init__(self, open_changes: int = 12, commits_each: int = 4, merged: int = 6):
        self.prs, self.commits, self.comments, self.statuses, self.checks = {}, {}, {}, {}, {}
        self.may = {}                                    # {login: GitHub's whole answer to what they may do here}: a writer, where not said
        self.pushed = at(300)                            # when anything was last pushed to the repository, on any branch
        self.repo = {"id": 1, "full_name": SHOP, "default_branch": "main", "archived": False, "permissions": {"admin": False, "push": True, "pull": True},
                     "allow_merge_commit": True}
        comment_id = 1000
        for i in range(open_changes + merged):
            n = 100 + i
            opened = at(600 - i * 20)
            shas = [sha(n, k) for k in range(commits_each)]
            head = shas[-1]
            ended = at(500 - i * 20) if i >= open_changes else None
            self.prs[n] = {"number": n, "state": "closed" if ended else "open", "title": f"Change {n}", "created_at": opened, "updated_at": ended or at(30 + i),
                           "merged_at": ended, "closed_at": ended, "draft": False, "labels": [], "html_url": f"https://github.com/{SHOP}/pull/{n}",
                           "user": {"login": "alice", "type": "User", "id": 7}, "merged_by": {"login": "bob", "type": "User", "id": 8} if ended else None,
                           "merge_commit_sha": "f" * 40 if ended else None, "head": {"sha": head, "ref": f"change-{n}"}, "base": {"ref": "main"},
                           "body": "", "mergeable": True, "mergeable_state": "clean", "auto_merge": None}
            self.commits[n] = [{"sha": s, "commit": {"committer": {"date": at(590 - i * 20 - k)}}, "author": {"login": "alice", "type": "User"}} for k, s in enumerate(shas)]
            verdict = "findings" if i % 3 == 1 else "pass"
            comment_id += 1
            record = {"id": comment_id, "created_at": at(100 - i), "updated_at": at(100 - i), "user": {"login": "carol", "type": "User", "id": 9},
                      "author_association": "COLLABORATOR", "html_url": f"https://github.com/{SHOP}/pull/{n}#issuecomment-{comment_id}",
                      "body": f"<!-- independent-review sha={head} verdict={verdict} -->\n\n**In short**\n- Looked at it.\n"}
            comment_id += 1
            chat = {"id": comment_id, "created_at": at(90 - i), "updated_at": at(90 - i), "user": {"login": "dan", "type": "User", "id": 10},
                    "author_association": "COLLABORATOR", "html_url": f"https://github.com/{SHOP}/pull/{n}#issuecomment-{comment_id}", "body": "Thanks."}
            self.comments[n] = [record, chat]
            for s in shas:
                self.checks[s] = [{"id": int(s[4:14], 16), "name": "tests", "status": "completed", "conclusion": "success", "started_at": at(80),
                                   "completed_at": at(79), "check_suite": {"id": int(s[4:14], 16)}, "html_url": f"https://github.com/{SHOP}/runs/1"}]
                self.statuses[s] = []
            state, words = ("failure", f"Review of {head[:7]} has open findings") if verdict == "findings" else ("success", f"Review record for {head[:7]} says pass")
            self.statuses[head] = [{"id": int(head[4:14], 16), "created_at": at(99 - i), "updated_at": at(99 - i), "state": state, "description": words,
                                    "context": review_gate.CONTEXT, "target_url": f"https://github.com/{SHOP}/actions/runs/5", "creator": {"login": BOT, "type": "Bot", "id": 41898282}}]
        self.issues = {n: {"number": n, "title": f"Request {n}", "state": "open", "labels": [{"name": "feature"}], "created_at": at(700), "updated_at": at(700),
                           "user": {"login": "bob", "type": "User", "id": 8}, "author_association": "COLLABORATOR", "body": "words"} for n in range(10, 15)}
        self.runs = []
        for k in range(10):                              # the release workflow: held, then let go by hand, in turn
            self.runs.append({"id": 5000 + k, "run_number": 40 + k, "run_attempt": 1, "status": "completed", "conclusion": "success", "event": "push" if k % 2 == 0 else "workflow_dispatch",
                              "head_branch": "main", "head_sha": sha(9000 + k, 0), "created_at": at(2000 - k * 100), "run_started_at": at(2000 - k * 100),
                              "updated_at": at(1990 - k * 100), "path": ".github/workflows/deploy.yml", "html_url": f"https://github.com/{SHOP}/actions/runs/{5000 + k}",
                              "triggering_actor": {"login": "bob"}, "actor": {"login": "bob"}, "pull_requests": []})
        self.ci = [{"id": 7000 + k, "run_number": k, "run_attempt": 1, "status": "completed", "conclusion": "success", "event": "pull_request", "head_branch": f"change-{100 + k % 12}",
                    "created_at": at(1000 - k * 30), "run_started_at": at(1000 - k * 30), "updated_at": at(995 - k * 30), "path": ".github/workflows/ci.yml",
                    "pull_requests": [{"number": 100 + k % 12}]} for k in range(30)]

    def jobs(self, run: dict) -> dict:
        let_go = run["event"] == "workflow_dispatch"
        jobs = [{"id": run["id"] * 10 + 1, "name": "release / factory-release-gate", "status": "completed", "conclusion": "success", "run_attempt": run["run_attempt"],
                 "completed_at": run["updated_at"], "steps": []}]
        if let_go:
            jobs.append({"id": run["id"] * 10 + 2, "name": "release / factory-release-gate-go (api)", "status": "completed", "conclusion": "success",
                         "run_attempt": run["run_attempt"], "completed_at": run["updated_at"], "steps": []})
        return {"total_count": len(jobs), "jobs": jobs}

    # ── what a test changes ──
    def push(self) -> None:
        """Something pushed to the repository on some other branch: GitHub's answers that carry the repository's own
        fields (a pull request's `base.repo`, the combined status's `repository`) change, and nothing else does."""
        self.pushed = at(-1)

    def where(self) -> dict:
        return {"id": 1, "full_name": SHOP, "pushed_at": self.pushed, "updated_at": self.pushed, "open_issues_count": len(self.prs)}

    def edit_comment(self, number: int, words: str) -> None:
        """A comment edited: its body and its time change, and so does the change's own time, as on GitHub."""
        self.comments[number][1] = {**self.comments[number][1], "body": words, "updated_at": at(-1)}
        self.prs[number] = {**self.prs[number], "updated_at": at(-1)}

    def answer(self, path: str):
        """What GitHub would answer to a read of `path` (under the repository), or None for "not found"."""
        bare, _, query = path.partition("?")
        q = dict(part.split("=", 1) for part in query.split("&") if "=" in part)
        page = int(q.get("page", "1"))
        if bare == "":
            return self.repo
        if bare == "contents/factory.yml":
            return RULES.encode()
        if bare == "pulls":
            state = q.get("state")
            found = [p for p in self.prs.values() if state == "all" or p["state"] == state]
            key = "updated_at" if q.get("sort") == "updated" else "created_at"
            found.sort(key=lambda p: p[key], reverse=True)
            strip = ("merged_by", "mergeable", "mergeable_state")
            return [{**{k: v for k, v in p.items() if k not in strip}, "base": {**p["base"], "repo": self.where()}} for p in found][(page - 1) * 100:page * 100]
        m = re.fullmatch(r"pulls/(\d+)", bare)
        if m:
            pr = self.prs.get(int(m.group(1)))
            return {**pr, "base": {**pr["base"], "repo": self.where()}} if pr else None
        m = re.fullmatch(r"pulls/(\d+)/commits", bare)
        if m:
            return self.commits.get(int(m.group(1)), [])[(page - 1) * 100:page * 100]
        m = re.fullmatch(r"issues/(\d+)/comments", bare)
        if m:
            return self.comments.get(int(m.group(1)), [])[(page - 1) * 100:page * 100]
        m = re.fullmatch(r"issues/comments/(\d+)", bare)
        if m:
            return next((c for cs in self.comments.values() for c in cs if c["id"] == int(m.group(1))), None)
        m = re.fullmatch(r"commits/([0-9a-f]{40})/statuses", bare)
        if m:
            return list(reversed(self.statuses.get(m.group(1), [])))[(page - 1) * 100:page * 100]
        m = re.fullmatch(r"commits/([0-9a-f]{40})/status", bare)
        if m:
            return {"state": "success", "statuses": [], "total_count": 0, "repository": self.where()}
        m = re.fullmatch(r"commits/([0-9a-f]{40})/check-runs", bare)
        if m:
            return {"total_count": len(self.checks.get(m.group(1), [])), "check_runs": self.checks.get(m.group(1), [])}
        if bare == "actions/workflows/deploy.yml/runs":
            return {"total_count": len(self.runs), "workflow_runs": sorted(self.runs, key=lambda r: r["id"], reverse=True)}
        m = re.fullmatch(r"actions/runs/(\d+)/jobs", bare)
        if m:
            run = next((r for r in self.runs + self.ci if r["id"] == int(m.group(1))), None)
            return self.jobs(run) if run else None
        if bare == "actions/runs":
            return {"total_count": len(self.ci), "workflow_runs": sorted(self.ci, key=lambda r: r["id"], reverse=True)[(page - 1) * 100:page * 100]}
        m = re.fullmatch(r"compare/([0-9a-f]{40})\.\.\.([0-9a-f]{40})", bare)
        if m:
            return {"commits": [{"sha": m.group(2), "commit": {"message": "Merge pull request #100 from example/change-100"}}]}
        m = re.fullmatch(r"commits/([0-9a-f]{40})", bare)
        if m:
            return {"sha": m.group(1), "commit": {"message": "Merge pull request #101 from example/change-101"}}
        if bare == "issues":
            if q.get("state") == "closed":
                return []
            return [i for i in self.issues.values() if i["state"] == "open"][(page - 1) * 100:page * 100]
        m = re.fullmatch(r"issues/(\d+)/events", bare)
        if m:
            return []
        m = re.fullmatch(r"collaborators/([^/]+)/permission", bare)
        if m:
            return self.may.get(m.group(1), {"permission": "write"})
        m = re.fullmatch(r"issues/(\d+)", bare)
        if m:
            return self.issues.get(int(m.group(1))) or self.prs.get(int(m.group(1)))
        return None


class Answer:
    def __init__(self, body, headers):
        self.body, self.headers = body, headers

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class GitHub:
    """The made-up GitHub's wire: tags as GitHub keeps them (one for each answer's bytes), "not modified" for a tag
    that still matches, and a count of what was charged (`paid`), free (`free`) and of every path asked (`asked`)."""

    def __init__(self, busy: Busy):
        self.busy, self.paid, self.free, self.asked, self.unknown, self.wrote = busy, 0, 0, [], [], []
        self.refuse = {}                                 # {(method, path): the code GitHub refuses that write with}

    def __call__(self, req, timeout=None):
        path = req.full_url.split(f"/repos/{SHOP}", 1)[1].lstrip("/")
        self.asked.append(path)
        limits = {"x-ratelimit-limit": "5000", "x-ratelimit-remaining": "4000", "x-ratelimit-reset": str(int(NOW.timestamp()) + 3600)}
        if req.get_method() != "GET":
            self.wrote.append((req.get_method(), path, json.loads(req.data) if req.data else None))
            if (req.get_method(), path) in self.refuse:
                raise httperror.HTTPError(req.full_url, self.refuse[(req.get_method(), path)], "Refused", limits, io.BytesIO(b""))
            return Answer(b"{}", limits)
        found = self.busy.answer(path)
        if found is None:
            self.unknown.append(path)
            self.paid += 1
            raise httperror.HTTPError(req.full_url, 404, "Not Found", limits, io.BytesIO(b""))
        body = found if isinstance(found, bytes) else json.dumps(found, sort_keys=True).encode()
        tag = 'W/"%x"' % (hash(body) & 0xFFFFFFFF)
        if req.get_header("If-none-match") == tag:
            self.free += 1
            raise httperror.HTTPError(req.full_url, 304, "Not Modified", {**limits, "ETag": tag}, io.BytesIO(b""))
        self.paid += 1
        return Answer(body, {**limits, "ETag": tag})

    def counted(self):
        """(charged, free) since the last call, and start counting again."""
        said = (self.paid, self.free)
        self.paid = self.free = 0
        return said
