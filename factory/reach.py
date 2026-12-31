"""The projects GitHub says a signed-in person can reach where the floor's GitHub App is installed: a HINT for the door,
and the list of what a person can reach, set up or not, for the organisation and project pickers.

LOADED IN app.build ALONE, in two places and for two uses (tests/test_reach.py says so):
  - FOR THE DOOR, by a listed floor alone (FACTORY_PROJECTS=store): handed to the floor's door (app.Floors._reach).
  - FOR THE LISTING (from 0.144.0, on Edd's word of 30 Dec 2026), by any floor that signs people in: handed to the
    repositories route alone (app.Floors.available, GET /api/v1/repositories), which only shows. On a floor given a
    fixed list the door is exactly as it was, and asks this nothing. On a listed floor the door's own ask may also be
    started by the listing: the same ask the projects page starts, which can only narrow what the door holds.
A floor that signs nobody in never loads it. A floor
given a fixed list of projects asks GitHub about every one of them for each person (app.Floors._ask_all). A floor whose projects are
records in the store (served.Listed) cannot do that: the store finds a record only by its name, so there is no list
to walk. This gives such a floor the names to ask about: the repositories GitHub says this person may reach through
the app's installations, asked with the person's own access.

    GET /user/installations                                    paged, 100 at a time
    GET /user/installations/{installation_id}/repositories     for each installation, paged, 100 at a time

GitHub answers both only for a GitHub App's user token, and names only installations of that app, and repositories
in them on which the person has explicit read, write or admin permission.

ONLY A HINT. What this finds never lets anybody in to anything. The later wiring still asks GitHub, project by
project and with the person's own access, exactly as the door does today; and what the floor serves can still only
withhold (served.py). A repository missing from here is only not asked about.

NEVER A GUESS. When GitHub cannot be asked, refuses, answers with something that cannot be read, the hourly
allowance is nearly used, or the answer takes longer than MOST_SECONDS in all, this raises Unknown: never a part of
the list as if it were the whole, and never an empty one (an empty list would later sign the person out). When a cap
below is reached the answer says so (`more`).

A BOUNDED WAIT. One call of `reachable` asks at most MOST_REQUESTS questions, and each may be sent up to three times
(kept.KeptHub) with a timeout of a minute: unbounded, that is hours. So the call has a budget of its own,
MOST_SECONDS from its start: every question is sent with at most what is left of it as its timeout, no question is
sent and no pause before sending one again is begun once it is spent, and a call that runs past it is Unknown.
(A socket's timeout is for each wait on it, not for the whole answer: an answer that keeps trickling in can still
take a little longer. GitHub's own do not.)

ASKED CONDITIONALLY. The person's hub is a kept.KeptHub asking under /user instead of under one project (UserHub),
with everything else KeptHub does: an unchanged page is answered "not modified", which does not count against the
allowance; nothing new is asked when the allowance is nearly used; the token is sent to GitHub and nowhere else.

ONE PERSON'S OWN KEPT ANSWERS. What a UserHub keeps is one person's list, under names with nothing of the person in
them. Handed another person's kept answers, a hub would send their tags with its own token, and a "not modified"
would hand it the other person's list. So a UserHub takes no store from outside: it always makes its own, in memory,
never on disk, and it lasts as long as the hub.
"""
from __future__ import annotations

import collections
import re
import http.client
import time
import urllib.error
import urllib.request

from . import kept, review_gate, served

PER_PAGE = 100                   # GitHub's largest page for both questions
INSTALLATION_PAGES = 5           # pages of installations asked at most (500 installations)
REPOSITORY_PAGES = 30            # pages of repositories asked at most for one installation (3,000 repositories)
MOST = 3000                      # candidates found at most
MOST_REQUESTS = 100              # requests to GitHub at most for one call of `reachable`, whatever the shapes
MOST_SECONDS = 15                # the longest one call of `reachable` may take, in all (above: A BOUNDED WAIT)

Candidate = collections.namedtuple("Candidate", "name repo public pushed", defaults=(None,))
Candidate.__doc__ = """A repository GitHub says the person can reach: `name` OWNER/REPO exactly as GitHub gives it,
`repo` GitHub's number for it, `public` whether GitHub says it is public (served.public, the one rule); `pushed`
(0.144.0), when it was last pushed to as GitHub says in the same answer (`pushed_at`, else `updated_at`), or None:
for showing alone, never in the door's digest of the list."""

WHEN = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")       # GitHub's own form of a time

Reach = collections.namedtuple("Reach", "candidates more accounts installations", defaults=((), ()))
Reach.__doc__ = """What `reachable` found: `candidates`, in GitHub's order, each repository once; `more` True when a
cap was reached, so there may be repositories it did not ask about; `accounts` (0.144.0), the login of each account
the app is installed on that GitHub lists for this person (not suspended), in GitHub's order, each once: only for
showing (the organisation picker, and whether the app is on the person's own account), never for letting in."""

