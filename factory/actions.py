"""Everything a floor's web page can do, on one list (tests/test_actions.py holds the page and the server to it).

The aim: whatever a person can do on the page, their own agent can do too, except what is a person's alone. Today
this is a list and nothing more. Nothing that runs reads it, no agent can reach a hosted floor with it, and it
changes nothing on any floor. An agent's way in, when there is one, is made from it.

WHAT IS COVERED: every address the floor's own server answers (app.py), and the one address that a function beside a
hosted floor answers in its place (github_events.py). An account service's own addresses are not here.

Each action is one address, and of one kind:
  open    answers anybody, with no sign-in and no key
  github  GitHub's own messages, each proved by its signature: nobody else's, no person's and no agent's
  look    changes nothing
  ask     asks for work, or takes back what the person asked for
  decide  changes what becomes of somebody's change
  person  a person's alone, on the page or on GitHub: no agent route, and `why` says why, from PERSONS below

`agent` is the name an agent will call it by. A new button on the page needs one, or needs to be a person's: with
neither, the tests fail. In an address, OWNER/REPO is the project, N a number and NAME a file's name."""
from __future__ import annotations

from typing import NamedTuple

OPEN, GITHUB, LOOK, ASK, DECIDE, PERSON = KINDS = ("open", "github", "look", "ask", "decide", "person")

# Why something is a person's. The test holds this list to the word, so that a new reason is seen in review.
IDENTITY = "Only the person can say who they are, on GitHub."
THEIR_CODE = "It ends a sign-in that the person began with a code."
THEIR_BROWSER = "It ends the person's own sign-in, in their own browser. An agent has none."
HELD = "The release is held so that a person decides."
OTHERS_WORDS = "The request may be somebody else's words, and starting it gives them to an AI builder."
ASKED_FOR = "A person merges what the Request page or an agent asked for."
RISKY = "The project's rules call the change risky."
OUTSIDER = "The change's author cannot write to the project."
PERSONS = (IDENTITY, THEIR_CODE, THEIR_BROWSER, HELD, OTHERS_WORDS, ASKED_FOR, RISKY, OUTSIDER)


class Action(NamedTuple):
    kind: str
    method: str
    address: str
    does: str
    agent: str | None = None          # what an agent will call it by
    why: str | None = None            # a person's alone: why
    unless: tuple[str, ...] = ()      # an agent may, except in these cases, which are a person's


P = "/api/v1/projects/OWNER/REPO/"

ACTIONS = (
    # The page itself, and its files.
    Action(OPEN, "GET", "/", "The page."),
    Action(OPEN, "GET", "/index.html", "The page."),
    Action(OPEN, "GET", "/page/NAME", "A script or a style of the page's."),
    Action(OPEN, "GET", "/fonts/NAME", "A font of the page's."),
    Action(OPEN, "GET", "/healthz", "Whether the server is up."),
    Action(OPEN, "GET", "/api/v1/me", "Who is asking. Signed out, only how to sign in.", agent="who_am_i"),

    # GitHub's messages that something happened. Answered by a function beside a hosted floor's (github_events.py).
    Action(GITHUB, "POST", "/api/v1/github/events", "GitHub says that something happened."),

    # Signing in and out.
    Action(PERSON, "GET", "/signin/start", "Go to GitHub to sign in.", why=IDENTITY),
    Action(PERSON, "GET", "/signin/callback", "Come back from GitHub.", why=IDENTITY),
    Action(PERSON, "GET", "/signin/auto", "Begin signing in by itself, on a first visit.", why=IDENTITY),
    Action(PERSON, "POST", "/api/v1/sign-in", "Begin signing in with a code.", why=IDENTITY),
    Action(PERSON, "POST", "/api/v1/sign-in/check", "Has the code been typed in yet?", why=THEIR_CODE),
    Action(PERSON, "POST", "/api/v1/sign-out", "Sign out.", why=THEIR_BROWSER),

    # Looking.
    Action(LOOK, "GET", "/api/v1/projects", "List the projects.", agent="list_projects"),
    Action(LOOK, "GET", "/api/v1/repositories", "List the repositories the person can reach, set up or not.", agent="list_repositories"),
    Action(LOOK, "GET", "/api/v1/role", "The person's role in one organisation.", agent="my_role"),
    Action(LOOK, "GET", P + "describe", "How the factory is laid out.", agent="describe"),
    Action(LOOK, "GET", P + "state", "Where every change stands now.", agent="state"),
    Action(LOOK, "GET", P + "version", "Has anything changed since the last look?", agent="version"),
    Action(LOOK, "GET", P + "history", "What happened, in order.", agent="history"),
    Action(LOOK, "GET", P + "access", "What the person may do here.", agent="access"),
    Action(LOOK, "GET", P + "cost", "What the factory cost.", agent="cost"),
    Action(LOOK, "GET", P + "my-requests", "The person's own requests, and where each stands.", agent="my_requests"),
    Action(LOOK, "GET", P + "my-requests/N/talk", "The conversation about one of them.", agent="read_talk"),
    Action(LOOK, "GET", P + "changes/N/pictures", "The pictures of one version of a change, before and after.", agent="change_pictures"),
    Action(LOOK, "GET", P + "my-requests/N/pictures", "The pictures of what was built for one of them.", agent="pictures"),

    # Asking for work.
    Action(ASK, "POST", P + "my-requests", "Send a request.", agent="ask"),
    Action(ASK, "POST", P + "my-requests/N/talk", "Say something about one's own request.", agent="talk"),
    Action(ASK, "POST", P + "my-requests/N/go", "Go ahead with the version agreed in the conversation.", agent="go"),
    Action(ASK, "POST", P + "my-requests/N/cancel", "Cancel one's own request.", agent="cancel"),
    Action(ASK, "POST", P + "my-requests/N/send-back", "Send back what was built for one's own request.", agent="send_mine_back"),

    # Deciding.
    Action(DECIDE, "POST", P + "merge", "Merge a change that is ready.", agent="merge", unless=(RISKY, ASKED_FOR, OUTSIDER)),
    Action(DECIDE, "POST", P + "send-back", "Send a change back, with a reason.", agent="send_back"),
    Action(DECIDE, "POST", P + "bin", "Reject a change, with a reason.", agent="reject"),
    Action(DECIDE, "POST", P + "unbin", "Take something out of the bin.", agent="take_out_of_bin",
           unless=(RISKY, ASKED_FOR, OUTSIDER, OTHERS_WORDS)),      # (a change can be merged again, a request can be built: the cases of both)
    Action(PERSON, "POST", P + "my-requests/N/accept", "Merge what was built for one's own request.", why=ASKED_FOR),
    Action(PERSON, "POST", P + "go-ahead", "Give a waiting request the go-ahead.", why=OTHERS_WORDS),
    Action(PERSON, "POST", P + "release", "Release what is held.", why=HELD),

    # The request door (intake.py): other programs, with a key of their own, on a server on one's own machine only.
    Action(ASK, "POST", P + "requests", "File a request by a door key.", agent="file_request"),
    Action(LOOK, "GET", P + "requests/N", "Where a request filed by that key stands.", agent="filed_request"),
    Action(ASK, "POST", P + "requests/N/cancel", "Cancel a request filed by that key.", agent="cancel_filed_request"),
)
