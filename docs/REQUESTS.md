# Requests

There are two ways to ask the factory's builder for a change in your own words:

- **The Request page,** on your project's factory floor: for a person who may change the project. Sign in, press **Request**, give it a title and say what it should do, and press **Send**. No key is needed. It is the way for people.
- **The request door,** with a key: for another program, such as a form, a chat tool, a support desk, Zapier, Make or n8n, that should not hold a GitHub token. It is the way for programs.

Both open one GitHub issue in a [hopper](HOPPERS.md), with the door's mark, and both quote the words the same way ([What the issue says](#what-the-issue-says)). If a tool can open a GitHub issue itself, [feeding a hopper from other tools](FEEDING_A_HOPPER.md) needs neither.

## The Request page

On your project's factory floor, the **Request** button opens a small window, made for a phone as much as a desk:

- a **Title**, a box headed **What should it do?**, and **Send**;
- below them, **Your requests**: your newest five, each with a word or two for where it stands, a few words why, links to its issue and its pull request, and **Cancel** where it may still be cancelled. The words: Asked; Being built (the builder is working on it); then, once its pull request is built, Being checked (its tests and review are under way), Being revised (sent back, or its tests failed: the builder is making a new version), Ready to merge (it passed its tests and review, GitHub says it can be merged, and it waits for a person to merge it: its link reads "Merge it on GitHub"), Doesn't fit (it clashes with what was merged since: a person brings it up to date, with GitHub's Update branch or Resolve conflicts on the pull request, and its link reads "Bring it up to date on GitHub"; from 0.129.0, while a builder run named for it is going, "the builder is rebuilding it on the latest code", as the merger asks it to by itself at most twice: [BUILDER.md](BUILDER.md#when-a-built-change-no-longer-fits)), or Needs a person (its review needs somebody to look); Stuck (in the bin, with why); Done; Cancelled. A change that has passed while GitHub has not yet worked out whether it can be merged stays Being checked; where whether it can be merged could not be read, it says that; where GitHub says it cannot be merged for another reason, it is Needs a person. A request you send shows at once as "Sent just now", with the send's own sentence, and the list is read again two minutes later. Asking GitHub whether a passed change can be merged is one more read for each such change in the list.

**Talking it over first** (from 0.131.0; from 0.160.32 on wherever there is an [AI key](#ai-keys) for you to use, and off everywhere else):

- With it on, **Send** opens the request **without** the go-ahead label and starts nothing. The factory plays it back in the window, with its questions, and you answer in your own words, for as many rounds as needed (eight answers at most). Its words appear as they come.
- Each of its answers is sealed when it is done, and a version it proposes to build becomes a numbered snapshot that never changes. **Go ahead with version N** sends that number and a digest of the text you saw. Only where both match, and only for somebody GitHub lets write to the project now, the floor, as you, writes that version into the request (quoted as the door quotes, with the request as first sent below it), adds the go-ahead label, and starts the builder for it by name. The builder is unchanged: it builds the request's text.
- **Who may read it** before Go ahead: the person who began it, and people GitHub lets write to the project (asked afresh). Nobody else: drafts are never public. After Go ahead the request carries the agreed version.
- **Kept** in the floor's own store (on a floor whose copies share a table, that table; on a floor with none, the server's own memory, so a restart forgets it), for 30 days after its last change.
- **Before anything is opened** the floor shows that its store can be written: where it cannot, nothing is sent, and the page offers the ordinary Send. Each message asks GitHub afresh whether you may write, and a closed or cancelled request takes no more. A Go ahead that stopped half-way is finished by pressing it again for the same version.
- **Bounds**, kept by the floor in its store: 8 answers and 100,000 characters a conversation; a message 4,000 characters; an answer 20,000, in pieces of at most 2,000. Where the store cannot be read or written, nothing is done.
- **The engine** is the floor itself, asking Anthropic's Messages API with your project's AI key, else its organisation's, else your own (`factory/talker.py`). It sends the conversation, and nothing else of the project. The model is `claude-sonnet-5-6`; `FACTORY_AI_MODEL` names another.
- **When the AI cannot answer**, the window says why, with the service's own words. A key that was refused or has no credit left is marked, and the next level's key is used. Left alone for ten minutes, it is then tried again. If the AI fails on your first message, **Go ahead** is there with the request as you wrote it.

**Talking about the work** (from 0.160.41). Under each of your requests is its conversation, and a box to say more, while it is built and after:

- **While it is being built**, or waits to be: **Send** adds your words to the request itself, as you, quoted as the door quotes. The builder reads the whole request each time it builds, so its next version has them. A version already being made may not.
- **Once a change is built** and waits for you: **Send back** has a new version made with your words (3 to 600 characters), as it always did.
- **The conversation** shows, in order, what you said, what the builder said it did, and what the review said. All but the factory's answers is read from GitHub.
- **Where an [AI key](#ai-keys) works for you**, the factory answers too, in the bounds above; on a built change that is **Ask**, which sends nothing back. It is given the request and this conversation, never the project's code, and it can change nothing. With no key, or past the bounds, your words are sent all the same.

## AI keys

From 0.160.31. People bring their own AI key. Nobody is given one. Three levels, and the nearest that works is used:

| Whose | Set at | By |
|---|---|---|
| The project's | Project settings | an admin of the project |
| The organisation's | All projects | an owner of the organisation |
| Your own | the menu by your name | you |

- **Today:** Anthropic API keys (`sk-ant-api…`).
- **Shown after that:** its kind, its last four characters, who set it and when. Never the key, to anybody.
- **Kept** in the floor's own table, locked by one AWS KMS key made for this alone, and bound to its owner's number on GitHub: moved to another owner, it does not open.
- **When one stops working**, the page says so, with the provider's own words, and the next level's key is used. Replace it, or use it again with success, and that goes. A service that is down is not held against a key.
- **On a floor of your own, without AWS**, nothing is kept: give the floor one key as it starts, in `FACTORY_AI_KEY` or in a file named by `FACTORY_AI_KEY_FILE`. It is used for everybody there.

To switch it on for a hosted floor: [People's own AI keys](SERVERLESS.md#peoples-own-ai-keys).

**Finishing a job from the page** (from 0.130.0), with nothing on GitHub needed:

- Each request with a change built for it says what **the builder says it** did, and what **it says it could not check**, and **what the review said**, in its own words: other people's words, shown as text. Where the factory file declares a check (0.134.0, [the builder](BUILDER.md#its-own-check-before-the-pull-request)), it also says whether **its own check passed before it was opened**, or still fails, with the check's last three lines as other people's words. Where the factory file asks for pictures (0.135.0), the row offers **its pictures, before and after**, fetched by the floor with your own access and labelled as the change's own. "See the change" opens the pull request, there to look at, never needed.
- **Accept**, at Ready to merge, merges it at exactly the version the page showed you, after a confirm that names it ("Merge this change (abc1234) into main, as you."). The floor reads that change afresh there and then (its pull request, its history, its tests, whether GitHub can merge it), and merges with its own merge and every one of its checks (the floor started to decide, your right to write asked afresh, the kind of merge the factory file asks for, asked once), as you. Where the change has a newer version than the one you were shown, nothing is merged: "This change has a newer version: look again", and the row is read again. You press once; you are never sent to read the project again.
- **Send back** (the box under a request whose change is built) takes your words (3 to 600 characters) as a send-back in your name, the floor's own, on the change read afresh at the version you were shown, and then starts the builder for it by name, unless a run for it is going already. It makes a new version within the builds your request may use.
- **Stuck** in the bin by a person's label: **Take it out of the bin**. In the bin by the factory's own rule: it says why, and Cancel is there.
- **Doesn't fit** after two rebuilds: "it still clashes with what was merged since, after two rebuilds: resolve its conflicts on GitHub, or cancel it", with a link to its conflicts. That one is GitHub's to do.
- What it reads: for a list of five, the seven reads as before, one more for each built change that has passed (whether it can be merged), one for each open change's latest review record (its words), and one for each change that clashes (how often a rebuild was asked); what was built comes from the pull requests already read.

While the window is open, the tab is in front, and one of them is Asked or Being built, the list is read again every two minutes; when every one shown is done with (Done, Cancelled or Stuck), it is not read again until you open the window again.

**Who may send.** Anybody GitHub lets write to the project (admin, maintain or write), asked of GitHub afresh, with your own access, at every send and every cancel. Anybody else sees one line, and nothing to press: requests are for people who can change the project. Sending is a decision, like merging, so the floor must be one started to decide (`--decide`, or a hosted floor's project that may decide).

**What a send does,** all as you, with your own GitHub access (on a hosted floor, the floor's GitHub App acting for you, which can do no more than you can):

1. Opens one issue in the hopper whose id is `requests` (it must say `pick_up: agent`), with that hopper's label and the project's go-ahead label (`builder.go`) in the same call. GitHub records you as its author. Its head block carries the door's mark, `<!-- factory-request-kind person -->` and `<!-- factory-request-merges person -->`: a change built from it always waits for a person to merge it.
2. Reads it back, as the door does, and closes it again if GitHub did not keep the mark.
3. Asks whether the builder's own limits would start it now (as many in progress as `at_once` allows, the breaker, your own limits as a requester), from the same reading the door uses, made at most once a minute. If they would, it starts the builder **for this request by its number**, exactly as **Run workflow** with an item number does (`POST …/actions/workflows/factory-builder.yml/dispatches` on the default branch, with `item`); the builder asks the same limits again before it builds anything. If they would not, nothing is started, and the request waits its turn.

The page then says one of these, and never "started" unless the builder was started for this request and GitHub took it:

| The page says | When |
|---|---|
| Sent. The builder has started on it. | The builder was started for this request by its number |
| Sent. The builder is busy; yours starts when it is next free. | The builder's limits start nothing new now. Where the project's `factory-builder.yml` runs by itself once a day or once an hour, it also says when |
| Sent, but we could not tell whether GitHub opened it: look under Your requests. | GitHub did not answer the opening in time. Your requests is read from GitHub, so it shows whether it was opened |

(And, where it applies: that GitHub did not keep the go-ahead label, so it waits for a person; or that whether the builder is free, or starting it, could not be done just now, so it starts at the builder's next run.)

**This differs from an owner's key on purpose.** A send starts the builder named by its item, so a request sent from the page while the builder is free is built next, ahead of requests that were already waiting (they wait for the builder's next run, and fair turns between requesters do not hold for a page send). An owner's key still starts the builder for no item (the fair next request).

**Limits.** A project has at most five requests **in operation** at once, whoever sent them: people, their agents and programs share the one count. An admin of the project can say another number, 1 to 50, in Project settings, "Requests in operation". (A floor with no store of its own forgets that number when it restarts.)

A request is in operation from when it is sent until a person deals with it. That is read from GitHub each time one is sent, and nothing is kept about it:

| On GitHub | In operation? |
|---|---|
| Its issue is open, with the door's mark and a hopper's label: waiting, being talked over, being built, or built and waiting for a person | Yes |
| Somebody who may not write to the project opened it, mark and label or not | No |
| Sent back | Yes: it is being built again |
| It failed: the factory itself put it in the bin, or stopped on it | Yes, until a person closes it, cancels it, or gives it the bin's label themselves |
| Its issue is closed: cancelled, or closed by its merge | No |
| What was built for it is merged, though its issue is still open | No |
| A person gave it, or what was built for it, the bin's label | No |

**An agent never takes the last place**, so a person can always send one: an agent, or a program with an `agent` key, is refused one sooner. (A project that may have only one takes none from agents.)

Requests sent at the same moment can pass the limit by one or two: GitHub is asked first and each opens its own, and nothing is reserved. Every result still waits as it would.

At the limit a request is refused, and told how many there are and that dealing with one frees a place. The same words under the same title from you, while the first is still in operation, are refused too. The same title from you within ten minutes is "already sent", with the issue it opened; and one press at a time is sent (the button is disabled until the answer comes, and a second send while one is on its way is refused). Sizes are the door's: a title of 1 to 200 characters, a brief of up to 40,000 characters in at most 1,000 quoted rows, 512 KiB in all.

**What the page needs of the project.** In `factory.yml`, a hopper with id `requests` and `pick_up: agent`, a go-ahead label (`builder.go`) and the bin's label (`bin.label`); and the builder's workflow, `.github/workflows/factory-builder.yml`. Where one is missing, the page says "Requests aren't switched on for this project yet." An admin of the project gets one button with it, "Switch on requests", where the floor has an account service (`FACTORY_ACCOUNT`): the same link "Add factory" is, and the service adds what is missing. The service does that by opening a change. From the next release, while that change is open the page says so in the button's place, "Switching on: waiting for a change to merge", with where it stands, what to do about it, and "See the change"; closed without merging, the button is back. It is known from the floor's own reading, by its branch in this same repository and its title, so nothing more is asked of GitHub. Back from it, the page says "Switching on…" and looks again every 15 seconds, for twelve minutes at most, until the form can be shown. It invents no setting. **And a builder new enough** (from 0.127.1): the commits `factory-builder.yml` pins, read as GitHub runs it (every job's `uses: …/builder.yml@<commit>`, or `builder-with-pass` or `builder-with-identity`, and its `factory_ref`), must each be v0.127.0 or later; a branch, a tag, a short commit, or a job of the project's own steps is not. An older builder would start a request whoever stands behind it, would not record who merges it, and could not take a start named by its item, so until it is updated the page says "This project's factory needs updating before requests can be sent." and offers nothing to press. **A hosted floor knows them by itself** (from 0.160.38): its image holds the commits of Open Factory Floor's main line up to its own version, put there when it is built, so every version released from v0.127.0 to the floor's own is new enough and nobody keeps a list. A commit its image does not hold is not: it may be newer than the floor, so the page then says "This project's factory, or this floor, needs updating before requests can be sent." For an odd case (a builder commit that is not on the main line) a floor can be told of more by `FACTORY_BUILDER_COMMITS` (full commit ids, separated by commas or spaces). From 0.160.28 a floor whose copies share a table reads the same list there first, under `settings/builder-commits` (`{"commits": [...]}`), at most every five minutes, and uses the setting only where the table has none; one told something that is not all full commit ids trusts none at all, its image's included, and so does one told an empty list (the operator's off switch). Until a floor has read its table once it sends nothing, and says it could not check just now. A floor run from your own copy of Open Factory Floor, without either, asks its own copy (git) whether v0.127.0 is in the pinned commit's history: so keep your copy up to date (`git pull`), since a commit it has never seen is taken as not new enough.

**Yours, and nobody else's.** "Your requests" are the issues GitHub says you opened (by your account's number, not your name), in this repository, beginning with the door's mark. You can cancel only those. Whose request it is, for the builder's limits and turns, is your login, as for your own issues: the head block's `person` line says so. If you rename your GitHub account, your earlier requests still show under Your requests, but the builder counts the changes built for them as another requester's (the old name), as it does for your own issues.

**Cancelling** is as an owner's key's: at any stage before it is done. Its issue is closed as not planned, the go-ahead label taken off, and each open pull request built for it closed (its branch is left).

**After a send, the go-ahead stays only while you may write.** You can edit your brief after sending it, so an issue with the go-ahead label starts, or is built again after a send-back, only while somebody who may write stands behind it: the account that opened it, or somebody else who may write who put the go-ahead label on last (read from the issue's own label events, which nobody can edit). Your request's label was put on by you as it was opened, so once your right to write is taken away it waits for a person, whatever you edit in it, the door's lines included. A stranger's issue that a person gave the go-ahead starts as it always did. (A key's requests are opened by the server's account, which may write, so this changes nothing for them.)

**What a door request is held to is recorded where its opener cannot reach.** When the builder opens the pull request for a door request, it writes `<!-- factory-door-request merges=person -->` (or `merges=itself`, for a key made `--merges-by-itself`) near the end of the pull request's description, just before whose request it is. The merger holds by that record first, and the builder keeps a later version of that change off the agents' instructions and the review standard by it too, whatever the issue says by then. Only for a change built before this version does the merger read the issue, holding wherever it cannot be read. Deleting the door's mark from an issue before its first build sheds those rules only for somebody who may write, who could have opened an ordinary issue with the go-ahead anyway; anybody else's go-ahead was put on by them, so it does not start.

**What it costs.** A send reads GitHub about six times (the factory file and the builder's workflow, which the floor's reads usually answer from what it keeps, the repository, your newest issues, the read-back), plus the builder's limits at most once a minute (a reading of the whole project), and writes twice (the issue, and the builder's start where it starts). Each send starts at most one builder run, and only when the builder would build it; it adds no scheduled run. On a hosted floor each run asks the hosted service for its pass, so it draws on the repository's passes for the hour like any other run. Reading Your requests asks GitHub about eight times for the whole list of five, whatever is in it (the builder's workflow, the repository, your newest issues, the newest 100 pull requests, the builder's runs going now in two reads, and who may write, once), plus one more read for each request with an open pull request (its history, as the status report reads it), and the builder's limits at most once a minute; most are answered "not modified" by GitHub, which does not count them against your hourly allowance.

**Why it is safe.** The page's routes are deciding routes, with the deciding routes' checks, made before anything is read: `Host` must be the floor's own, `Origin` must be exactly the floor's own address, `X-Factory: decide` must be sent (which no other website can send without asking first, and the floor never grants that), the body must be JSON, and you must be signed in. Only then is a body as large as a brief read, in at most 30 seconds. Its paths are its own (`/api/v1/projects/OWNER/REPO/my-requests`, and `…/my-requests/N/cancel`), never the key door's, which reads no cookie. Anybody who may write to a project can already push a branch whose checks run with the project's secrets, so a request from them gives them nothing they lack.

## The request door, for programs

Another program can file a request into a hopper through the app, with a key of its own. The app opens one GitHub issue with the hopper's label, and answers with its number and link. That issue never starts work by itself: it waits for a person's go-ahead, whatever its hopper says (an owner's key's requests are given it as they are opened).

## Opening it

The door is on a server on your own machine (or on a machine of the team's) that runs the app, from version 0.113.0. It is off unless the server is started with `--intake`:

```
cd "$FACTORY" && .venv/bin/python -m factory.app --intake
```

It opens issues with the GitHub access the server already runs with, and with nothing else. That must be a person's access, one GitHub lets write to the project: an owner's requests start only while the account that opened them may write, and a GitHub App's own account is read as one that may not.

**Reaching it from outside.** The server listens on its own machine only (127.0.0.1). A tool on the same machine can call it there. A tool on the internet (Zapier, Make, a hosted form) needs something in front of it that it can reach: a tunnel (such as Cloudflare Tunnel or ngrok) or a reverse proxy on a machine of yours. That front must:

- **Use HTTPS.** The key travels in the `Authorization` header; over plain HTTP anyone on the way can read it and use it.
- **Pass the request through as it is:** the path `/api/v1/projects/OWNER/REPO/requests`, the `Authorization` header, `Content-Type` and `Content-Length`, and the body.
- **Add nothing that lets a web page in:** no `Access-Control-Allow-*` headers, and no answer of its own to `OPTIONS`. The door gives no website permission to call it, and the front must not either.
- **Expose only this path,** if it can: the rest of the app is the floor, for the people who run it. A hosted floor answers that it cannot take requests yet: a hosted floor has no person's access for such a call, and the way it would open issues instead is not built.

## Keys

A key belongs to one project and does one thing: file requests there. It is not a GitHub token.

```
cd "$FACTORY" && .venv/bin/python -m factory.intake key new --project example-org/web-app --label zapier-form
```

prints the key, once, on a line of its own: `off_intake_` and 43 more characters. Put it in the tool that will send requests, as a secret, and nowhere else. The prefix lets secret scanners (GitHub's among them) recognise a key that was pasted somewhere public by mistake.

| Command | What it does |
|---|---|
| `key new --project OWNER/REPO --label NAME` | Makes a key and prints it once. Only its SHA-256 hash is kept |
| `key new ... --kind agent --per-day N --builds N` | The same, with what the key may do (below) |
| `key new ... --kind own` | The owner's key: its requests are given the go-ahead and built (below). Keep it as you keep a deploy credential |
| `key list --project OWNER/REPO` | The keys' labels, kinds, limits, and when they were made. Never a key |
| `key revoke --project OWNER/REPO --label NAME` | Removes it. It is refused from the next request on |

Give `--keep PLACE` to each if the app is started with `--keep`. Keys are kept in the app's cache directory, or the place `--keep` names, through the same interface as everything else the app keeps.

**What a key may do** is set when it is made, and only then: to change it, revoke the key and make another. `key list` and `key revoke` refuse these options.

- `--kind`: `ordinary` (a program's: the default) or `agent` (an agent's), whose requests wait for a person's go-ahead, and nothing more; or `own`, the owner's (next section).
- `--person-merges` (the default) or `--merges-by-itself`: whether a change built from its requests may merge by itself as `merge_by_itself` in `factory.yml` says, or always waits for a person to merge it. The door writes which into each issue it opens (next section).
- `--per-day`: how many requests it may file in a day, 1 to 100. Unless said, there is no limit by the day: the hour's, and the project's [requests in operation](#the-request-page), apply. A request refused for what it sent does not count. A number already kept with a key still holds, and a key made before the next release has 10 unless it was made with another; to be rid of it, revoke the key and make another.
- `--builds`: how many builds the builder may spend on one of its requests, the first and each new version after a send-back, 1 to 20. A build is a version opened, not a model call: where the factory file declares a check (`builder.check`), one build can take up to three model calls in one run ([BUILDER.md](BUILDER.md#its-own-check-before-the-pull-request)). Without it, the project's own `bin.sent_back`. It can only make that number smaller: the door writes it in the issue as a hidden line (even when it is no lower than `bin.sent_back` today, so that raising that later gives the request no more than its key allowed), and the builder takes the smallest of that line and `bin.sent_back`, so a line typed or edited in can only stop builds sooner. A change sent back after its last allowed build is given the bin's label, with a comment saying the key's limit was reached and what a person can do: close it, build on it by hand, or file the request again. The run that finds it goes on to build what it otherwise would.

A key's record is read strictly, never as more than it says: a kind other than exactly `ordinary`, `agent` or `own` is ordinary (and only exactly `own` is an owner's key); a `per_day` that is there but not a whole number in range is 10, and such a `builds` is the project's own; a record with no `per_day` has no limit by the day. **Whoever can write where the keys are kept can now change what a key may do, not only add one:** keep that place as you keep the keys.

### The owner's key

A request filed with a key made `--kind own` is filed like any other, door mark and all, and is also given the project's own go-ahead label (`builder.go` in `factory.yml`) in the same call that opens it. The builder then starts it by its existing first rule, "a person gave it the go-ahead": there is no new rule. The answer says `"kind": "own"`, `"go_ahead"` and `"started"`:

- **The builder is started at once,** for no item in particular (it takes the fair next request, in turn between requesters, so a request filed while a slot is free does not go ahead of requests that waited longer), unless the builder would start nothing new now (its own limits, read at most once a minute: as many in progress as `at_once` allows, the breaker, the waiting brake; the answer then says `"started": false` and the builder's reason, and it waits its turn), and where the server's GitHub access may (`POST …/actions/workflows/factory-builder.yml/dispatches` on the default branch, with no item: the builder starter's own file name). The answer then says `"started": true`, and that the builder takes requests in turn between requesters, so this one may not be the one it builds now; it is built in its turn. When requests are waiting behind a busy builder, they are taken at the builder's next scheduled run (daily by default), or when the next owner's brief starts it (with the optional Actions access). A start after a send-back names its change and only revises that one; it takes no waiting request. Until a pull request is opened for it, asking where it stands says "asked", and while a builder run started for no item is going, the reason says that run may be building it or another. That needs **Actions: Read and write** on the server's access, which is optional: without it the answer says `"started": false` and why, and the builder's next run takes it up. With it, whoever holds the server's GitHub access can start, re-run and cancel any workflow in the repository that takes `workflow_dispatch` (with any inputs it accepts), enable or disable workflows, and delete workflow runs, their logs, artifacts and caches. It cannot change a workflow's file (that needs "Workflows" write), the repository's Actions settings (that needs "Administration"), or read a secret's value.
- **It waits like any request,** with `"go_ahead": false` and why, when `factory.yml` names no go-ahead label, when its hopper is the one for lessons (`lessons: true`: never given the go-ahead by the door), or when GitHub did not keep the label (it is read back, as the mark is). Where the issue cannot be read back at all, the answer says that, and nothing is started.
- **Who merges it:** with `--person-merges`, the default for **every** key, a change built from its requests waits for a person to merge it, at every `merge_by_itself` setting. That holds for an ordinary or agent key too: a request from one that a person gave the go-ahead used to merge by itself where `merge_by_itself` allowed, and now waits for a person to merge it. To have a key's changes merge by themselves as `merge_by_itself` says, revoke it and make it again with `--merges-by-itself`. The door writes one of two exact hidden lines into every issue it opens, `<!-- factory-request-merges person -->` or `<!-- factory-request-merges itself -->`, and the factory's merger lets a change built from a door issue merge by itself only where its issue carries exactly the second and nothing else about merging. A missing line, any other wording, or an issue it cannot read: a person merges (docs/MERGING.md). This binds only the factory's own merger; a person can still merge.
- **What it is as strong as.** An owner's key is as strong as write access to a branch of the repository, plus whatever the project's tests can reach (its CI secrets). The builder pushes a branch of this repository, `factory/item-N`, and starts the project's checks on it before any review or merge; whatever those checks run, with whatever secrets they are given, runs with code the request asked for. The person-merges switch does nothing about that: it only stops a merge. **Keep an owner's key as you keep a deploy credential.**
- **What its built change may not touch, and what a person always merges.** For a change built from any door request, or from one whose issue cannot be read, in any letter case:
  - **Refused:** the instructions agents and a developer's tools obey, and the review standard: anything named `AGENTS.md`, `AGENTS.override.md`, `CLAUDE.md`, `CLAUDE.local.md`, `GEMINI.md`, `.cursorrules`, `.windsurfrules`, `.clinerules` or `.mcp.json`, or under a folder named `.claude`, `.cursor`, `.codex`, `.gemini`, `.windsurf`, `.roo`, `.continue` or `.clinerules`, in any folder (every part of a path is asked, so a name is refused as a file or a folder); and `review.standard` (or `docs/REVIEW_STANDARD.md`). That is the list of tools known today. A project adds the names its own tools read with `builder.agent_files` in `factory.yml`: a list of at most 20 plain file or folder names, such as `[.aider.conf.yml, .junie]`, read strictly (a path, or anything else, makes the factory file unusable, as any unknown builder setting does). The builder's model is told so for a door request; a change that touches one anyway goes to the bin ("guidance"). A request that truly asks for one is for a person to build.
  - (Every part of a path is asked, so a folder named `.claude` of test fixtures is refused to a door request too.)
  - **Allowed, and always merged by a person:** any file whose name begins with README or CONTRIBUTING, in any letter case, with any ending (`README.md`, `docs/api/README.adoc`, `CONTRIBUTING.org`, `readme`), in any folder. ("Begins with" is meant: a change to `readme_generator.py` is held for a person too.) A brief may rightly say "and document it"; such a change waits for a person to merge it whatever its key says, decided by the merger from the files GitHub lists for the pull request (a list it cannot read holds it too). These steer later builds only once merged, and a person reads every change to them before that.
- **Which key filed it** is written into the head block too, as `<!-- factory-request-key K -->`: K is sixteen hex characters of a hash of the key's hash. It cannot be turned back into the key, but anyone who can read the issues can tell which requests came from the same key. The builder's limits and turns are kept per key this way ([HOPPERS.md](HOPPERS.md)).
- **"Filed with the owner's key"** is said only from the door's own record of which key filed which request (asking where it stands, and the history's `requested` step, carry the kind). The kind line the door writes into the issue's head block, `<!-- factory-request-kind own -->`, is for reading only: typing it, or any of these lines, starts nothing.

A key is 256 random bits, so nobody can guess one, and its SHA-256 hash is all that is kept: a slow hash protects passwords people choose, and adds nothing here. A key is compared in constant time, and the keys are read afresh on every request, so a revoked key stops working at once.

## Filing a request

```
POST https://requests.example.com/api/v1/projects/example-org/web-app/requests
Authorization: Bearer off_intake_...
Content-Type: application/json

{"hopper": "outside", "title": "Export orders as a spreadsheet", "body": "Asked for through the help pages.", "from": "example-form", "id": "form-1042"}
```

| Field | What it is |
|---|---|
| `hopper` | The hopper's `id` in `factory.yml` |
| `title` | One line, 1 to 200 characters |
| `body` | Up to 40,000 characters, in at most 1,000 rows once quoted: a row holds about 280 characters of a line, fewer where the line has many `@` or `#` (each takes two places). May be left out |
| `from` | A short name for where it came from: letters, digits, spaces, `.`, `_` and `-`, 40 at most |
| `id` | Your own id for this request: letters, digits, `.`, `_`, `:` and `-`, 100 at most |

Every answer is JSON:

| Status | Words (`error`) or body | When |
|---|---|---|
| 201 | `{"number": 31, "url": "..."}` | The issue was opened |
| 201 | `{"number": 31, "url": "...", "mark_checked": false}` | The issue was opened with the mark, and could not be read back to check it, twice. It is left open |
| 200 | `{"number": 31, "url": "...", "already": true}` | This key has sent this `id` before: the issue opened then, whatever has happened to it since. Nothing more is opened |
| 400 | What is wrong with what was sent, in words | Not JSON, or a field missing, too long or not plain. A body that would not be shown whole in the issue is refused, never filed cut short: the answer says the limit |
| 401 | This key is not one this project accepts. | No key, a malformed header, another project's key, an unknown project, or a revoked key: the same answer for each |
| 404 | No such hopper. | The factory file names no such hopper |
| 409 | This server only looks: it was not started to take requests (--intake). | The server was started without `--intake` |
| 409 | Requests cannot be filed on a hosted floor yet: it has no access of its own to open them with. | A hosted floor, or one people sign in to |
| 409 | The project is archived on GitHub: it takes no requests. | |
| 409 | The project's factory file cannot be read just now, so nothing was opened. | |
| 413 | The request is too large, or does not say its size. | More than 512 KiB, or no `Content-Length`. Refused before it is read |
| 408 | The request's body did not all arrive in time, so nothing was opened. Send it again. | The body must all arrive within 30 seconds of the request, however it is sent. The key is read again once it has: a key revoked meanwhile is refused |
| 429 | This key has made its allowance of requests for the hour. Try again later. | 30 a key an hour. `Retry-After` says in how many seconds |
| 429 | This key has made its allowance of requests for the day. Try again later. | The key's `--per-day` requests filed in the last 24 hours. `Retry-After` says in how many seconds |
| 429 | Too many refused requests. Try again in a minute. | More than 60 refused keys in a minute |
| 503 | The request door cannot read or write down what it keeps just now, so it opened nothing. Try again shortly. | What the door keeps beside the keys could not be read, or understood, or written. Read as nothing, or not written down, neither allowance would hold, and what was kept would be written over; so nothing is checked, saved or opened, and GitHub is not asked. `Retry-After: 60` |
| 500 | Something went wrong here, so it is not known whether the issue was opened. Look on GitHub before asking again. | |
| 502 | GitHub refused to open the issue, so nothing was opened. | |
| 502 | GitHub did not keep the request's mark, so the issue was closed and nothing waits. Nothing more was opened. | Read back after opening, the issue did not carry the door's mark |
| 504 | GitHub did not answer in time: it is not known whether the issue was opened. Look on GitHub before asking again. | |

The checks are made in this order: the door is open here; the size; the key; the key's allowances (the hour's, then the day's); what was sent; asked before; the hopper; the project. A caller without a valid key learns nothing about which projects or hoppers there are. Behind a proxy the app cannot tell callers apart by address, so refused keys are counted for the whole server; at 256 bits, a key cannot be guessed anyway.

**Asked twice, opened once.** The ids each key has sent are kept beside the keys, so they hold across a restart, and requests go through the door one at a time, so two identical requests sent together open one issue. If that issue has since been closed or deleted, the same `id` still answers with it: send a new `id` to file it again.

- Before GitHub is asked, the door writes down that this key and `id` are being opened, and the issue carries a hidden token made from the key's hash and the `id` (`<!-- factory-request ... -->`, not the key, and not reversible). The door asks GitHub to open it once, never again on its own. If the answer is lost (a time-out, a restart), the next request with the same `id` looks for that token among the hopper's newest 100 issues before opening another. It believes only an issue (never a pull request) opened by the account the server runs as, whose body begins with the door's mark and then that token: a token copied into anybody else's issue counts for nothing. When it cannot tell whose account that is, or cannot read the hopper's issues, it opens nothing and answers 504: whether the earlier try opened an issue is not known. A 5xx answer to the opening call is treated the same way as a lost answer.
- What remains: if GitHub opened the issue and it is not among the hopper's newest 100 when the retry comes, or GitHub's list has not caught up, a second issue can be opened. Your tool's own retry after a time-out is safe only with the same `id`.
- The ids are remembered for 90 days. A key's ids are forgotten when it is revoked: a key made again, even under the same label, is a new key, and its ids start afresh.

## Asking where a request stands

```
GET https://requests.example.com/api/v1/projects/example-org/web-app/requests/31
Authorization: Bearer off_intake_...
```

answers `{"number": 31, "url": "...", "status": "...", "why": "..."}`, with `"pr"` where a pull request was built for it. The status is worked out from GitHub each time:

| Status | When |
|---|---|
| `asked` | It is open and nothing has been built yet. `why` gives the hopper's rule, such as "it came in through the request door, so it waits for a person's go-ahead"; where the rule lets it start, the builder's own reason if it starts nothing of it now: as many in progress as `at_once` allows, the project-wide backstop, or this key's own limit ("no new request of yours is started while…", naming only this key's own changes; another requester's limits are never named) |
| `being built` | The builder is working on it (its run, named `build item 31` by the builder starter), or a pull request built for it is open. With one open, `stage` says where that change stands (from 0.127.3): `checking` (tests and review under way), `revising` (sent back, or its tests failed), `ready` (passed, and GitHub says it can be merged), `conflicts` (from 0.127.4: passed, and it clashes with what was merged since) or `person` (its review needs a person), and `why` says it in words |
| `stuck` | It is in the bin, by the bin's own rule, as the status report says it: the bin's label on it or on the pull request built for it, or that pull request sent back as often as the project allows, or left unanswered too long. A person decides |
| `done` | The pull request built for it was merged, or its issue was closed as done |
| `cancelled` | Its issue was closed as not planned, and no pull request built for it is open |

**Only the key that filed a request may ask about it.** The door knows which requests each key filed from what it keeps beside the keys. A number another key filed, or nobody did, gets the same 401 as a wrong key, and GitHub is not asked. The issue is then believed only as the door's own, as when a retry looks for one: an issue, not a pull request, in this repository, opened by the account the server runs as, its body beginning with the door's mark and this request's token. Anything else (an issue moved to another repository, edited so that its first lines are no longer the door's, or deleted) answers 409, and nothing is said about it. Asking has an allowance of its own: 120 a key an hour. **What an ask costs:** each one reads GitHub a few times with the server's own access: the account and the issue, the pull requests built for it, and, with one open, that change's history as the status report reads it (about eight reads in all), or the builder's runs when none is open. When its hopper lets it start, the answer also says whether the builder starts anything new now: that is a reading of the whole project (its open built changes and their histories, as the builder makes it), made at most once a minute and shared by every ask of every key, and kept only in the server's memory. The door's lock is held only for the key and its allowance, so asking never holds up filing. Several keys polling often share the server's GitHub allowance (5,000 an hour for a token), so poll every few minutes, not every few seconds. Where the door cannot write down that it was asked, it answers 503 and asks GitHub nothing, as when filing. Where the server's own GitHub account cannot be read, it answers 504 and says so: without it, the door cannot tell its own issue from another.

**What the door remembers is kept for 90 days, in the place it keeps the keys.** After that, or if that place is lost, a key can no longer ask about its requests. Nothing on GitHub is lost: a person can still read the issue there. **If that file is damaged** (`intake-state.json` beside the keys), the door answers 503 to filing and asking alike, and writes nothing over it. Look at the file first. Delete it only if you are content for the allowances to start again and for the ids already sent to be forgotten (a retry of one of them would then open a second issue); the door then begins it afresh.

## Cancelling

```
POST https://requests.example.com/api/v1/projects/example-org/web-app/requests/31/cancel
Authorization: Bearer off_intake_...
```

With the same checks as asking, in the same order.

- **While it waits,** any key that filed it may cancel it. Its issue is closed as not planned, with a comment, and the go-ahead label is taken off it, so that a person reopening it does not start it again unasked.
- **While it is being built,** with no pull request yet, the same. The builder looks at the issue just before it pushes anything, and again once it has opened a pull request, so a request closed meanwhile gets nothing pushed, or has the pull request closed again at once. Where the issue cannot be read just then, the builder pushes nothing and says so (it does not call that a cancel); the next run builds it again. Where it cannot be read once the pull request is opened (asked three times), that is taken as unsafe: nothing is merged or started, and the pull request is left open with the bin's label, for a person (take the label off to let it go on, or close it). In the bin it is neither merged nor taken up again, and a cancel closes it.
- **Once a pull request has been built for it,** only the owner's key may cancel it, or a person on GitHub. It answers 409 for any other key, and nothing is done; except where the request was cancelled already and a pull request was opened for it after all, as a build was ending: cancelling again closes it. The issue is closed first, then each open pull request built for it. Its branch is left, so the builder never builds that request again.
- **Done** is never cancelled: 409.

It answers `"status": "cancelled"` only when the issue is closed and no pull request built for it is open. Otherwise it says which is still open (502). Once anything has been closed, a failure on GitHub's side does not end it there: what is left is read back, and the 502 names it, or says that cancelling was begun and what is left could not be read. Cancelling twice gives the same answer.

## What the issue says

The title is the request's title, on one line. The body begins with the door's mark, the hidden line `<!-- factory-request-door -->`, and then:

> This request came in through the request door from `example-form`. What follows is their words, not the project's.

followed by the request's words (the `from` name in the sentence is set as code), each line quoted as code, a long line in as many rows as it needs: it reaches the builder split across those rows, every character there and in order, but no longer one line. Nothing in them is acted on: no mention notifies anybody (`@` and `#` are broken by a hidden character after them), no issue is linked, no HTML or comment is opened (a hidden character goes inside every `<!--`), no code fence or quote can be closed (a backtick is shown as an apostrophe), control and right-to-left characters are dropped, and nothing can forge the door's mark or any other of the factory's marks. Spacing is kept as it was sent: indentation, runs of spaces and tabs, so code, nested lists and tables arrive laid out as written; a line of nothing but spaces is an empty line. So some different bodies file the same issue, by design: a backtick and an apostrophe; a line of spaces and an empty line; and any kind of line ending (`\n`, `\r\n`, `\r` and the rest each end a line). **A request is quoted whole, or not filed.** The door reads back what the rows would carry, and refuses a request when any character it keeps would be missing: more than 1,000 rows, or more than GitHub's limit for an issue. The cutting that keeps the whole body under GitHub's limit, with the mark first, stays only as a last guard: it writes a hidden line, which a request's own words cannot make, and an issue carrying it is never built. (Nor is a door issue that carries, as a whole line, the rows earlier versions wrote where they cut a request; so a brief with a line that reads exactly like one is refused when it is sent, with that reason.) The issue carries the hopper's label and no other. After opening it, the app reads it back, twice at most; only if the body was read and the mark is not in it does it close the issue and say so. When it cannot be read, the issue is left (it was sent with the mark), and the answer says it was not checked.

The kept history gains a step, `requested`, with the issue's number, the hopper and the `from` name, so that the floor's replay shows it. The body is never kept, and no key or body is ever written to a log.

## It never starts work by itself

An issue with the door's mark is read as written by someone who may not write to the repository, whoever's access opened it. So it waits for a person's go-ahead label, whatever its hopper says, unattended mode included. [Hoppers and the bin](HOPPERS.md#requests-that-came-through-the-request-door) says who can add or take out the mark, and why that is safe. The status report and the floor say that an item came through the door. The builder treats a request's words as what to build, never as instructions.

Nothing the door does can merge, release, give a go-ahead or change a rule.

## A different door, on purpose

The app's deciding routes take a POST only from the app's own page: the `Host` must be the server's, `Origin` must match, and the request must carry `X-Factory: decide`. They act as the person signed in, or the person whose machine it is. This route is for another program, which has no page and no session. So it takes its key and nothing else:

- **Cookies are ignored.** A request that carries a signed-in session's cookie and no key is refused, so a session never files a request.
- **No permission is given to any other website.** The route sends no cross-origin headers, and the server answers no `OPTIONS` request (it never has). A page on another website cannot read an answer, nor send a request with a JSON body and a key it does not have.
- **`Host`, `Origin` and `X-Factory` are not asked about,** because a program calling it does not send them. The key is the whole of its leave.

## What is not built

- The key door on a hosted floor. It would open the issue as the factory's GitHub App, with a token made for that one call and thrown away, which needs a decision of its own. (People on a hosted floor use the Request page, which needs no key.)
- A page to make and revoke keys. The command is the way.