Installation = collections.namedtuple("Installation", "account selected settings count number", defaults=(None,))
Installation.__doc__ = """(0.145.1) One installation of the app GitHub lists for this person, for showing why a list holds what it
does: `account` its login (or None), `selected` True when it was given selected repositories only (GitHub's
`repository_selection` "selected"), `settings` its own settings page on GitHub (`html_url`, held to GITHUB_SETTINGS; or
None), `count` how many of the candidates came from it, `number` the account's own GitHub number (or None): what an
account is known by, since a name can be given up and taken by somebody else. Reach.installations holds one for each, in GitHub's order."""
# An installation's own settings page, as GitHub gives it: a person's, or an organisation's. Nothing else is shown as one.
GITHUB_SETTINGS = re.compile(r"https://github\.com/(?:settings|organizations/[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/settings)/installations/[1-9][0-9]{0,15}")

ACCOUNT = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}")      # an account's login, as the first half of served.PROJECT


class Unknown(Exception):
    """Which projects the person can reach could not be known just now. The message is safe to show. `code` is
    GitHub's status when it answered with one (401: it did not accept the token), else None; the exception it came
    from is its __cause__, as the door reads a project's (app.Floors._let_in)."""

    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


REFUSED_TOKEN = "GitHub did not accept the sign-in it was asked with, so which projects are open to you could not be asked."
UNREACHED = "GitHub could not be reached to ask which projects are open to you. Try again shortly."
UNREADABLE = "GitHub's answer about which projects are open to you could not be read. Try again shortly."
TOO_LONG = "GitHub took too long to say which projects are open to you. Try again shortly."


class OutOfTime(Exception):
    """One call of `reachable` has used its budget (MOST_SECONDS): nothing more is sent."""


def _refused(code: int) -> str:
    return f"GitHub would not say which projects are open to you just now (it answered {code}). Try again shortly."


class UserHub(kept.KeptHub):
    """A kept.KeptHub for one signed-in person that asks under GitHub's /user, not under a project. It only reads.
    `opener` is the person's own (in the app: app.Renewing around kept.Keepalive, so a refused token is renewed
    once and asked again, as for their projects). It keeps its answers in a store of its own, in memory alone, and
    takes none from outside (above: ONE PERSON'S OWN KEPT ANSWERS)."""

    def __init__(self, token: str, *, opener=urllib.request.urlopen, sleep=time.sleep, clock=time.monotonic):
        super().__init__("", token, kept.Store(), opener=self._within(opener), sleep=self._pause(sleep))
        if self.store.path is not None:                  # (kept.Store() with no path is memory alone; never a file)
            raise RuntimeError("A UserHub's kept answers are kept in memory alone.")
        self.clock, self.deadline = clock, None          # deadline: by `clock`, when the call of `reachable` under way must end (None: none under way)

    def _left(self) -> float | None:
        """What is left of the budget of the call under way, or None when there is none. OutOfTime when it is spent."""
        if self.deadline is None:
            return None
        left = self.deadline - self.clock()
        if left <= 0:
            raise OutOfTime(TOO_LONG)
        return left

    def _within(self, opener):
        def opened(req, timeout=60):
            left = self._left()
            return opener(req, timeout=timeout if left is None else min(timeout, left))
        return opened

    def _pause(self, sleep):
        def paused(seconds):
            left = self._left()
            if left is not None and seconds >= left:
                raise OutOfTime(TOO_LONG)                # a pause that would end past the budget is not begun
            sleep(seconds)
        return paused

    def _url(self, path: str) -> str:
        return f"{review_gate.API}/{path}"

    def _request(self, method: str, path: str, body: dict | None = None, accept: str = "application/vnd.github+json") -> bytes:
        if method != "GET":
            raise ValueError("This hub only reads.")
        return super()._request(method, path, body, accept)


def _candidate(item) -> Candidate | None:
    """The Candidate one repository in GitHub's answer makes, or None when anything about it is not as it should be."""
    if not isinstance(item, dict):
        return None
    name, number, private = item.get("full_name"), item.get("id"), item.get("private")
    if not isinstance(name, str) or not served.PROJECT.fullmatch(name):
        return None
    if not served._number(number):                       # a whole number above 0; not True, not 1.0  # noqa: SLF001
        return None
    if type(private) is not bool or ("visibility" in item and not isinstance(item["visibility"], str)):
        return None
    pushed = next((item[k] for k in ("pushed_at", "updated_at") if isinstance(item.get(k), str) and WHEN.fullmatch(item[k])), None)
    return Candidate(name, number, served.public(item), pushed)


def _installation(item) -> int | None:
    """An installation's number, or None for one that is malformed or suspended (nothing in it can be read)."""
    if not isinstance(item, dict) or not served._number(item.get("id")):      # noqa: SLF001
        return None
    return None if item.get("suspended_at") else item["id"]


