# The record of every step

A factory keeps one record of what happened to each change: when it was opened, what each station decided, when it merged. Dashboards and reports read that record and nothing else. Its form is the [event format](../spec/event-format.md): one JSON object for each thing that happened, one to a line.

For a change's own life and for the independent review, nothing new has to be stored to keep that record. GitHub already holds a dated history of every pull request, its commits and the statuses the review gate set. `factory.events` reads that history and writes it out as events.

That has three consequences worth knowing:

- **It can be made again at any time.** Lose the file and it can be written out again, apart from the few things GitHub itself stops keeping and the review events of a replaced commit that nobody reviewed (see "What stays the same between exports" and "What it cannot tell you" below).
- **It covers the past.** A repository that adopts Open Factory Floor today can write out the record of last month's pull requests.
- **It needs no secret of its own.** A token that can read the repository is enough.

**It covers test results, as they stand** (from version 0.18.0). Where the factory file has a `uses: checks` station, each commit of a change gets one event once every check the station requires has ended: passed, or failed with the names of the checks that failed. See [Test results](#test-results) for what that does and does not promise.

## Writing the record out

From inside your copy of Open Factory Floor at the version you use (`$FACTORY`, made as in step 2 of the [setup guide](SETUP.md)), with the copy's own Python: a plain `python3` stops with "No module named 'yaml'".

```
export GITHUB_REPOSITORY=OWNER/REPO
export GITHUB_TOKEN=$(gh auth token)
cd "$FACTORY" && .venv/bin/python -m factory.events export --limit 30 > events.jsonl
```

| Option | What it does |
|---|---|
| `--limit N` | The N pull requests changed most recently (default 30) |
| `--since TIME` | Leave out pull requests not changed since a UTC time, such as `2026-01-15T00:00:00Z` |
| `--pr N` | One pull request. May be given more than once |
| `--context NAME` | The name of the gate's status, if yours is not `independent-review` |

It reads `factory.yml` from the default branch for the review station's name, the automatic reviewer and the branch. When the factory file names a `branch`, only pull requests into it are read; with `--pr` the named pull requests are read whatever branch they are into. It makes a few requests for each pull request and one for each commit it reads statuses on (the head, and each earlier commit a review names), so a large export takes a while and counts against the token's hourly limit.

## What stays the same between exports, and what does not

Every event's `id` is worked out from GitHub's own id for the thing the event is made from: a status, or a pull request. Those never change and are never used twice. What an event says happened (its type, time, change, station, outcome and reason) is fixed with it, and nothing that can be edited afterwards is carried, so a pull request's title and base branch are not in the record; a reader that wants them asks GitHub by the pull request's number. Export twice and the same events come out with the same ids, so a reader that keeps one event for each id can be fed overlapping exports.

Nothing from the last minute is written, by the clock of the machine running the export. A second that is still going on has not shown everything that happens in it. The next export has what was held back, provided it reads that pull request. `--since` goes by the time GitHub last counted the pull request as updated, which can be a few seconds before the gate's status or a merge was written. Do not use `--since` as a "since my last export" marker set to the time of that export: an event held back then can be skipped for good. Overlap generously (an hour is plenty) and keep one event for each id, or use `--limit`.

`data.factory.requests` (the requests a merge closed, on `change.merged` and `shipment.landed`) is written only by `send` and `export --requests`, so an export without it gives the same event without that field. Three fields are read as they are at the time of the export and can differ between two exports of the same event: `factory`, which is the factory file's name for the group of repositories and can be edited there; `actor`, because an account can be renamed; and `evidence`, because a review record can be deleted (the gate is then named in its place) and every address changes if the repository is renamed or moved. `check` reports such a pair as an id used for two different events, which is what it is.

A later export can also gain events dated before ones it already gave, when a review record is posted for an earlier commit. Read by id, not by time.

A later export can lack events an earlier one had. The ways known: a head commit that nobody reviewed stops being read once a new commit replaces it, so the wait recorded on it is in an export taken then and not in one taken after; a force-push removes commits from a pull request; GitHub keeps only the last time a pull request was closed, so an earlier close of one that was reopened is gone; a deleted or edited review record takes with it the events of an earlier commit it was the only review of; a pull request that shares commits with another can stop listing them once the other has merged; and, when exporting the most recent pull requests and not named ones, a pull request can leave the list by falling outside `--limit` or being pointed at another branch.

The review station's name and the factory file's `building` (the repository's name as given in `GITHUB_REPOSITORY`, letter for letter, when the file gives none) are part of the ids. If either is changed, the same history comes out as new events with new ids, beside the ones an earlier export gave. Moving a repository to another owner changes `GITHUB_REPOSITORY`, and so every id, unless the factory file's `building` keeps the old name. Open Factory Floor's own repository moved to openfactoryfloor/factory on 5 December 2026 and its factory file names the new address, so every id in its exports changed then: an export kept from before shares no id with one taken after.

Events come out in order of time. Events of the same second on one commit keep the order in which GitHub recorded the statuses they are made from.

## What each event is made from

| Event | Made from | Its time |
|---|---|---|
| `change.opened` | The pull request | When it was opened |
| `change.updated` | Each commit on the pull request whose own date is after the pull request was opened | The commit's own date (see "What it cannot tell you") |
| `station.entered`, review | A gate status on a commit that says a review is awaited, when the one before it said something else | When the gate set it |
| `station.finished`, review | A gate status that says pass (`pass`), open findings (`sent_back`), no review needed (`skipped`), or could not decide (`error`). A pass by the automatic review alone, because [unattended mode](UNATTENDED.md) is on, carries `reason.code` `review.pass_unattended` | When the gate set it |
| `action.needed` | A gate status that says the automatic review passed and a person's review is also needed | When the gate set it |
| `action.cleared` | The next gate status on that commit that says something else | When the gate set it |
| `change.merged` | The pull request | When it merged |
| `change.closed` | The pull request, closed without merging | When it closed |

Where the factory file names a judge, the gate first sets a pending status saying the change is being judged. That status leaves no event: what the gate says next is what happened. If the run died there, nothing is recorded and the commit stays pending on GitHub.

The gate sets a status every time it runs. Several in a row that say the same thing are one event, so two findings records on one commit with nothing else between them are one `sent_back`.

A status in words the gate does not use becomes a `station.finished` with `pass` when its state is success, and a `station.entered` otherwise, and is marked (see "What it cannot tell you").

## Which statuses are read for a pull request

A status belongs to a commit, and a commit can be on more than one pull request: one closed and opened again as a new pull request, or one branch built on another with both into the same branch. The gate sets a status on a commit because it is the head of an open pull request, but GitHub does not keep which commit was whose head when, and its list of the pull requests a commit is on leaves many out. So a status is read as being about a pull request only when two things are known:

- **The commit was this pull request's head.** It is the head now, or a review record posted on this pull request names it. A comment belongs to one pull request, so that link is certain. Other commits on the pull request's list are not read at all. Whose record it is does not matter for this: GitHub reports an account's standing differently to different readers, and the record must be the same whoever exports it.
- **The pull request was open when the status was set,** from when it was opened to when it merged or was last closed.

What this leaves out, and where it can still be wrong:

- **An earlier head that nobody reviewed.** It has no review record, so nothing shows it was the head, and whatever the gate said on it leaves no event: the wait for a review, a "no review needed", an error, or a status in other words. A send-back or a pass comes from a review record, so those are kept for as long as the record is there.
- **An earlier head whose review record was deleted, or edited so that its first line is no longer a marker,** stops being read, and its events are not in later exports.
- **A review posted on the wrong pull request.** If anyone posts a review record on a pull request for a commit that is on its list but was only ever another pull request's head, that commit is read for it. On a public repository anyone can comment, so in a stack a passer-by can cause the lower pull request's review events to be written for the upper one as well. If that record is posted before the lower pull request's real review, its author is also named as the reviewer on the upper one's copy of the result. A passer-by cannot bring in a commit that is not on the pull request's list, cannot change an event's type, time, commit or outcome, and cannot touch a pull request that shares no commits with another. It changes nothing but this record: the gate does not count a passer-by's record.
- **A commit that became the head later.** Statuses set on it while the pull request was open, but before it became this pull request's head, are read for it.
- **Reopened after a successor.** If a pull request is closed, another is opened from the same head commit, and the first is later reopened, the first is read as open for the whole time and picks up what was said about the second while it was closed.
- **The same second.** A status set in the very second a pull request opened, merged or closed counts as inside its life, and so can be read for two pull requests on one head commit.
- **Just after the end.** A status the gate set a moment after a pull request closed or merged is not read for it.

When several open pull requests have the same head commit at the same time, the gate sets one status for the commit, for whichever of them is worst off, and names that pull request at the front. Such a status is read as being about the pull request it names and no other. This leaves three gaps, all on a shared head commit only:

- A status of success names none and is read for each of them, in the words written for one. A pull request that was reviewed and passed can come out as `skipped`, or the other way about. Both are successes.
- When two of them have findings, only the one the gate names gets a `sent_back`.
- With a very long base branch name the gate's description is cut short, and can be read as not the gate's words.

## What it cannot tell you

- **When a commit was pushed.** GitHub does not keep it. `change.updated` carries the commit's own date, which was set on the author's machine and can be anything; one dated in the future is not written until that time has passed. A commit made before the pull request was opened and pushed afterwards gets no `change.updated`, and when several commits are pushed together each gets one though only the last was ever the head.
- **Commits a force-push removed.** They are no longer listed on the pull request, so neither they nor what was decided about them appear.
- **A review of a commit that had already been replaced.** The review station's events come from the statuses the gate set. If a new commit arrived before the gate next ran, the gate never set a status for the review of the old one, and that review, a send-back included, leaves no event. The count of send-backs here can therefore be lower than the count of findings records on the pull requests.
- **That an action or a wait ended, when the commit was replaced.** An `action.needed` or a review `station.entered` on a commit is closed only by a later status on the same commit. When a new commit takes over, nothing closes the old one; read a later `change.updated`, `change.merged` or `change.closed` as ending it.
- **Which record the gate counted.** The reviewer named on a `pass` or `sent_back` is the author of the newest record with that verdict posted before the gate's status. A record from an account the gate does not count, posted between the real record and the gate's status, would be named in its place. That gap is usually a few seconds; it is longer when the gate's answer goes away and comes back (findings, then an error, then findings again), because the later status is the one read.
- **Who an account is.** `person` means an account that is not a bot. An agent working through a person's login looks the same.
- **That a status is the gate's.** A status is not signed. Anyone who can write to the repository can set one under the gate's name. A status in the gate's words is read as the gate's. A status in other words, in any state, on a commit that is read is still recorded, because it decides whether the pull request can merge, and it is marked: `reason.code` is `review.status_unrecognised` and `data.factory.unrecognised_status` is true. A gate status set at a time when the factory file had no review station is read the same way.
- **Who really reviewed.** A review's `actor` is the account that posted the record, unless the record's marker says `by=agent`: then it is `{"kind": "agent", "via": the account}`, an agent working through that account. That is the record's own word, read as the record stands now, and nothing proves it. The automatic reviewer's `actor` has an `id` (its account) and no `via`.
- **What the factory file said in the past.** The review station's name and the automatic reviewer are read as they are now, and applied to the whole history. If the automatic reviewer is no longer named, its past records are shown as a bot's (`system`), not an agent's.
- **Very large or very busy pull requests.** GitHub lists at most 250 commits of a pull request. On one commit, the newest 1,000 statuses (under every name, not only the gate's) are read; on one pull request, at most 10,000 comments. Past those, events are missing and nothing says so.
- **An earlier close.** GitHub keeps only the last time a pull request was closed, so one that was closed, reopened and closed again has one `change.closed`.
- **Sorting onto lines** (`change.sorted`), and the staging station. Releases are covered: see below.

The names in an event (a login, a station's name) come from GitHub and the factory file. A reader that shows them must treat them as text.

## Checking events

```
.venv/bin/python -m factory.events check < events.jsonl
```

It reads events on standard input and says what is wrong with each line against the spec's required fields and closed lists, and whether an id was used for two different events. It ends with a count, and fails when there is any problem. It is for anything that writes events, not only this exporter. It does not check everything the spec says: not that a `shipment.started` names its actor or what `carries` holds, for instance, nor anything about what an event means. A time with a leap second (`:60`) is refused.

## Sending events out

From version 0.110.0 the factory can send each event, as it happens, to places you name: your own code, a database, Zapier, Make or n8n. Name them in `factory.yml`:

```yaml
events:
  - sink_secret: FACTORY_SINK_OPS           # the name of a secret that holds the address
    sign_with: FACTORY_SINK_OPS_KEY         # optional: the name of a secret that holds a key to sign each message with
    only: [action.needed, shipment.held, shipment.landed, shipment.rolled_back]    # optional; left out, every event
  - sink: https://events.example.com/factory    # an address that is safe to publish
```

A webhook's address is often a secret in itself (whoever has it can post to you), and a factory file in a public repository is read by everybody. So give the address as the name of a secret (`sink_secret`) unless it is safe to publish. Many services put the secret in the address itself, as a long token in its path or query: such an address written under `sink:` is accepted (nothing can tell it is a secret), and anyone who can read the file can post to it. Then:

1. Add **one** repository secret, `FACTORY_EVENTS` (Settings, Secrets and variables, Actions), holding a `NAME=value` line for each name the entries give, such as `FACTORY_SINK_OPS=https://hooks.example.net/...` and `FACTORY_SINK_OPS_KEY=...`. One secret carries them all because the factory's shared workflows can only be handed secrets of names fixed in advance.
2. In your copies of [starter/factory-gate.yml](../starter/factory-gate.yml) and [starter/factory-reviewer.yml](../starter/factory-reviewer.yml), keep (or add) the line `events: ${{ secrets.FACTORY_EVENTS }}` under `secrets:`, and pin them to 0.110.0 or later.
3. Copy [starter/factory-events.yml](../starter/factory-events.yml) to `.github/workflows/factory-events.yml` and fill in the version: the sweep.

Nothing else changes: with no `FACTORY_EVENTS` secret, the jobs' send step ends at once having read nothing and said nothing; with no `events:` sinks, nothing is sent.

**Two ways an event is sent.**

- **By the job that made it, at once.** The gate's job and the reviewer's record job end with a step that sends the events made from the gate's statuses that this run set (a review awaited, passed, sent back, a person needed, cleared), and nothing else. Every status the gate sets names its run as its page. Two seconds after the status (so that the second it was set in has passed), the step reads only what those events are made of: the pull request, its head commit's statuses and its comments, which is four requests with the factory file, however many commits the pull request has. No commit list and no test results are read (the gate's job may not read checks). Each request is made once, never again after a refusal or a failure, waits at most five seconds at a time, and none is begun after 15 seconds. It keeps the events whose status names this run, and sends those. That is the last-minute rule answered for these events: the job wrote the status itself, so it does not have to wait to see it. Where it cannot be sure GitHub's lists are complete, it leaves the event to the sweep rather than send something the record may not hold: an event that another run's status on the same commit came less than a minute before (what this event says depends on that one); a pass or a send-back for which the review record is not yet in the comments read (the gate set it because it read one, so the list is behind, and the event would name the wrong reviewer); a pull request whose statuses or comments run past two pages; and every event when the run is attempted again (GitHub gives an attempt the same run, so what the first attempt sent cannot be told). One case it cannot see: another run's status set a second or two before this one and not yet listed; the event could then say what the record, read later, folds into that one. It sends each event once, by construction, keeps no memory, and leaves a notice on its job naming the ids each sink took.
- **By the sweep, once a day, and after each release.** The sweep (`starter/factory-events.yml`) writes out the events of the 30 pull requests changed most recently and of each line's recent releases, as `export` does, learns from the jobs' notices what they sent, and sends each event a sink has not yet taken. So the sweep sends what no job sends itself (releases, holds, undos, merges, closes, test results, a pull request opening, the gate's daily corrections) and what a job could not send (a sink that was down, a run attempted again). The same can be done from your own machine, with the secrets in the environment under their names (or in `FACTORY_EVENTS`): `.venv/bin/python -m factory.events send`. `--pr N` sends one pull request's events and no releases, `--limit N` changes the 30, and `--keep PLACE` says where the memory below is kept (a whole path to a directory, or `s3://BUCKET/PREFIX`; your cache directory when left out).

**Releases: when the run has finished.** A release's events are written from its run once the run has ended (the record reads the run's outcome), and a step of a run is always inside a run that has not ended: a job could only send a guess, under the id the record later gives the true event. So the sweep's workflow also starts when a release or watch workflow run has finished (`workflow_run`). That run first asks whether any release event is waiting to be sent. If none is (nothing was released, held or undone), it ends at once. If one is, it waits until the newest is a minute old (at most 90 seconds), because the record holds back the last minute, as GitHub's lists can run a little behind; then it sends the release events and nothing else. A held release, a release live and an undo are therefore told about two minutes after the run ends, exactly as the record has them. List under the starter's `workflows:` the `name:` of each workflow factory.yml's lines name as `workflow:` and `watch:` (the starter's own are `release` and `release-watch`); a project with several lines lists every line's, and one run sends every line's events. Never list the gate, the reviewer or the builder. **Runs a workflow's own token started** (from version 0.114.0). GitHub starts no `workflow_run` for such a run: the watch that a release starts itself (`release-watch-start.yml`), and a release the batching timer starts. So the starter release and watch workflows end with one more job, `tell`, which starts the events workflow itself (`workflow_dispatch` of `factory-events.yml`, on the default branch), handing it the run's own id; the events workflow waits for that run to finish (ten minutes at most), then sends the release events as above.

- **When:** only after a run a workflow's own token started (a run a merge or a person started is followed already), and only when it did something worth telling: the timer's release released or held, or the watch found the live system unwell (it undid the release, or could not). Not after a watch that found all well, nor a run with nothing to release. Nor after a timer's release that failed before the gate (in staging, say): that failure is told by the next sweep. It does nothing when `factory.yml` names no sink, and says so when there is no events workflow.
- **The permission:** the `tell` job alone has `actions: write` (to start a workflow) and `contents: read` (to read `factory.yml`). The job that releases, and the watch, keep their tokens as they were. It starts only `factory-events.yml`, by that fixed name, and hands it nothing but the run's id. The events workflow has no `actions: write` and starts nothing, so nothing loops. `actions: write` would also let that job's token cancel or re-run runs, start other workflows and delete caches; the code it runs (pinned, like every factory job) does none of that.
- **How the release and the undo are read when it ends badly:** each of its steps may fail without failing the job, and each has a time limit of two or three minutes. The job can still end otherwise than in success (cancelled, out of time, or its machine lost), and GitHub then does not call the whole run a success. The factory passes over that job, by its fixed name `factory-events-start`, wherever it reads how a release or watch run ended: the gate's last release, the record (landed, failed, undone) and the watch count such a run as they would without it. On GitHub's own page the run still shows as not a success. It does so only when it has read every job of the run (fewer than one full page of 100); otherwise GitHub's word stands. The scheduled sweep stays the net. The job name `factory-events-start` is the factory's own: never give a job of your own that name, or how it ended would be passed over too.
- **The cost:** one more short job in such a release or watch run, and one events run for it, which waits for the run to finish (a minute or two on a private repository).
- **To have it,** copy the new `starter/factory-release.yml`'s `tell` job into your release workflow, the new `starter/factory-release-watch.yml`'s `tell` job into your watch workflow, and the new `starter/factory-events.yml` (it takes the run's id as an input), all pinned to 0.114.0 or later. Without them nothing changes: those runs are told by the next daily sweep. An older events workflow that takes no input is not started (`tell` says so).

A hold also opens an issue on GitHub at once, as it always has. The builder's own event (the pull request it opened) is left to the sweep: its run is not named on anything the event is made from.

**What it costs.** In a job: two seconds' wait, a few requests to GitHub, and the sends, inside a job that is already running; usually no billed minute more. On a private repository the daily sweep is about 1 to 2 billed minutes: about 30 to 60 minutes a month, whatever happens, with merges told up to a day late. Four times a day (`"47 */6 * * *"`, the default before 0.122.0) is 120 to 240 ([every cost](COST.md#minutes)). After a release or watch run: about 2 minutes when it released, held or undid something, and 1 minute (the least GitHub bills for a job) when there was nothing to tell.

**What is sent.** One HTTPS POST for each event and each sink. The body is the event, exactly as `export` writes it (without the line's end), and nothing else: no code, no diff, no title, no token. The headers:

| Header | Value |
|---|---|
| `Content-Type` | `application/json` |
| `X-Factory-Event-Id` | The event's `id`. Use it to keep one copy of each event |
| `X-Factory-Signature-256` | Only when the sink names `sign_with`: `sha256=` and the HMAC-SHA256 of the body, keyed with the secret's value as UTF-8, in 64 small hex digits |

**Checking the signature.** Compute the HMAC-SHA256 of the body exactly as it arrived (the raw bytes, before any JSON parsing), with the same key, and compare it with the header using a constant-time comparison (`hmac.compare_digest` in Python, `crypto.timingSafeEqual` in Node). Refuse the message when they differ, then read the body. A key must be at least 32 characters; make one with `openssl rand -hex 32`. The signature says the message came from something that holds the key; it carries no time, because a message sent again is the same event with the same id, which a receiver keeps once.

<!-- worked example -->
A worked example, with the invented key `an-invented-key-for-this-example-only-0042`. This body:

```json
{"spec":"factory.event/0.1","factory":"example","building":"example/shop","line":"api","id":"5f0c3a9e1b7d4c2a8e6f1d3b9a7c5e2f","time":"2026-01-15T12:45:15Z","recorded":"2026-01-15T12:47:00Z","type":"shipment.held","carries":[11,12],"evidence":"https://github.com/example/shop/actions/runs/1","data":{"commit":"3f9c2ab13f9c2ab13f9c2ab13f9c2ab13f9c2ab1","run":97},"reason":{"code":"gate.hold","text":"The release gate held this for a person"}}
```

arrives with

```
X-Factory-Event-Id: 5f0c3a9e1b7d4c2a8e6f1d3b9a7c5e2f
X-Factory-Signature-256: sha256=093d32170b29eca00bc3d8d2cb1ac68c5f45e9fb2404cfd4ebece4fa9dba8cee
```

and `printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$KEY"` gives the same 64 digits.
<!-- end of worked example -->

**Sent once, or at least once.** The jobs send only their own events, once each, and the sweep is told what they sent by the notice each leaves (`factory-events-sent`, naming the run and, for each sink, the ids it took). Before it sends, the sweep reads the notices of the runs that made an event some sink has not taken (the newest 60 of them, two or three requests each), and counts a notice only when it is signed (an HMAC-SHA256 under a key worked out from `FACTORY_EVENTS`, which only the factory's own steps hold) and only for events that run made. Anything else that can write an annotation on a run (a pull request's own workflow, another app) cannot sign one, so a forged notice never stops a send: an unsigned or wrongly signed one is ignored, and the worst a missing one does is send an event again, which a receiver keeps once. A sweep without the secret reads no notice at all. Changing `FACTORY_EVENTS` makes the notices signed before it count for nothing, with the same harmless repeat. Each sweep works the events out afresh, so the sweep keeps a small memory of which event ids each sink has taken, and sends only the rest. An id is written down only when the sink answered 2xx. In the starter that memory is a small file carried from one run to the next by GitHub's own cache, and the workflow runs one at a time, so two runs never start from the same memory. The memory is kept as the run goes: every 25 events, after each sink, and on the way out when the run is stopped (cancelled, or out of time: GitHub sends a signal first, and the starter keeps the cache even then). What can still make an event arrive twice: a run whose process is killed outright, which repeats at most the 25 events sent since it last kept the memory; a run whose machine is lost, so that the cache is not kept at all, which repeats what that run sent; and a memory that is lost (GitHub drops a cache not used for seven days; the sweep runs daily and keeps it in use). With no memory, nothing tells a lost one from a first run, so both are treated alike: each sink is sent every event the look-back holds, with the same ids as before. The run says it found no memory, and so does the status report. Repeats are harmless by the event format's own rule: keep one event for each id.

A sink named for the first time is sent what the look-back holds then: the recent history, at most 300 events a run, oldest first. An event more than 60 days old is never sent, and the memory forgets ids older than 70 days. The memory holds event ids and times, and for each sink the name of its secret or a hash of its written address: never an address or a key, nor anything worked out from an address held in a secret. So **a sink is known by its secret's name**: put a new address in the same secret and it is the same sink, which is sent only what it has not taken, with no look-back. To have a new address sent the look-back, give it a secret of a new name. On a public repository anyone who can open a pull request can read the cache; nobody but a run on the default branch can write the one the starter reads.

**When a sink fails.** Each event is tried three times, five seconds at most each, with a pause of a second and then three between. A sink that times out, cannot be reached, or answers 408, 429 or 5xx each time is then left for this run, and the next run sends it what it missed. A redirect is never followed, and counts as a failure; so does any other answer that is not 2xx, without being tried again. The step still succeeds: nothing in the factory waits on a sink, and the workflow that sends is one nothing else waits for. The run leaves a notice for each sink that failed, naming it by its secret's name or by its place in the list (`entry 2`), with when and why, and [the status report](STATUS.md) gives the newest successful run's notices under "Sending events". The same goes for a sink that cannot be sent to at all: its secret is not given to the step, its signing key is shorter than 32 characters, or its entry or address is refused. When the newest run of the workflow did not succeed (it failed, ran out of time, or was stopped while it ran), the report says so first, and when the last one that did ended. A run that was only waiting and was replaced by a newer one is not counted. That costs the report one request, and one or two more when the newest runs did not succeed.

**A time limit.** A run stops beginning new sends nine minutes after it started (reading GitHub counts), and leaves the rest for the next run, as it does past 300 events to one sink; it says how many it left, and so does the status report. One event to one sink takes at most 34 seconds (three tries capped at ten seconds each, and the two pauses), so a send is begun only while 34 seconds remain, and the run's sending ends by nine minutes. Without the limit nothing would bound it: ten sinks, 300 events each and a sink that takes three seconds an event is two and a half hours. With it, the sweep's job is a minute or two to set up and keep the cache, and nine minutes at most: inside its 15. In a job: reading ends by 20 seconds after the step starts (nothing begun after 15, each wait at most five), no send is begun that could end after 30 seconds (one try, at most ten seconds), and GitHub stops the step at one minute whatever happens.

**What is refused.** An entry with any key but `sink`, `sink_secret`, `sign_with` and `only`, with both or neither of `sink` and `sink_secret`, a secret's name that is GitHub's own (it starts `GITHUB_`, `RUNNER_` or `ACTIONS_`), an event type `only` does not know, the same sink twice, and more than ten sinks. An address that is not `https://`; one with a user name or password before its host, or a `#` part; and one whose host is `localhost`, an address on the machine itself, a link-local address (where cloud machines answer questions about themselves, such as `169.254.169.254`), a multicast, reserved or unspecified address. A private address or an internal name is allowed: on a factory you run yourself the runner and its network are yours, and anyone who can change the factory file could change the workflows that run there anyway. Names are not looked up to check where they lead; a hosted service that sends for its customers must refuse its own network when it connects, which is not done here. An event whose `id` holds anything but letters, digits and `. _ : -` is not sent, so an id cannot add a header. No address, key or body is ever printed, put in a notice or kept: a refusal names the sink and says what is wrong in fixed words.

**Who can do what through it.** The secret goes only to steps that run the Open Factory Floor version you pinned, in jobs that run the default branch's copy of their workflow and never check out or run a pull request's code:

| Job | Started by | Runs | Holds the secret |
|---|---|---|---|
| The gate (`factory-gate.yml`) | `workflow_run` after the pull request workflow, a comment, or by hand; the sweep on a schedule | The factory's code; reads the pull request through the API | Yes, in its last step only. It does not send on a schedule or by hand (the daily sweep) |
| The reviewer's `record` job | `workflow_run`, or by hand | The factory's code; never the model's credential, never the pull request's code | Yes, in its last step only |
| The reviewer's `find` and `review` jobs | the same | `review` runs the model on the diff as text | No |
| The release, the watch, the builder | a push, by hand, a schedule | Your own release and check scripts; the builder's model | No: they do not send (above) |
| `factory-pull-request.yml` | `pull_request`, a fork's copy on a fork's pull request | Nothing | No, and nothing there ever may |
| The sweep (`factory-events.yml`) | a schedule, by hand, and `workflow_run` after a release or watch run (the default branch's copy of itself; nothing the finished run says is used) | The factory's code | Yes, in its send step |

The step that sends in a job comes after everything that matters there, is `continue-on-error`, and is stopped by GitHub after one minute (it reads GitHub four times, never asking again, and stops beginning sends after 30 seconds, one try of at most ten seconds each): its failure, a sink that is down, or its being stopped leaves the job's conclusion as it was. A pull request, from a fork or from a branch, cannot change these workflows or `factory.yml` (both are read from the default branch), cannot run its own code beside the secret, and cannot see it. A comment, from anyone, that holds or held a review record starts the gate, whose step then sends only what that run set. A notice claiming a job sent something counts only when signed with a key only the factory's steps can work out, and only for that run's own events; an unsigned or forged one is ignored. What a pull request does is part of the record (it was opened, by whom, what the review said), so it is sent, as everything else in the record is. Whoever can change `factory.yml` on the default branch can choose where events go, which is why that file always needs a high-risk review.

## Plain words, for a channel

From version 0.111.0 a sink may ask for one plain sentence in place of the event, for a channel people read (Slack, Google Chat, Mattermost):

```yaml
events:
  - sink_secret: FACTORY_SINK_CHANNEL
    as: text                      # one sentence for each event; left out (or json), the event itself
```

The body is then exactly `{"text": "<one sentence>"}` and nothing else, with the same headers as any sink: `X-Factory-Event-Id`, and with `sign_with` the signature of that body.

**Which products take this body as it is.** Checked against each product's own documentation on 10 December 2026, on the pages linked. No product has code of its own here.

| Product | Takes `{"text": ...}` as it is? |
|---|---|
| [Slack incoming webhooks](https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks) ([formatting](https://docs.slack.dev/messaging/formatting-message-text)) | Yes: the documented body is `{"text": "Hello, world."}`, with `Content-Type: application/json`. A plain address in the text is made a link |
| [Google Chat incoming webhooks](https://developers.google.com/workspace/chat/quickstart/webhooks) | Yes: the documented body is `{"text": "..."}` |
| [Mattermost incoming webhooks](https://docs.mattermost.com/developers/integrate/webhooks/incoming) | Yes: `{"text": "..."}` with `Content-Type: application/json` |
| [Microsoft Teams (Workflows webhooks)](https://learn.microsoft.com/en-us/microsoftteams/platform/webhooks-and-connectors/how-to/add-incoming-webhook) | Not as it is. Office 365 connectors, which took a plain text body, were retired in May 2026. A Workflows webhook posts Adaptive Card or MessageCard payloads; a workflow you build yourself can read the `text` field and post it |
| [Discord webhooks](https://docs.discord.com/developers/resources/webhook) | No: the message goes in `content`, and a body with none of `content`, `embeds`, `components`, `file` or `poll` is refused |
| Zapier, Make, n8n | They take any JSON. Use the event itself (no `as`) to have every field, or `as: text` for a sentence to pass on |

**What a channel is sent.** With no `only`, a text sink is sent what a person must act on and what they were waiting for, not every status. That is `action.needed`, `shipment.held`, `shipment.landed`, `shipment.rolled_back` and `change.merged`, and a release or watch that went wrong (a `station.finished` on a line that failed or could not tell). Waits for a review, passes, new commits and test results are left out: in a busy project they would drown the rest. `only` names exactly what is sent, except that the types below that say nothing are never sent. These are the sentences, with the numbers made up:

| Event | Sentence (followed by one link) | Sent with no `only` |
|---|---|---|
| `action.needed`, a person's review | Change #12 needs a person's review before it can be merged. Please review it. | Yes |
| `action.needed`, anything else | Change #12 is waiting for a person before it can go on. | Yes |
| `shipment.held` | A release on the api line is waiting for a person to release it: it carries changes #11 and #12. | Yes |
| `shipment.landed` | Release api-212 is live on the api line. | Yes |
| `shipment.landed`, closing a request | Release api-212 is live on the api line. Request #31 is live. | Yes |
| `shipment.rolled_back` | Release api-212 on the api line was undone: the live system was unwell after it, so the version before it is back. | Yes |
| `change.merged` | Change #12 was merged. | Yes |
| `change.merged`, closing requests | Change #12 was merged. It closes requests #31 and #32, which will be live once it is released. | Yes |
| `station.finished` on a line, stopped before the gate | A release on the api line stopped before the gate, so nothing was released. Someone should look at the run. | Yes |
| ...the release did not finish | Release api-212 on the api line did not finish. Someone should look at the run. | Yes |
| ...the undo did not finish | The live system was unwell after release api-212 on the api line, and the undo did not finish. Someone must act now. | Yes |
| ...there is no undo | The live system was unwell after release api-212 on the api line, and there is no undo, so it is still live. Someone must act now. | Yes |
| ...released again since | The live system was unwell after release api-212 on the api line, but the line had been released again, so nothing was undone. Someone should look. | Yes |
| ...the watch could not look | The watch could not look at the live system after release api-212 on the api line. Someone should check it. | Yes |
| `change.opened` | Change #12 was opened. | No |
| `change.closed` | Change #12 was closed without being merged. | No |
| `station.finished`, review passed | Change #12 passed review. | No |
| ...passed by the automatic reviewer alone | Change #12 passed review by the automatic reviewer alone, because unattended mode is on. | No |
| ...a status not the gate's | A status that is not the review gate's let change #12 pass. Someone should check who set it. | No |
| ...sent back | Change #12 was sent back by its review: it needs a new version. | No |
| ...the review check could not decide | The review check could not decide on change #12. Someone should look at its run. | No |
| ...the required checks failed | The required checks failed on change #12. | No |
| `change.updated`, `change.sorted`, `station.entered`, `action.cleared`, `shipment.started`, a review not needed, checks passed | Nothing: never sent to a text sink | |

**Only the factory's words.** A sentence is made of the factory's own words, numbers and one link, and nothing else. It never holds a title, a review's summary, a reason's text, a branch name, a check's name or an account's name. Those are other people's words, and they are never fetched to put in a sentence. An account's name is left out even where the event has one: in Slack an `@` or `<@...>` can notify people.
- A line's id (from the factory file) is shown only when it is letters, digits and `-`, and otherwise it is "a line". A release's id is the line's id and the run's number.
- The link goes to the project's own pages on GitHub, built from checked numbers: a change's page; a run's page, only when the event's own link is exactly a run of this project; otherwise the project's Actions page.
- So no character a channel reads as markup or a mention (`<`, `>`, `&`, `*`, `_`, `~`, `@`, `|`, a backtick) can appear outside the link. A test builds every sentence from events full of such characters and checks this.

**"Request #31 is live."** When a change closes a request in GitHub's own words, its `change.merged` event, and the `shipment.landed` event of the release that carries it, have the request's number in `data.factory.requests`. That covers `Fixes #31` in its description, or an issue linked to it by hand.
- The number comes from GitHub's GraphQL field `closingIssuesReferences` on the pull request, and counts only when GitHub's own record of the issue's close names this pull request or its merge commit as what closed it, in this repository. Nothing is read from the description itself.
- So a pull request's author can make the sentence name an issue of this repository that GitHub closed because their change was merged: the same issue GitHub itself says the merge closed.
- They cannot make it name an issue in another repository, an issue the merge did not close, or a pull request.
- An issue reopened since is not named: it is not done, whatever closed it once. The issue is read when the event is written, so one reopened after a channel was told is not taken back.
- `send` always asks for it; `export --requests` writes it too, and a plain `export` does not. It is one more request to GitHub for each merged change.
- **It needs leave to read issues.** GitHub's GraphQL API answers for an issue only to a token that may read issues, so the sweep's starter job has `issues: read`, and that is the only place it is needed: the gate's and the reviewer's jobs never write `change.merged` or `shipment.landed`. When the read is refused or fails, the field is left out and the sentence names no request; nothing wrong is said.
- The event's id does not change. An export with it and one without it give the same event with and without this one field: see [What stays the same between exports](#what-stays-the-same-between-exports-and-what-does-not).

**Said once, or not at all.** A JSON sink is sent an event at least once; a text sink at most once, because missing one is better than saying it twice.
- A text sink is never sent anything dated before it was named.
- With no memory of what was sent, it is sent nothing dated before the moment the last successful run of the sending workflow ended (nothing that run sent was dated later). When that cannot be read, nothing dated before now. The run says so in a notice, and the status report repeats it under "Sending events". What happened between that run's last-minute hold-back and its end may then be missed: missing one is better than saying it twice.
- Each sentence is written down in the memory before it is sent, and the memory is kept at once.
- A send that may have arrived (no answer in time, or the connection broke after it was made) is never tried again, by that run or any other. A send that surely did not arrive (the connection refused, a name that could not be looked up, or an answer of 4xx or 5xx) is tried again. A product that posts a message and then answers with an error would cause one repeat; the other choice would lose every message sent during an outage. It is tried again by the next run of the sweep, whether the sweep or a job made the try, as below.
- The job and the sweep never both say the same thing to a text sink. Before a job sends to a text sink, it leaves a signed notice, `factory-events-sending`, of what it is about to say, even when that is nothing. After its one try it leaves a second signed notice, `factory-events-unsent`, of what of that surely did not arrive (refused, an error answer, or not tried in its time). The sweep never says what the first notice lists, except exactly what the second frees. A doubtful send is never in the second. Without the second notice (the step was cut off), nothing is freed. Each kind of notice is signed with a key of its own, worked out from the secret, so a signed line of one kind copied under another kind's title is not believed; and a second notice frees only ids its run's first named.
- When the sweep can read no such notice for the run that made an event, it says nothing of that run's events to a text sink. That covers a run that was not read, could not be read, or whose step was cut off before it could leave one.
- So a status set by the gate's daily sweep, which sends nothing itself, is never told to a channel.
- **Give the gate and the reviewer the secret.** A channel hears that a change needs a person's review only from the gate's and the reviewer's own jobs, so both workflows must pass `events: ${{ secrets.FACTORY_EVENTS }}` (starter/factory-gate.yml and starter/factory-reviewer.yml do). When a text sink is named, and none of the runs of those jobs that the sweep reads left a sending notice, the sweep leaves a warning (`no-intent`), and the status report says "No review job has told a channel anything yet. If you expect it to, check that…". Only runs whose send step ran (not the gate's timed runs, whose step is skipped) and whose events came after the text sink was named are counted, and the words do not claim to know the cause: it may be a false alarm. When the runs read have no send step at all (a gate or reviewer pinned to a version from before 0.111.0), the sweep says that instead (`no-send-step`), and so does the status report.

## What is not built

- **The full history of a check.** The record has how each commit's required checks stand when it is written out, not every run there has been: see [Test results](#test-results). An earlier attempt at the full history was reviewed five times and set aside, because what GitHub keeps about a check run changes while it waits, when it is run again, and when a partial re-run copies it.
- **A workflow that runs the export for you.**
- **A dashboard.** A plain-words report of where things stand is built on this record: [how is the factory getting on?](STATUS.md)

## Test results

For each `uses: checks` station in the factory file, and each of the newest 30 commits of a change:

| What GitHub shows for the checks the station requires | What is recorded |
|---|---|
| Every one has ended, and all passed (or were skipped, or neutral) | `station.finished` for that station, `outcome` `pass`, `reason.code` `checks.pass` |
| Every one has ended, and at least one failed, timed out or could not start | `station.finished`, `outcome` `failed`, `reason.code` `checks.failed`, the failed names in `reason.text` and in `data.factory.checks.failed`; `evidence` is the first failed check's page |
| One is still waiting or running, was cancelled, or never ran | Nothing yet |

The event's time is when the last of the checks ended. A required name can be reported more than once on a commit: by two workflows (one started by the push and one by the pull request, say) and by a commit status as well. Every one of them must have passed for the name to count as passed, as the automatic reviewer reads them; within one workflow's runs, the newest run of the name is the one that stands. The page linked is the first failed one's.

What to know:

- **It is how the checks stand when the record is written out.** A check that is run again replaces the old one in GitHub's "latest" view, and gets a new id, so the next export has a new event in place of the old. A failure that was run again to a pass *on the same commit* is then no longer in the record. A failure put right by a *new commit* stays: the old commit keeps its failed result. A reader that keeps one event for each id, fed every export, keeps both.
- **A result from after the change was merged or closed is left out,** as is one from before it was opened.
- **Only the checks the factory file requires are read,** under the names it gives, from the file as it is on the default branch now. A change to that list changes what earlier commits are said to have passed.
- **The token must be able to read checks** (`checks: read` for a workflow's own token, with `statuses: read`). If it cannot, there are no test results and the rest of the record is as before.
- **A commit shared by two pull requests** (one branch built on another) has its result recorded for each: it is about the code, whichever pull request it was pushed for.
- It costs two requests for each commit read.

The status report says of an open change when its tests are failing on the present version, the record page shows a step for each result, and the connector tells them in a change's story. Where a change *stands* is still the review's word.

## Releases

    .venv/bin/python -m factory.events export --releases --limit 20

writes the release events of every line whose entry in the factory file names the workflow that releases it:

```yaml
lines:
  - id: api
    feeds: [api/**]
    workflow: release.yml        # the file's name under .github/workflows/
```

**Raise the gate's version first.** The release gate refuses a line key it does not know, and versions before 0.14.0 do not know `workflow`. If your release workflow pins an earlier `factory_ref`, move it to 0.14.0 or later before adding the key, or every release will stop at the gate with that message until you do.

Like everything else here they are worked out from what GitHub already holds: the runs of that workflow, read as the [release gate](RELEASE.md) itself reads them, by the jobs of Open Factory Floor's reusable workflow.

| In a run of the release workflow | Event |
|---|---|
| The gate held | `shipment.held`, with `reason.code` `gate.hold` |
| The run waited for its batch, before the gate ([batched releases](BATCHING.md)) | No event: the gate never answered. The reason is in the run's summary and a notice titled `factory-release-start` |
| The gate said nothing on the line needed releasing | No event. (Told by a step of the reusable workflow, `factory-nothing-to-release`, from version 0.14.0. A run made with an earlier version cannot be told from a release, and is written as one) |
| The gate said go | `shipment.started`. `actor` is a person when the run was started by hand, otherwise `system` |
| ...on a batch start (`batch` typed, [batched releases](BATCHING.md)) | The same `shipment.started`, with `actor` `system` as for a merge (never a person), `reason.code` `release.batch` and `data.started` `batch`. (Told by a step of the reusable workflow, `factory-started-as-batch`, from version 0.86.0) |
| ...only because [unattended mode](UNATTENDED.md) is on | The same `shipment.started`, with `reason.code` `gate.unattended`. (Told by a step of the reusable workflow, `factory-released-unattended`, from version 0.84.0) |
| ...and the whole run then succeeded | `shipment.landed`, at the time the run ended |
| ...and [the watch](WATCH.md) undid the release | `shipment.rolled_back`, `reason.code` `watch.undone` |
| ...and the watch failed some other way | `station.finished` for station `watch`: `failed` with `watch.undo_failed`, `watch.not_undone`, `watch.superseded` (the line had been released again, so nothing was undone), `watch.undo_held` (from 0.124.0: whether the release was still the one live could not be told, so nothing was undone), or `error` with `watch.lost` |
| ...and the run failed with no word from a watch | `station.finished` for station `release`, `failed`, `release.failed` |

When the line names a `watch` workflow of its own ([the watch](WATCH.md), "A workflow of its own"), the release run has finished before the watch ends. A release the watch then undoes is recorded as both: `shipment.landed` when the run finished, and `shipment.rolled_back` (or the `station.finished` above) when the watch ended, with the watch's run as `evidence`. The status report then gives the release before as the last one released.

A run in which the gate never answered gives nothing, with one exception: a run that failed before the gate, in which exactly one job failed and its name is plain, gives one `station.finished` with that job's name as `station`, `outcome` `failed`, `reason.code` `release.before-gate`, and `carries`. It has no `shipment`: nothing was released, and the gate goes on counting from the last release that landed. The status report calls it "stopped before the gate". In the same way a release that failed part-way names the one job that failed as its `station`, in place of `release`; the factory's own jobs (its gate, its watch) are never named this way. `shipment` is the line's id and the run's number (`api-212`). `evidence` is the run's page, and `data.commit` the commit.

**`carries`** lists the pull requests whose merges lie between the last release that landed and this commit, read from the first line of each commit (`Merge pull request #12 ...` or `... (#12)`). It is a best reading: a commit pushed without a pull request carries no number, a merge message someone rewrote is missed, and at most 250 commits are read. From 0.104.1 a run also carries every pull request that earlier runs of the same line carried and did not release (held by the gate, failed before it, or a release that did not end well), until a release lands or a run finds nothing to release. Before, on a line with no release yet, a hold followed by a release by hand credited the release with the newest pull request alone, and the earlier one stayed held for ever.

**What the watch concluded** is read from a notice it leaves on its job (`factory-watch`), which GitHub keeps beside the run. A watch from before version 0.14.0 left none, so a release it undid shows as `release.failed`.

What to know:

- **The reasons for a hold are not in the event.** They are in the issue the gate opened and in the run's summary; the event says only that it held, and links the run.
- **Only finished runs are read**, only their newest attempt, and only runs on the releasing branch started by a merge or by hand. A release still going on is not in the record until it ends.
- **One workflow, one line.** If two lines are released by one workflow file, a run is read for each of them, and what happened to one (its gate held, its production failed) can be written against the other. Give each line a workflow of its own to have them told apart.
- **What the oldest run read carries** is only its own commit's pull request: there is no earlier release in view to count from. So work merged before a line's first-ever run is credited to no release; and when the last release that landed is older than the runs read, only the runs read are counted from.
- **`data.run`** is the run's number. Put events of one line in the order of their runs, not their times, to see where the line stands: a run that was let go and then watched ends after a later run was held.
- **A notice can be written by any step of the job.** A step of your own that printed a notice titled `factory-watch` could say what the watch concluded. It changes the record, never a release.
- **`shipment.landed` is when the run ended**, which with a watch in the same run is after the watch, not the moment the release went live.
