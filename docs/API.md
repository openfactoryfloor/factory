# The Open Factory Floor API

How a factory describes itself, its state and its history, as plain data. [The app](APP.md) is built on it and on nothing else, and so can anything else be: a script, an agent, another page.

Version 1, served by `.venv/bin/python -m factory.app` on your own machine, from inside your copy of Open Factory Floor ([the app](APP.md) says how) (`http://127.0.0.1:8787` unless you say otherwise). Every answer is JSON. It only reads, unless the server was started to allow deciding ([Deciding](#deciding)): then it has five requests that write. With `--intake` it also has [the request door](REQUESTS.md), one route by which another program files a request with a key of its own.

## The three questions

| Question | Request | Answered from |
|---|---|---|
| What are you? | `GET /api/v1/projects/OWNER/REPO/describe` | The factory file alone. The same until the file changes |
| What are you doing now? | `GET /api/v1/projects/OWNER/REPO/state` | GitHub, as the [status report](STATUS.md) reads it. Kept for five minutes; `?fresh=1` reads again, paying only for what changed ([how](APP.md#githubs-hourly-allowance)) |
| What has happened? | `GET /api/v1/projects/OWNER/REPO/history` | The [event record](EVENTS.md) of the same reading, as steps a picture can replay |
| What did it cost? | `GET /api/v1/projects/OWNER/REPO/cost` | GitHub, as the [cost report](COST.md) reads it. Worked out only for this request, one at a time, and kept for an hour ([Cost](#cost)) |

And two about the server itself:

| | Request |
|---|---|
| Who is asking, and what may they do? | `GET /api/v1/me` |
| Which projects do you answer for? | `GET /api/v1/projects` |
| What may I do on this project? | `GET /api/v1/projects/OWNER/REPO/access` |

And one that opens a project: `GET /api/v1/projects/OWNER/REPO/open` gives `me`, `describe`, `access`, `state` and `history` in one answer, each as its own address gives it. `state` and `history` are `null` while there is no reading yet.

## Describe

The factory's shape. `version` is 1; a reader should check it before drawing anything.

| Key | What it is |
|---|---|
| `project`, `factory`, `branch` | Which repository, the name of the group it belongs to, and the branch it releases from |
| `merge` | How the app merges a change for a person, when the factory file says: `commit`, `squash` or `rebase`. Null when it does not say |
| `front_door` | The intake stations in order. Each has `id` and `kind`: `checks` (with `requires`, the check names), `review` (with `standard`, `automatic_reviewer`, `automatic_passes`, `judged_by_the_repository`) or `other` |
| `risk_areas` | Each named area of risk and why it matters |
| `lines` | Each release line: `id`, `feeds`, `workflow`, `watch`, `has_gate`, `unattended`, and `stations` in order. A station is `{id, kind: station}` or `{id: gate, kind: gate, gate}` |
| a `gate` | `unattended` (may it release without a person), `holds_when` (each rule: `when`, plain `text`, and `paths` or `kind`), `always_holds_when` (what holds whatever the settings say), `not_in_release` |
| `hoppers` | Each [hopper](HOPPERS.md): `id`, `label`, `pick_up` (`person` or `agent`), `takes_leftovers` |
| `bin`, `builder` | The bin's settings and the builder's, or null |
| `lines_error`, `hoppers_error` | When that part of the factory file cannot be used: why, in Open Factory Floor's own words. The rest is still described |
| `told_when_a_person_is_needed` | The accounts named for a hold |
| `intake` | `on` when the server was started with `--intake` and takes requests through [the request door](REQUESTS.md), else `off`. Nothing about keys |

The same answer on its own: `.venv/bin/python -m factory.describe`, from the same copy.

## State

Everything the status report says, as data (`.venv/bin/python -m factory.status --json` gives the same), plus `stands`: the words for each place an open change can stand, in order.

| Key | What it is |
|---|---|
| `as_of`, `days` | When it was read, and how far back "lately" goes |
| `open` | Each open change: `number`, `title`, `url`, `stands`, `waited`, `tests`, `tests_failed`, `sent_back`, `by`, `in_short` (the review's summary), `draft`, `item` (the request the builder built it for), `clashes` (`true`: it has passed but clashes with what was merged since, so GitHub cannot merge it; `false`: GitHub can; `null`: not at the merge point, or GitHub has not worked it out), `merging` (from 0.160.27: merged from this floor, and not read from GitHub since), `merge_failed` (pressed here, and GitHub still has it open), `in_bin` (from 0.160.43: a person put it in the bin, where it stays open and waits for nobody's review or merge), `bin_unsure` (from 0.160.48: sent to the bin from here, but GitHub's answer was lost, and it has not been read since) |
| `accepted`, `closed`, `summary` | What merged or closed lately, and the counts |
| `numbers` | From 0.132.0, per merged change over the reading's days: `merged`, then `minutes`, `model_calls`, `send_backs`, `undone` and `builder_alone`, each with `value` (a number) or `value: null` and `why` (the report's own words, "not recorded here" and the reason). See [the numbers](STATUS.md#the-numbers) |
| `lines` | For each line that names its workflow: `now`, `last_released`, `recent`, `stopped_by`, and counts. `now.what` is `held`, `releasing` (from 0.160.26: started by hand, here or on GitHub, and not finished; `url` is its run once GitHub lists it), `released`, `undone`, `failed` or `stopped`; a `held` with `tried` (`when`, `ago`, `url`) has had a run fail since. Null when the releases could not be read |
| `hoppers` | What waits in each hopper, what is in the bin and why, and how long requests take. Each waiting request says whether work on it may start by itself (`start`, `why`), and `builder.next` names the one the builder would take. On a hosted server, somebody who may only read the project is not given those three for a hopper an agent may start from: GitHub tells them only to people who may write, and the reading may be a writer's |
| `github` | What this reading cost: `last_reading` (`asked`, `free`, `paid`) and `allowance` (`limit`, `remaining`, `resets`) as GitHub gave it when this reading of this project ended (it is kept with the reading and handed out again with it, so it is as old as `as_of`, and is not what is left now), or null when not known. A reading somebody else made, handed to you on a hosted server, has no `github` |

## Who is looking

`/projects` lists the projects: `{"projects": [{"id": "OWNER/REPO"}, …]}`. On a server people sign in to, it lists **only the projects the person asking is let in to**, each with what they may do there: `standing` (`admin`, `write` or `read`), `archived`, and `may` (as in `/access`, below). It is never empty on a guess. When GitHub says no to the person on every project, their sign-in is ended: this request, or the one about their last project, answers 401 with `sign_in: true`, `ended: "no_access"` and `error` in words, the session cookie is cleared, and their tokens are forgotten. When none can be listed because GitHub could not be asked about some, it answers 503 with `error` in words, and nobody is signed out. Every other request about a project they are not let in to answers 404 with the same body as a project the server has never heard of.

On a floor that serves the [projects kept as records in its store](SERVERLESS.md#serving-the-records-factory_projectsstore) (`FACTORY_PROJECTS=store`), `/projects` answers a page at a time, in GitHub's own order, and always carries `more`: `true` when there is a next page, and then `next` as well. `GET /api/v1/projects?after=NEXT`, with a `next` exactly as it was given, answers the page that begins there, in the same shape. A page may hold fewer projects than the floor shows at most (50), or none, and still say `more`: ask for the next. `after` that is not a `next` of this person's list is answered 400 with `error`; one from a list that has changed since (GitHub's list of the repositories they can reach was asked again and differs) is answered 409 with `error` and `restart: true`, and the list is asked for again from the start. Asked for without `after`, the first page. Every project the person is let in to can be opened by its name, whether or not a page holding it has been asked for. A project is answered under its record's own name, whatever capitals it was asked for in. A sign-in ended there because none of the projects the person can reach is served (or GitHub lets them in to none of those that are) carries `ended: "not_served"` in place of `"no_access"`. A floor given its projects answers `/projects` as above, without `more` or `next`, whatever `after` says.

`/me` says who is asking: `login` and `name` as GitHub gives them, `where` (`local`), and `may` (what they may do through this API: `look`, and `decide` when the server allows it and GitHub lets them write). On your own machine you are whoever the GitHub access belongs to (`gh auth login`, or the token given); GitHub is asked once, and again after five minutes if it would not say.

`/projects/OWNER/REPO/access` says what GitHub lets that person do on the project: `standing` is `admin`, `write`, `read` or `none`, from the repository's own permissions. `could_decide` is true for `admin` and `write` on a project that is not archived. `archived` says whether it is: then nobody can change it, `could_decide` is false whatever the standing, and `may` never carries `decide`. `by_hand` (from 0.160.25, only where it is true) says that the project was put on this floor by hand, so an account service does not have it yet (its record has no ending). `merge_kind` is how a merge from here would be made, in GitHub's word (`merge`, `squash` or `rebase`): the kind the factory file asks for with `merge:`, or, when it asks for none, a merge commit where the project allows one and otherwise the kind it does allow. `may` carries `decide` only when the server was started to allow it; otherwise this says what to expect. When the app acts, it acts as the person, so GitHub enforces the standing itself and its record names them; `could_decide` is a courtesy, not the lock.

On a server whose copies [share a store](SERVERLESS.md), `state` also carries `serial`: the number the store gave the reading as it was begun. A later reading has a larger one, whichever copy made it and whatever its clock said.

**On a server that leaves its readings to be done later** (a floor [on AWS Lambda](SERVERLESS.md#what-is-left-to-be-done-later)), `state` and `history` never wait for a reading of GitHub. Where there is an older reading it is given at once with `reading: true`, as on any server. Where there is none at all (a floor nobody has opened before) the answer is 503 with `error` in words and `reading: true`: a reading is being made, and asking again shortly will have it. "Refresh" (`state?fresh=1`) answers the same two ways, and `cost` answers `working: true` at once.

Either answer that says `reading: true` may also carry `progress`, once a run is at work on the reading: `{"stage": "changes", "done": 12, "total": 31, "age": 3, "stale_after": 40}`. `stage` is `changes` (with how many of how many have been read), `lines` or `hoppers`; `age` is how many seconds ago that was written, and past `stale_after` it is no longer said, since whoever was writing it has stopped. It is something to show while waiting and nothing else: there is no `progress` on a server that reads inside its requests, and none until the run has begun ([what it is and what it costs](SERVERLESS.md#what-is-left-to-be-done-later)).

## Deciding

Off unless the server was started to allow it (`--decide`); `access.deciding` says which, and `access.may` then carries `decide` for someone GitHub lets write to a project that is not archived.

| | Request | Body |
|---|---|---|
| Release what a line's gate is holding | `POST /api/v1/projects/OWNER/REPO/release` | `{"line": "<line id>"}` |
| Give a waiting request the go-ahead | `POST /api/v1/projects/OWNER/REPO/go-ahead` | `{"request": <number>}` |
| Merge a change that has passed and waits for a person | `POST /api/v1/projects/OWNER/REPO/merge` | `{"change": <number>, "pictures": "<optional: the version whose pictures were shown>"}` |
| Send a change back to be altered | `POST /api/v1/projects/OWNER/REPO/send-back` | `{"change": <number>, "reason": "<3 to 600 characters>", "pictures": "<optional: as for merge>"}` |
| Start the AI's review of a change that waits for it (from the next release) | `POST /api/v1/projects/OWNER/REPO/review` | `{"change": <number>, "head": "<the version you were shown>"}` |
| Reject a change to the bin | `POST /api/v1/projects/OWNER/REPO/bin` | `{"change": <number>, "reason": "<3 to 600 characters>"}` |
| Take out of the bin what a person put there | `POST /api/v1/projects/OWNER/REPO/unbin` | `{"item": <number>}` |
| Send a request from the Request page | `POST /api/v1/projects/OWNER/REPO/my-requests` | `{"title": "<1 to 200 characters>", "body": "<up to 40,000 characters>"}` |
| Say how many requests may be in operation at once (an admin of the project) | `POST /api/v1/projects/OWNER/REPO/requests-most` | `{"most": <1 to 50>}` |
| Cancel one of your own requests | `POST /api/v1/projects/OWNER/REPO/my-requests/<number>/cancel` | `{}` |
| Send one of your own requests' built change back, and start the builder for it | `POST /api/v1/projects/OWNER/REPO/my-requests/<number>/send-back` | `{"reason": "<3 to 600 characters>", "head": "<the version you were shown>", "pictures": "<optional>"}` |
| Accept (merge) one of your own requests' built change at the version you were shown | `POST /api/v1/projects/OWNER/REPO/my-requests/<number>/accept` | `{"head": "<40 hex characters>", "pictures": "<optional>"}` |
| Say something in a request's conversation (when the floor has one switched on) | `POST /api/v1/projects/OWNER/REPO/my-requests/<number>/talk` | `{"text": "<up to 4,000 characters>"}` |
| Go ahead with a proposed version | `POST /api/v1/projects/OWNER/REPO/my-requests/<number>/go` | `{"version": <n>, "digest": "<SHA-256 of the text shown, 64 hex>"}` |

`GET /api/v1/projects/OWNER/REPO/my-requests/<number>/talk?turn=T&at=K` reads a conversation from turn T, character K on: `state`, `turns` (each `i`, `who`, `text` from `from`, `sealed`), and `versions` (each `n`, `text`, `digest`). A send that asks for one (`"talk": true`) is refused while the floor has none switched on.

With `"work": true` beside `text`, the same POST adds your words to your own open request on GitHub, as you, and answers `said` and `answering` (true where the factory is writing an answer). `GET …/talk?work=1` gives the conversation since the request was sent: `said`, oldest first, each with `who` (`person`, `builder`, `review` or `factory`), `at` and `text`, and `by`, `verdict` or `sealed` where they apply. `?work=answer` gives the factory's newest answer alone, and asks GitHub nothing.

`GET /api/v1/projects/OWNER/REPO/my-requests` is the Request page's reading: `ready` (and `why` in words where it is not), `may` (whether GitHub lets you write now), `most` (how many requests the project may have in operation at once), and `requests`, your newest five with `status` (`asked`, `being built`, `stuck`, `done` or `cancelled`), `why`, and their issue's and pull request's links ([the Request page](REQUESTS.md#the-request-page)). It changes nothing. A send answers `said`, the words the page shows, `started` (true only when the builder was started for this request and GitHub took it), and `number` and `url`; `already` for the same title from you within ten minutes; `not_known` when GitHub did not say whether it opened the issue. These two routes take a body of up to 512 KiB, read in at most 30 seconds, and only after every check above and the sign-in.

Each answers 200 with what was asked of GitHub (`did`, and the line and what it carries, or the request and the label), or 409 with `error` in words fit to show: nothing is held, the request is not waiting, the server only looks, the project is archived, the factory file asks for a kind of merge the project does not allow, it was already asked for, GitHub refused. Each is one request to GitHub with the person's access, sent once ([`factory/decide.py`](../factory/decide.py)). A POST is taken only from the server's own page: the `Host` must be this machine, `Origin` must match it, and it must carry `Content-Type: application/json` and `X-Factory: decide`, which a page on another site cannot send without a permission this server never gives.

**The pictures of a change.** `GET /api/v1/projects/OWNER/REPO/changes/<number>/pictures?head=<40 hex characters>` gives the before-and-after pictures the builder's own check took of exactly that version ([what they are](BUILDER.md#pictures-of-the-change)): `head`, `words` (the caution, to be shown with them), and `pictures`, each with `file`, `when` (`before` or `after`), `page`, `sha256` and `png` (base64); or `why` in words where there are none. A merge or a send-back that carries `"pictures": "<that version>"` leaves a note of them in your name, and answers `pictures_noted`: false when the note was not added, though the thing itself was done. `"pictures": "none"` says there were none: a send-back's comment then says so, and a merge posts nothing.

**Asked once.** The same thing (a line's release, a change's merge, one version's send-back or review, a request's go-ahead) is refused for fifteen minutes after it was asked for from here, whether or not GitHub's answer came back: the reading goes on saying "held" or "waiting" for a while after. On a hosted server that is one memory for everybody let in to the project, and decisions are taken one at a time across all of them, so two people pressing the same button get one request to GitHub and one refusal. The reading a decision is checked against is taken before its turn, so one person's slow reading does not keep another's decision waiting; if anybody's decision had its turn in between, the reading is taken again. The note in the kept history carries it over a restart.

What was decided is added to the kept history as a step (`asked_release` with `line` and `carries`, `asked_merge` with `change`, `asked_review` with `change` and `head`, or `go_ahead` with `request`; `by` is the login). GitHub's own record is the proof; these say who in the replay.

A hosted server will fill the same two answers from a sign-in with GitHub in place of the machine's own access. Nothing else about the API changes.

## Every address, on one list

`factory/actions.py` lists every address a floor's own server answers, what it does, and whether it is for looking, asking, deciding, or a person alone. It also lists the one address answered beside a hosted floor by a function of its own: [GitHub's messages](SERVERLESS.md#told-by-github), taken only with GitHub's signature. An account service's own addresses are not on it. The tests hold the page and the server to it, so a new button cannot be added without saying whether a person's own agent may do the same. On a floor that [lets agents in](YOUR_AGENTS.md), off unless whoever runs it turns it on, an agent is given the looks on it and nothing else.

## The request door

`POST /api/v1/projects/OWNER/REPO/requests`, with `--intake` on a server on your own machine: another program files one request into a hopper with a key of its own (`Authorization: Bearer off_intake_...`), and one issue is opened that waits for a person's go-ahead. It is deliberately not taken the way the deciding routes are: it ignores cookies, does not ask about `Host`, `Origin` or `X-Factory`, and gives no permission to any other website. [The request door](REQUESTS.md) has the body, every answer and why.

## Signing in

On a server started with `--sign-in`, `/me` answers `sign_in: true` and `signed_in`, and `one_click` says which of the two ways the server signs people in. `sign_ins_kept` says whether a restart leaves people signed in (true only on a [hosted server told to keep sign-ins](HOSTING.md#staying-signed-in-across-a-restart), or one whose copies [share a store](SERVERLESS.md)). No other answer changes with it. A hosted server, whose cookie outlives the browser being closed, also says in `/me` what a page needs to tell people the truth about that: `sign_in_lasts`, the most seconds a sign-in lasts (for somebody signed in, their own session's whole length, not what is left of it; for anybody else, the length of the last session made, or the 604800 of a renewable one while nobody has signed in yet), and `sign_in_survives_restart`, true when the server keeps sign-ins and that sign-in's token can be renewed. A server on your own machine gives neither. Until a person has signed in every other request answers 401 with `sign_in: true`. A session that has ended (its token could not be renewed) answers the same 401. The request that ends one because GitHub no longer lets the person in to any project here says so: the 401 also carries `ended: "no_access"` (or `ended: "not_served"` on a floor serving the records in its store, above). Such a floor also says `listed: true` in `/me`, and `not_served_link` when it was given `FACTORY_NOT_SERVED_LINK`.

`GET /api/v1/repositories` (from 0.144.0, on a server started with `--sign-in` only; elsewhere 404, and 401 until signed in): what the person can reach where the floor's GitHub App is installed, asked with their own sign-in and kept ten minutes for their session: `you` (their login), `accounts` (the accounts the App is installed on that GitHub lists for them), `repositories` (each `{id, public, factory}`, with `pushed`, GitHub's time it was last pushed to, where GitHub gives one, `factory` being `here` with `project` its name on this floor, `none`, `not_listed` on a floor given a fixed list, or `unchecked` past the 300 a floor serving the records in its store reads its list for), `more` (GitHub's list was cut), `kind` (`list` or `records`), `installations` (from 0.145.1: for each installation GitHub lists, its `account`, `selected` when it was given selected repositories only, `count` of repositories listed from it, and `settings`, its own settings page on GitHub where GitHub gave one of the right form), `as_of` (seconds since GitHub was asked), `guide` (the setup guide), and, where the floor was given them, `connect` (GitHub's page for installing the App, from `FACTORY_APP_SLUG`) and `set_up` (the account service's setup page, `FACTORY_ACCOUNT`). `?again=1` ("Look again") lets go of the kept answer once it is a minute old, so GitHub is asked by it at most once a minute for a person; on a floor serving the records in its store the door's own ask, kept five minutes, is reused as always. `?back=1` (from 0.153.0; the page asks it as somebody comes back from GitHub's page for the App) asks GitHub at once, however new the kept answer is, at most once a minute for a person; past that it is `?again=1`. For showing only: nothing in it lets anybody in to anything. A 503 says GitHub could not be asked.

`GET /api/v1/role?of=ACCOUNT` (from 0.151.0, only on a floor with [roles](SERVERLESS.md#roles), where `/me` says `roles: true`; elsewhere 404): `{"account", "role"}`, what the person is in that account: `off` (it does not use roles), `owner`, `manager`, `member`, `none`, or `unknown` (it could not be checked). 404 for an account GitHub does not list for them. For showing only: nothing is decided by it.

`GET /api/v1/projects/OWNER/REPO/settings`: the settings a person may change from the page, read from GitHub now: `values` (`merge_by_itself`, `at_once`, `check`; null where there is none to change), `change` (the settings change that is open: its `number`, and `values`, what it would make them, or null where it has other edits on it) or null, `skips` (paths whose changes get no review), `merger` (false where the project has no merger workflow) and `may` (whether this person may save). `POST` to the same address, from the page only, saves ([Changing a project's settings](APP.md#changing-a-projects-settings)).

`GET /api/v1/projects/OWNER/REPO/keys` and `GET /api/v1/keys` (from 0.160.31): which [AI keys](REQUESTS.md#ai-keys) there are. **Never a key**: each is its `kind`, `last4`, `by` (who set it), `at`, and `stopped` (`why`: `refused` or `credit`, with the provider's own `status` and `words`) or null. The first is for people who may write to the project: `keys` by level (`project`, `organisation`, `person`), `in_use` (the level in use), `stopped` (the level of a nearer key that stopped working), `may` (may you set the project's). The second is your own key, or with `?of=ORGANISATION` that organisation's, for its owners. `{"here": false}` where there is nothing to say. An agent may ask for both (`ai_keys`, `my_ai_key`). Only a person sets or removes one, on the page.

**With a code** (`one_click: false`):

| | Request | Answer |
|---|---|---|
| Begin | `POST /api/v1/sign-in` | `user_code`, `verification_uri`, `interval`, `expires_in`; sets the session cookie |
| Has the person approved? | `POST /api/v1/sign-in/check` | `state`: `waiting`, `signed_in`, `refused` or `expired`; on a hosted server also `not_allowed` (GitHub does not let them in to this project) and `unchecked` (GitHub would not say). On a hosted server, `signed_in` comes with the session cookie given again, now with its lifetime (below) |
| End | `POST /api/v1/sign-out` | clears the session |

These are POSTs under the same rules as deciding (the server's own page only). GitHub is asked no more often than it said. A server that signs people in with one click (`one_click: true`) refuses the first two: 403 with `error` in words, no cookie, and nothing asked of GitHub ([why](HOSTING.md#signing-in-with-one-click)). The device code and the token never leave the server ([`factory/signin.py`](../factory/signin.py)), with one exception: on a server whose copies [share a store](SERVERLESS.md) each goes to AWS KMS to be locked, and is kept locked in the store.

**With one click** (`one_click: true`: a [hosted server](HOSTING.md#signing-in-with-one-click) given the GitHub App's client secret). These two are visits a browser makes, not requests a script sends, and they answer with a redirect or a small page, never JSON:

| | Request | Answer |
|---|---|---|
| Begin | `GET /signin/start` | 302 to `https://github.com/login/oauth/authorize`, with the app's client id, this server's own callback address, a `state` and a PKCE challenge (`S256`); sets `__Host-factory_signin` (`SameSite=Lax`, ten minutes), which ties the browser to the attempt. Takes nothing from its own address: a query string is ignored. Refused when another website began the visit (`Sec-Fetch-Site: cross-site`), with 429 for a caller who begins too often, and with 503 when the house is full, each on a page in words |
| GitHub sends the browser back | `GET /signin/callback?code=…&state=…` | 200 with a small page that goes to `/`, and the session cookie, when the `state` is the attempt's, the attempt is this browser's and unused, GitHub swaps the code, and the door lets the person in. Otherwise a page saying why in words, with a link to begin again: 400 (not this browser's attempt, used already, older than ten minutes, or the state does not match: that last one leaves the attempt and its cookie as they were), 403 (refused on GitHub, the code would not swap, or the person is not let in), 503 (GitHub could not be asked, or would not say whether they are let in) |

**On a floor that signs people in by itself** (`--sign-in-auto on`: [the app](APP.md#signing-in-by-itself)), and only there, these answers change and one address is added. Every other answer, and every answer on every other floor, is as above.

| | Request | Answer |
|---|---|---|
| The page | `GET /` | For a person's own visit (`Sec-Fetch-Dest: document` and `Sec-Fetch-Mode: navigate`, each once, and none of `Sec-Purpose`, `Purpose`, `X-Purpose`, `X-Moz`) from a browser that sends none of `__Host-factory_session`, `__Host-factory_signin` and `__Host-factory_auto`: 302 to `/signin/auto`, setting `__Host-factory_auto=try` (`SameSite=Lax`, a minute). Anything else: the page, as always. `/index.html` is always the page |
| Begin by itself | `GET /signin/auto` | Only when the browser sends `__Host-factory_auto=try`, makes a person's own visit as above, and sends neither the session's cookie nor an attempt's: 302 to GitHub exactly as `/signin/start` (the same address and cookie), setting `__Host-factory_auto=rest` (twelve hours). It never signs anybody out and never lets go of an attempt. When the caller's allowance (its own, two in ten minutes, and the five of every sign-in begun), or the floor's places (fewer than 150 taken), say no, or anything goes wrong: 200 with the page, setting `rest`. Without `try`: 200 with the page, and nothing set |
| GitHub sends the browser back | `GET /signin/callback?…` | As above, and also: signed in, `__Host-factory_auto=in` for as long as the session has left, and a page that first keeps the project named after `#` in its own address, if it is a project's name, where the page keeps the floor last chosen (`factory.floor`), then goes to `/`; any other ending, `__Host-factory_auto=rest` and one more sentence in its words. `/signin/start`'s 429 and 503 also set `rest` |

`GET /api/v1/me` for somebody signed in sets `__Host-factory_auto=in` (for as long as the session has left) when the browser did not send it. For somebody not signed in whose session cookie certainly names no session (the floor has forgotten it, or it has ended), it takes that cookie away (`Max-Age=0`) and turns `in`, or no word at all, into `rest` (twelve hours); when that cannot be told (what is kept, or the store, cannot be asked) it sets nothing. A request that ends a session (401 with `ended`) does the same. `POST /api/v1/sign-out` sets `__Host-factory_auto=out` (a week). Nothing in any JSON body changes.

An attempt is good once: a callback that carries its `state` spends it, whatever comes of it. One without it, or with a wrong one, is refused without GitHub being asked and spends nothing, until the fifth such, which spends the attempt. Nothing from the callback's address is ever put into a page or decides where the browser goes next. The `state`'s other half, the PKCE verifier, the client secret and the token never leave the server, and nor does the refresh token, with one exception: on a server told to keep sign-ins it goes to AWS KMS to be locked, and is kept locked beside the history. (On a server whose copies [share a store](SERVERLESS.md), the verifier, the token and the refresh token are each locked by KMS and kept locked in the store, and a hash of the `state` is kept with them: never the client secret.) `POST /api/v1/sign-out` ends a session begun either way, and removes what was kept of it.

**After a restart of a server that keeps sign-ins**, the same cookie is good again, and nothing about any request changes. The first request that carries it waits while the server has the session's kept refresh token unlocked, renews it at GitHub and asks the door afresh. If any of those says no, or cannot be asked just then, the request answers 401 with `sign_in: true` as for anybody not signed in, and the cookie is left alone: when it was only that KMS or GitHub could not be asked, the same cookie works a little later.

**How cookies are read** (from 0.103.0, on every server, with or without signing in by itself). Every cookie the server reads (the session's, an attempt's, `__Host-factory_auto`) is read by one reader, the same on the always-on server and on Lambda by either front (where AWS hands the cookies over as a list): every `Cookie` header, split exactly at `;`, each part at its first `=`, spaces and tabs around a name and a value trimmed, a part with no `=` or no name skipped, names matched exactly, and nothing inside a value read as a name. A name sent more than once counts as not sent at all. A value that is not a cookie's value as RFC 6265 has it counts as not sent; a quoted one is kept as sent, quotes included. Version 0.102.0 read only the first `Cookie` header, with Python's standard parser. With the same cookies, these requests are answered differently from 0.102.0, on purpose:

1. A cookie the server reads sent twice (`__Host-factory_session=A; __Host-factory_session=B`, or the same twice, or once in each of two headers) is taken as not sent: the request is answered as from somebody not signed in (0.102.0 took the last). The same for an attempt's cookie: the way back from GitHub then says this browser did not begin a sign-in.
2. A second `Cookie` header is read (0.102.0 read the first only, so a session cookie in the second was not seen on the always-on server; on Lambda, where AWS gathers them, it was).
3. A quoted value is not unquoted: `__Host-factory_session="…"` names no session (0.102.0 took the quotes away).
4. A part the standard parser could not read (a word with no `=`, also when it follows a space or tab inside a part, as `c` does in `a=b c`; a value with a double quote or a character beyond plain ASCII) no longer hides the rest of the header: the other cookies are read (0.102.0 read none at all from that header). The part itself is skipped, or read as not sent.
5. A space or tab inside a part does not begin another cookie: `a=b c=d` is one part, whose value is not a cookie's value, so it is read as not sent (0.102.0 read it as two cookies, `a=b` and `c=d`). When what follows the space or tab has no `=`, as in `a=b c`, 0.102.0 read nothing from that header (item 4).

A browser sends none of these of itself: it holds one cookie of each name here, the floor's values are plain letters, digits, `-` and `_`, and it sends them in one header.

A [hosted server](HOSTING.md) (`--hosted https://NAME`) answers at that address only, expects `Origin: https://NAME` on every POST, names its cookie `__Host-factory_session` and gives it, when somebody is signed in (the answer to `/signin/callback`, or to `/sign-in/check` saying `signed_in`), `Max-Age` equal to the whole seconds the session has left before it must end, so the browser keeps it across being closed and no longer than the server honours it; no other answer sets it again (not after a token is renewed, and not after a restart of a server that keeps sign-ins), and `/sign-in/check` asked again says the time left then, never more; says in `/me` whom it lets in (`let_in`: `write` or `read`), answers 429 to a caller who begins sign-ins too often (either way), and answers `ok` at `/healthz`. It may answer for [several projects](HOSTING.md#several-projects-on-one-server): then `/projects` is the list of the asker's own.

## History

What has happened, oldest first, as steps: everything the readings so far have seen, kept on the machine the server runs on. Each reading looks back seven days and adds what it finds to what earlier readings found, so the history grows longer than a week the longer the app is used, and keeps what GitHub itself forgets (a request that was in the bin and then left it).

| Key | What it is |
|---|---|
| `from`, `to`, `days` | The first step's time, when it was last read, and how far back one reading looks |
| `steps` | Each has `when` and `step`. For a change: `change` (its number), `step` one of `opened`, `new_version`, `tests_passed`, `tests_failed`, `review_passed`, `sent_back`, `merged`, `closed`, and `by` (`@login` when GitHub names the person, otherwise `a person`; `the automatic reviewer`; or null). For a release: `line`, `step` one of `held`, `released`, `undone`, `failed`, `stopped` (a station of the project's own stopped the run before the gate: nothing was released), `carries` (the changes in it), `by`, `why`, and `station` (where a `failed` or `stopped` release went wrong, when one job failed and could be named). For a request: `request` (its number), `step` one of `arrived` (with `hopper`), `binned` (with `why`), `left` (taken up or closed; with `from`). A change the line could not carry further has `binned` too |
| `changes` | For each change named in a step: its `title`, `url`, and `item` (the request the builder built it for) |
| `requests` | For each request named in a step: its `title` and `url` |
| `kept`, `kept_since` | Whether the steps are kept in a file between runs (true for the app on your machine), and when the first reading was added |
| `reading` | True while the server is reading GitHub behind an older reading it has handed out (below) |

One reading of GitHub answers both `state` and `history`.

**Nobody waits for a reading who need not.** A reading takes up to a minute. When the server has an older one (kept from before a restart, or aged past five minutes), it hands that out at once with `reading: true`, and reads GitHub behind it; ask again a little later and the new one is there. If that reading fails, `reading_failed` on `state` says why, and it is not tried again for five minutes. Only the first reading ever, and `?fresh=1`, wait for GitHub. The page asks `state` plainly by itself about every five minutes while its tab is in front ([reading again by itself](APP.md#reading-again-by-itself)), never with `?fresh=1` or `?watch=1`: within the five minutes it is given the kept reading, and after them the server reads behind it as above, once for all who ask. `?watch=1` on `state` starts a reading behind the scenes however young the last one is (one at a time) and hands out what there is: the page uses it for a few minutes after a decision. When the last reading behind the scenes failed less than a minute ago a watch starts nothing, with one exception: the first watch after this person decided something reads at once. `left` is timed by the reading that noticed it: when between two readings a request left is not known. The same goes for a request moved from a hopper into the bin, or back: seen for the first time it is timed by when it was made (all GitHub's listing says); moved since the last reading, it is timed by this reading and carries `from`.

## Cost

What the factory cost to run over the last seven days, and how that has moved. This is the one answer that no reading makes: it is several hundred questions to GitHub (far more on a busy project), so it is worked out only when this request asks, one at a time, and the one made is handed out again for an hour.

| Key | What it is |
|---|---|
| `report` | The [cost report](COST.md) as `.venv/bin/python -m factory.cost --json` gives it, for seven days, in the quick way (`exact` is false), with `by_line` and `by_hopper` when the factory file has lines and hoppers. Null when none has been made yet. `workflows[].workflow` is a file's name, somebody else's word: show it as text |
| `age_seconds`, `kept_seconds` | How old the report is, and how long one is handed out again (3600). Null age when there is no report |
| `working` | True while a report is being worked out behind the scenes. Ask again a little later: the request itself waits up to twenty seconds for it, so asking again at once is fair |
| `failed` | Why the last try at a newer report failed, in words fit to show, when there is an older report to show beside it. Otherwise null |
| `questions` | What the report cost to ask: `asked`, `free`, `paid`, or null when not known |
| `history` | A small summary of each report made, oldest first, one for a day, the last ninety: `day`, `as_of`, `days`, `runs`, `machine_usd`, `model_usd`, `model_calls`, `outcomes` (each `ended`, `changes`, `runs`, `machine_usd`, `model_usd`) and `on_no_change`. No workflow and no change is named in it. Kept with the history ([History](#history)) |

- **The first ask** begins the work and answers `working: true` with `report: null` if it is not done within twenty seconds. **A second ask within the hour** gets the kept report and its age, and GitHub is asked nothing. **Past the hour** the next ask begins a new one, and is handed the old one, with its age, meanwhile.
- **When it cannot be worked out** and there is no report to show, the answer is 503 with `error` in words, as for any other question. A try that failed is not made again for a minute.
- **On a hosted server the kept report is shared** by everybody let in, like the shared reading: whoever asked first paid for it with their own access. It carries nothing that depends on one person's standing, and no login or allowance. Whether the asker is still let in is checked first, as for every shared answer.
- The figures are at list price. They are not a bill ([why](COST.md#two-kinds-of-cost)).

## When it cannot answer

| Status | Meaning |
|---|---|
| 401 | Nobody is signed in with this request (`sign_in: true`). With `ended: "no_access"`: the sign-in was ended just now, because GitHub no longer lets the person in to any project here. With `ended: "not_served"` (a floor serving the records in its store): because none of the projects the person can reach on GitHub is served there |
| 403 | You may not look at this |
| 404 | Nothing at that address, or a project this server does not answer for. On a server people sign in to, a project the asker is not let in to answers this too, word for word |
| 503 | A fair question that could not be answered now: GitHub refused or could not be reached, or the factory file cannot be used. `error` says which, in words safe to show. On a server people sign in to, this is also the answer about a project the asker has been let in to when GitHub refuses their token and could not be asked to renew it |

**A project that is not set up yet.** When the repository can be read with the asker's access and has no factory file on its default branch, `describe` and `state` answer 503 with `error` in words, `not_set_up: true`, and `guide`, the address of the setup guide (the server's `--setup-guide` or `FACTORY_SETUP_GUIDE`, by default `https://openfactoryfloor.org/guides/setup/`). A "not found" from GitHub about anything else, or about a repository the access cannot read, is said as it always was, without `not_set_up`. On a server people sign in to, this is only ever said about a project the asker has been let in to: about any other the answer is still 404, word for word. On a server that leaves its readings to be done later, `describe` says it at once; a `state` asked for first is answered `reading: true`, and then with `error` alone.

## Built to be hosted

It runs on your own machine, or [hosted for a team](HOSTING.md), for one project or several. Four rules are kept so that running it as a service for many projects adds to this and does not replace it.

1. **The app only talks to the API.** The page reads no file and borrows no login from the machine it is shown on.
2. **Every request names its project.** On your own machine there is one; a hosted server may have several, and nothing assumes there is only one.
3. **Who is asking is its own step.** Today it is you, with the GitHub access you already have, and you may `look`. A hosted server puts a sign-in there and gives each person what they may do. Every route asks it.
4. **Anything kept is kept behind one interface.** Today that is memory for five minutes (an hour for the cost report), a file of what GitHub said, and a file of the history (`factory/history.py`), which holds the short history of the cost too. A hosted server told to keep sign-ins keeps them in the same place, in an object of their own (`factory/stay.py`). A hosted server given a table keeps everything its copies must share in that table and in the kept place, so that several copies answer as one (`factory/store.py`, `factory/shared.py`, [Several copies, one store](SERVERLESS.md)).

**On a server whose copies share a store, no request and no answer changes**, and any copy may be sent any request. Three things are worth knowing. What the server would otherwise do behind the scenes (reading GitHub behind an older reading, working the cost out) is left as a job for whichever copy next has the chance, so `reading: true` and `working: true` mean "it has been left to be done", and asking again a little later is still the way to get the new one. `reading_failed` is said to the person whose reading failed, on every copy. And when the store itself cannot be asked, a request that needs somebody to be signed in answers 401 with `sign_in: true` and leaves the cookie alone (the same cookie works once the store answers), a sign-in or sign-out answers 503 with `error` in words, and a decision answers 409 saying that nothing was sent.

Deciding from the app is a small, fixed list of actions ([Deciding](#deciding)), each naming its project, the thing acted on and who is asking, and each one something the factory already does another way. There are five so far: merging a change that has passed, sending one back or to the bin with a reason, releasing what a gate holds, and giving a go-ahead.

Other people's words (a title, a review's summary, an issue's title) are handed on exactly as written. Show them as text.