def _account(item) -> str | None:
    """The login of the account an installation (already found good by `_installation`) is on, or None."""
    account = item.get("account")
    login = account.get("login") if isinstance(account, dict) else None
    return login if isinstance(login, str) and ACCOUNT.fullmatch(login) else None


def _account_number(item) -> int | None:
    """GitHub's number for that same account, or None."""
    account = item.get("account")
    found = account.get("id") if isinstance(account, dict) else None
    return found if served._number(found) else None      # noqa: SLF001


def reachable(hub) -> Reach:
    """The repositories GitHub says the person whose token `hub` holds (a UserHub) can reach through the app's
    installations. Unknown when GitHub cannot be asked, refuses, cannot be read, the allowance is nearly used, or
    the call takes longer than MOST_SECONDS (a UserHub's budget, above)."""
    asked = [0]

    def page(path: str, field: str) -> list:
        asked[0] += 1
        try:
            if getattr(hub, "deadline", None) is not None:
                hub._left()                              # nothing more is sent once the budget is spent
            said = hub.get(path)
        except OutOfTime as e:
            raise Unknown(TOO_LONG) from e
        except kept.LowAllowance as e:
            raise Unknown(str(e)) from e
        except urllib.error.HTTPError as e:
            e.close()                                    # its code is all that is read: nothing is left open
            raise Unknown(REFUSED_TOKEN if e.code == 401 else _refused(e.code), e.code) from e
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
            raise Unknown(UNREACHED) from e
        except ValueError as e:                          # not JSON, or not text
            raise Unknown(UNREADABLE) from e
        if not isinstance(said, dict) or not isinstance(said.get(field), list):
            raise Unknown(UNREADABLE)                    # (`total_count` is never read: the list is what counts)
        return said[field]
    page.asked = asked

    if isinstance(hub, UserHub):                         # (a hub of the caller's own has no budget to keep: the tests' alone)
        hub.deadline = hub.clock() + MOST_SECONDS
    try:
        return _reachable(page)
    finally:
        if isinstance(hub, UserHub):
            hub.deadline = None


def _reachable(page) -> Reach:
    """`reachable`, asking each page through `page`."""
    asked = page.asked
    more = False
    installations: list[int] = []
    accounts: list[str] = []
    seats: dict[int, list] = {}                          # installation -> [account, selected, settings, count, number] (Installation)
    for number in range(1, INSTALLATION_PAGES + 1):
        items = page(f"user/installations?per_page={PER_PAGE}&page={number}", "installations")
        for item in items:
            found = _installation(item)
            if found is not None and found not in installations:
                installations.append(found)
                login = _account(item)
                if login is not None and login.lower() not in {one.lower() for one in accounts}:
                    accounts.append(login)
                settings = item.get("html_url")
                seats[found] = [login, item.get("repository_selection") == "selected",
                                settings if isinstance(settings, str) and GITHUB_SETTINGS.fullmatch(settings) else None, 0, _account_number(item)]
        if len(items) < PER_PAGE:
            break
    else:
        more = True                                      # every page asked was full: there may be more

    candidates: list[Candidate] = []
    numbers, names = set(), set()
    for installation in installations:
        for number in range(1, REPOSITORY_PAGES + 1):
            if asked[0] >= MOST_REQUESTS or len(candidates) >= MOST:
                return Reach(tuple(candidates), True, tuple(accounts), _seated(seats))
            items = page(f"user/installations/{installation}/repositories?per_page={PER_PAGE}&page={number}", "repositories")
            for item in items:
                found = _candidate(item)
                if found is None or found.repo in numbers or found.name.lower() in names:
                    continue
                if len(candidates) >= MOST:
                    return Reach(tuple(candidates), True, tuple(accounts), _seated(seats))
                candidates.append(found)
                seats[installation][3] += 1
                numbers.add(found.repo)
                names.add(found.name.lower())
            if len(items) < PER_PAGE:
                break
        else:
            more = True
    return Reach(tuple(candidates), more, tuple(accounts), _seated(seats))


def _seated(seats: dict) -> tuple:
    return tuple(Installation(*one) for one in seats.values())


def served_entry(one, serving):
    """The entry (served.Entry) under which the floor serves this candidate, or None: an entry for the name, GitHub's
    number the entry's (a repository renamed away is not its successor), and a visibility the entry lets be shown, as
    GitHub said in the list (`serving`: served.Fixed or served.Listed). Pure but for `serving.has`, which is asked once;
    its served.Unavailable is passed on, never taken as "not served". Only a hint, as the candidate is: the door holds
    the same rules once more to GitHub's own description of the repository (app.Floors._let_in)."""
    if type(one) is not Candidate:
        raise TypeError("A candidate is a reach.Candidate.")
    found = serving.has(one.name)
    return found if served.serves_as(found, one.repo, one.public) else None
