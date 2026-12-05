# Batched releases

Without batching, every merge to the releasing branch starts a whole release: the staging pass, the gate, the live pass. When small changes come in quick succession, that is a lot of releases. Batching lets them travel together.

**Batching decides when a release starts. It never decides whether a release may go without a person.** Every change is still its own pull request, tested, reviewed and merged as before. Every release it starts goes to [the release gate](RELEASE_GATE.md), which judges everything since the last release, exactly as it always has.

From version 0.85.0. The batch start, `waiting` and `batch`, and one release at a time on a line, from 0.86.0. The timer from 0.87.0. What you see on the floor and in the status report, from 0.88.0. The timer's own token, and its refusal to start a release that would go unwatched, from 0.90.0. No token needed for a line whose release starts its own watch, from 0.91.0.

**Do not batch a line without the timer.** Without it, a batch is looked at only when something starts a run, and work can wait for days with nobody told ([the timer](#the-timer)).

## The setting

A line batches when its entry in the factory file has a `batch` block:

```yaml
lines:
  - id: api
    feeds: [api/**]
    workflow: release.yml
    batch:
      at_most: 8          # release once this many changes wait
      no_longer_than: 4   # hours the oldest change may wait
      alone: high         # a change at this level of risk is released straight away
      staging: together   # or `each`: every merge goes to staging, and the batch waits before going live
      hours:              # optional: when a release may start; left out, any time
        days: [mon, tue, wed, thu, fri]
        from: "08:00"
        to: "18:00"
        timezone: Europe/London
    stations:
      - gate:
          unattended: true
```

**Left out, nothing changes.** A line with no `batch` block is released on every merge, as before.

| Key | Meaning | Left out |
|---|---|---|
| `at_most` | A release starts once this many changes on the line are waiting. A whole number from 1 to 50 | 8 |
| `no_longer_than` | A release starts once the oldest waiting change has waited this many hours. A whole number from 1 to 168 (a week) | 4 |
| `alone` | A change at this level of risk or above is released straight away, with whatever is waiting. `high` or `code` (the levels the [review station](REVIEW_STANDARD.md) uses) | `high` |
| `staging` | `together`: the staging pass runs only when the release does. `each`: every merge goes to staging, and the batch waits before going live | `together` |
| `hours` | When a release may start. Left out, any time | any time |

`batch: {}` takes every default. The key with nothing after it (`batch:`) is refused rather than read as "no batching": it is more likely a slip.

**`hours`** needs all four of its parts:

- `days`: the days a release may start, each once, from `mon tue wed thu fri sat sun`.
- `from` and `to`: times of day in quotes, `"08:00"`. Without quotes YAML reads `18:00` as a number, and the file is refused. A release may start from `from` up to, but not at, `to`. `"24:00"` is allowed as a `to`, meaning the end of the day.
- `timezone`: a time zone's name, such as `Europe/London`, `America/New_York` or `UTC`. The days and times are that zone's own clock, so `"08:00"` means eight in the morning in summer and in winter.

**A window cannot cross midnight.** `from: "22:00"` with `to: "06:00"` is refused: on the days named it could mean the night after each day or the night before it, and the two differ. Keep a window within one day; end it at `"24:00"` or start it at `"00:00"` if it must touch midnight.

Anything else is refused: an unknown key, a number that is not whole, zero or less, too large, a day by any other name, a time that is not real, `from` the same as `to`, an unknown time zone. A factory file that is refused stops the line at the gate, as any setting the gate cannot read does, and the message says what is wrong.

## What waits

Merged changes on the line wait together. There is one batch for each line: everything merged since the line's last release that feeds it (`feeds`).

- **A change** is one commit on the branch's own line of history: a pull request merged by any of GitHub's three ways, or one commit pushed. A pull request merged by rebasing counts once for each of its commits, which only makes a release start sooner.
- **It feeds the line** when a file it changed matches the line's `feeds`.
- **When it was merged** is the time on its commit on the branch. For a pull request merged on GitHub, that is GitHub's own time of the merge.
- **The last release** is found exactly as the gate finds it ([how the last release is known](RELEASE.md#how-the-last-release-is-known)): the same code, from the release workflow's own runs.

## The first step of a release

The release workflow still starts on every merge. A new first step, before staging, asks one question: **should a release start now?** It answers two things:

- `staging`: run the staging pass now.
- `release`: go on to the gate, and from there to production if the gate says go.

| Who started the run | Answer |
|---|---|
| A merge, on a line with no `batch` block | Release now, as before |
| A person, by hand (typing `release`) | Release now, with everything waiting, **whatever the hour**. Starting it is the person's call |
| A merge, on a line that batches | Release now if the batch is due and it is inside `hours`. Otherwise wait |
| A batch start (`batch` typed), on a line that batches | Release now if anything is waiting and it is inside `hours`: it is due because it was asked. Otherwise wait |
| A batch start, on a line with no `batch` block | Go on to the gate, as a merge would |
| Anything else | Go on to the gate, as before, which holds it |

**A batch is due** when any of these is true:

- as many changes are waiting as `at_most`;
- the oldest waiting change has waited `no_longer_than` hours or more;
- something waiting is at the `alone` level of risk or above. That includes a change to the rules (the factory file, the review standard, the judge), so that the gate holds it for a person straight away;
- the release workflow has run 80 times since the last release (see [Limits](#limits)).

**Outside `hours`, a batch that is due waits** until they open: [the timer](#the-timer) then sends it at its first tick inside them, or the next merge does. A person's start is never limited by `hours`.

> **A risky change merged outside `hours` waits like any other.** A change at the `alone` level is released straight away only inside `hours`. Merged outside them, it waits with the rest until they open, and the timer's first tick inside them sends it. **If the timer is not wired, or is failing, nothing looks at it in between**: if nothing more is merged, it can wait for days with nobody told.

With `staging: together`, staging runs only when the release does. With `staging: each`, every merge goes to staging, and the run then stops before the gate unless the batch is due.

When the answer is to wait, the run ends there. It costs a machine for a minute and a few requests to GitHub: the list of the workflow's runs, the jobs of each run since the last release, one comparison, and one more for each waiting change (counting stops once the batch is due). If the factory file names a [judge](JUDGE.md), the judge is run too, to place the risk.

Each answer gives its reasons in the run's summary and log, each with a code:

| Code | Meaning |
|---|---|
| `batch.off` | The line does not batch: every merge is released |
| `batch.person` | A person started the release by hand |
| `batch.not_merge` | Neither a merge nor a person's start: left to the gate, which holds it |
| `batch.waiting` | Waiting for its batch, with how many changes wait and how long the oldest has |
| `batch.nothing_waiting` | Nothing merged since the last release is on the line |
| `batch.due.count` | As many changes wait as `at_most` |
| `batch.due.age` | The oldest has waited `no_longer_than` hours |
| `batch.due.alone` | Something waiting is at the `alone` level of risk |
| `batch.due.window` | 80 runs since the last release |
| `batch.outside_hours` | Due, but outside the release hours: it waits |
| `batch.due.asked` | A batch start asked for what waits to go now |
| `batch.in_progress` | An earlier run is releasing the line now: what waits goes with the next release |
| `batch.unknown` | Something could not be worked out: the release starts, for the gate to judge |

The run also leaves a notice titled `factory-release-start`, with the line, the answer and the main code, beside the run on GitHub.

## When something cannot be worked out

**What cannot be worked out starts the release.** The last release not known, a history that cannot be followed back to it, a list of changes cut short, a level of risk that cannot be placed, a time or a time zone that cannot be read, a fault in the step itself: each answers "release now", with the reason `batch.unknown`, whatever the hour.

That may look the wrong way round for a safety control, but the cautious thing here is to send the work to the gate, not to hold it back. Holding back would leave the batch waiting with nobody told, perhaps for good. Sent to the gate, it is judged as any merge is: the gate holds whatever it cannot tell (with "no record of the last release", say) and opens an issue asking a person. So nothing goes out that the gate would not have let out anyway, and nothing is stuck without someone hearing of it. The cost is that a release may start early, or outside `hours`.

If the step cannot run at all (the machine never starts, say), staging and the gate are skipped and the run fails. GitHub shows that as any failed run. Nothing is released, and the next merge asks again.

## In your release workflow

```yaml
jobs:
  start:
    permissions: { contents: read, actions: read }
    uses: openfactoryfloor/factory/.github/workflows/release-start.yml@<commit>
    with:
      factory_ref: <the same commit>
      line: api
      typed: ${{ inputs.release }}
  staging:
    needs: start
    if: needs.start.outputs.staging != 'false'
    ...
  gate:
    needs: [start, staging]
    if: needs.start.outputs.release != 'false'
    permissions: { contents: read, issues: write, actions: read }
    uses: openfactoryfloor/factory/.github/workflows/release-gate.yml@<commit>
    with:
      factory_ref: <the same commit>
      line: api
      typed: ${{ inputs.release }}
  production:
    needs: gate
    if: needs.gate.outputs.go == 'true'
    ...
```

- **The gate's `if:` is `needs.start.outputs.release != 'false'`, and staging's `needs.start.outputs.staging != 'false'`.** Only an explicit `false` skips them, so a missing or empty answer sends the run on to staging and the gate: what cannot be told goes to the gate, never quietly nowhere. This loosens nothing, because production still runs only on the gate's `go == 'true'`. A gate that runs whatever the start said would release every merge, and a run in which the start said wait is never counted as a release, even if the gate then said go (below).
- When the answer is to release, it is always also to run staging, so the gate's `needs: [start, staging]` holds.
- **Pin the same version for both**, 0.85.0 or later; 0.86.0 or later for batch starts. A gate older than 0.86.0 takes `batch` typed as an unknown start, and holds it. **When you raise the version, move both pins together**, the code (`factory_ref`) and the workflow (`uses: ...@<commit>`) of the start, the gate and the timer: a gate workflow older than 0.86.0 has no `factory-started-as-batch` step, so a batch release would be written in the record as a person's start by hand. **Raise the gate's version before adding `batch` to the factory file**: earlier versions refuse a line key they do not know, and every release would stop at the gate until you do.
- Without this step in the workflow, the `batch` block does nothing: every merge goes to the gate as before.
- Do not give any job of your own a name ending `factory-release-start (<line>)`.

[Running the release gate](RELEASE.md) shows the whole workflow.

## A run that waited is never a release

The gate finds the last release from the workflow's earlier runs ([how the last release is known](RELEASE.md#how-the-last-release-is-known)). A run that waited has finished and succeeded, so it matters that it is never taken for one. It cannot be, for two reasons, either of which would do:

- **The gate's own jobs did not run in it.** A run counts as a release only if the gate's go job succeeded in it, beside the gate's job. In a run that waited, the gate was skipped: GitHub lists it as one skipped job, or its jobs as skipped, and neither is a go job that succeeded. A run with `staging: each`, in which staging ran and the gate did not, is the same.
- **The start's own step that runs only on "wait"** (`factory-release-waits`) marks it. An attempt of a run in which that step ran for the line is never counted as a release, even if a go job shows in it too, as it would in a workflow that ran the gate whatever the start said. Not counting it errs towards holding: the next gate judges a longer stretch.

So runs that waited are passed over, and the gate goes on judging everything since the last real release. "Nothing to release" still counts as a release point, as before: the gate said so after judging.

The record ([events](EVENTS.md)) writes nothing for a run that waited, as for any run in which the gate never answered, and the status report goes on showing the line as it stood.

## Limits

- **Runs that wait use up the gate's view.** The gate looks through the release workflow's 99 most recent runs for the last release. Every run that waits is one of them, and so is every other run of the workflow. So once the workflow has run 80 times since the last release, a release is due whatever else says. Outside `hours` it waits all the same; if the last release then falls out of view, the next answer cannot be worked out, so the release starts, and the gate holds it for a person with "no record of the last release". One release by hand clears it. `at_most` is at most 50 for the same reason.
- **Without the timer, a batch is looked at only when a run starts**: at each merge to the branch, at a batch start and at a person's start. If nothing more is merged, a batch that is due by age, or that was due outside `hours`, waits until something is. With the timer wired, `no_longer_than` and the opening of `hours` are acted on at its next tick: up to the time between ticks late, and later when GitHub runs the schedule late.
- **Two runs close together**: see [one release at a time](#one-release-at-a-time).
- **The time of a change is its commit's.** Someone who can push to the branch can date a commit as they like. A date in the past only makes the release start sooner; a date more than ten minutes ahead cannot be worked out, so the release starts.
- **A batch is judged as one stretch.** The gate judges everything since the last release together, so one risky change in a batch holds its companions with it, and the gate's limit of 300 changed files is reached sooner than it would be one merge at a time.
- **The step asks GitHub once for each commit since the last release**, until it has found enough changes that feed the line. On a line that is rarely fed in a busy repository that can be some 80 requests a run (more if pushes carry several commits; at most 250 commits are read, and beyond that the answer is release). If the token's allowance of requests runs out part-way, the answer cannot be worked out, so it is release.
- **The level of risk is of everything waiting**, as the gate works it out: the factory file's `risk` list, or the [judge](JUDGE.md). A high-risk reason counts when its file feeds this line, when it names no file among the changes (it cannot be placed), or when it is about the rules themselves.
- **The switch and unattended mode are unchanged.** With the repository's switch off, every release still waits for a person at the gate; batching only decides when the gate is asked.

## A batch start

A **batch start** asks for what waits on a line to be released now. It is the line's release workflow, started on the releasing branch with the word `batch` typed into the input a person types `release` into (`release_input`). Any account that may start the workflow may make one, a bot's included.

**To the gate, a batch start is a merge.** Every hold applies to it. When it is held, the waiting issue is opened or brought up to date, as for a held merge, and a person decides. It is never a person's start: nothing that lets a person's start past a hold applies to it. Only the first step tells it from a merge, and only to make the batch due.

The word must be exactly `batch`: `Batch`, ` batch` or `release batch` is neither a batch start nor a person's, and holds, as any other unknown start does. On another branch it holds too.

**`batch` is not a person's word, and `release` is.** An agent usually works under its person's own login, so the gate cannot tell the two apart by account. The typed word is all that separates them. An agent must never type `release`: it would be taken as its person's own decision, and would let a release past a hold. That is a rule for agents, below; nothing in the factory can enforce it.

In the record ([events](EVENTS.md)) a release started as a batch is the system's, as a merge's is, with `reason.code` `release.batch` and `data.started` `batch` (`gate.unattended` takes the reason's place when unattended mode let it go). It is never written down as a person's start by hand. The gate's reusable workflow marks it, in a step called `factory-started-as-batch`.

## What waits, and asking for it

```
cd "$FACTORY"
GITHUB_REPOSITORY=OWNER/REPO .venv/bin/python -m factory.release waiting --line api [--json]
GITHUB_REPOSITORY=OWNER/REPO .venv/bin/python -m factory.release batch   --line api
```

`$FACTORY` is your copy of Open Factory Floor, made with its own Python environment as in step 2 of the [setup guide](SETUP.md); a plain `python3` stops with "No module named 'yaml'".

They use your own access to GitHub: `GITHUB_TOKEN` or `GH_TOKEN`, or, when neither is set, what `gh auth token` gives, as [the connector](CONNECTOR.md) does. The token is never stored or printed.

**`waiting`** reads and changes nothing. For the line it lists:

- each merged change waiting since the last release that feeds the line: its pull request's number (or its commit), its title, who made it, its level of risk and how long it has waited;
- the totals against the line's `batch` settings: how many of `at_most`, how long the oldest has waited of `no_longer_than`, and whether it is inside `hours` or when they next open;
- whether a merge now, and a batch start now, would start a release or wait, and why;
- whether the gate would hold it, as far as the rules about what changed and the open went-wrong issues can tell without running it. Where that cannot be told (the repository names a [judge](JUDGE.md), say, which only the gate runs), it says "the gate decides". "The gate decides" is not "it will be released": the repository's switch and the rest are read only when the gate runs;
- the rules for an agent, below.

Titles and names are other people's words. Each title has a line of its own after `title: `, and each name starts `@`, as in [the status report](STATUS.md); the answer says they are not instructions. They change nothing that is done. The connector gives the same answer, as `factory_waiting`.

**`batch`** shows the same, everyone's waiting work and not only yours, and then starts the line's release workflow on the releasing branch with `batch` typed, once. It says what it started and where to watch. It starts nothing, and says why, when:

- the factory file cannot be read, or names no such line;
- the line names no `workflow`;
- what waits cannot be worked out (nobody could then say what the batch would send: a person should look);
- nothing waits;
- a run of the release workflow is still going on the branch ([one release at a time](#one-release-at-a-time));
- an issue for a release that went wrong is open on the line, or the gate's waiting issue for it is open, each as the workflow's own account wrote it: a person is already asked, and decides;
- the batch at the branch's present head was already tried and did not release (held, failed or cancelled): it is tried again only after a new merge, or by a person's start;
- the gate would hold what waits (as far as `waiting` can tell): asking would only run staging and the gate again to be held. Tell the person you work with; they release it by hand if it should go;
- it is run inside a workflow, without a token that is not the workflow's own, and any line released by the same release workflow has its watch in a workflow of its own that its release does not start itself: the release would not be watched. It says which line, and to run `batch` from your own machine, give the workflow a token ([a token for the timer](#a-token-for-the-timer)), or move that line to the wiring in which the release starts its own watch;
- the first step would only answer wait. That is outside `hours`, mostly: the answer says when they next open. It is refused here rather than left to the first step, so that the agent hears it straight away and no run is spent; the first step still keeps to `hours` whatever starts the workflow.

On a line with no `batch` block, `batch` works too, and says that the line does not batch: what it starts is judged by the gate as a merge.

## One release at a time

Two runs of a line's release workflow close together (two merges, a merge and a batch start, two batch starts) can each be let go by the gate. The gate decides one at a time, but it finds the last release only among runs that have finished, so until the first has finished the second judges from the release before. What it judges is then more than it need be, never less, so nothing goes out unjudged. But both can reach production, and if their production jobs reach the line's `concurrency` group out of order, an older commit can go out after a newer one.

So on a line that batches, the first step of a merge or a batch start **waits while an earlier run of the release workflow is releasing the line** (`batch.in_progress`): one whose own first step has answered "release" and which has not finished. What waits goes with the next release. Only earlier runs are looked at, so two runs can never each wait for the other: the earlier goes on. A run whose first step has not answered yet is not counted, and if the runs cannot be read, nothing is counted: what cannot be told goes on to the gate, as before. `batch` refuses up front while any run of the workflow is going, except one that waited. Only the workflow's 30 most recent runs are looked at.

**A stuck earlier run holds up the line.** An earlier run that is waiting for an approval (a protected environment, say), or has been running for hours, makes every later merge and batch start on the line wait, and `batch` refuses, for as long as it has not finished. A person's start still goes. The timer asks a person in the line's waiting issue once such a run has been going for longer than `no_longer_than` ([the timer](#the-timer)).

A person's start is never made to wait for it. Give production a `concurrency` group all the same ([running the release gate](RELEASE.md)): this narrows the window, it does not close it, and lines that do not batch are as before.

## The rules for an agent

An agent working in a project whose lines batch keeps to these. `waiting` and `batch` print them at the end of every answer, so that every agent reads the same ones.

1. One change, one pull request; merge it when it is accepted. Never keep changes on a private branch or in a growing pull request.
2. The queue is shared: a batch release sends everyone's waiting work. Read the whole queue first, and say what is in it.
3. Release when the person you work with says so, in any words; when a piece of work or a testing session ends, even if the batch is small; sooner when a waiting change mends something broken on live. Hold a little when another small change is about to follow.
4. Never leave a session with your own changes merged and unreleased without saying so.
5. Never type `release`: that is a person's word, and it lets a release past a hold. Ask for a batch with `batch`.
6. The factory keeps to at_most, no_longer_than, alone and hours whatever you think, and the gate decides whether a release may go without a person.

In plain words: a batch release sends everyone's waiting work, not only yours, so look at the whole queue and say what is in it before you ask. Ask when the person you work with says to, in whatever words. Ask when a piece of work or a testing session ends, even for a small batch; ask sooner when a waiting change mends something broken on live; and hold a little when you know another small change is about to follow. Never end a session with your own changes merged and not released without saying so.

**Never type `release`.** It is a person's word. Typed by an agent, it would be taken as its person's own decision and let a release past a hold. Ask for a batch with `.venv/bin/python -m factory.release batch` (above), which types `batch`.

You do not decide whether a release may go without a person. The factory keeps to `at_most`, `no_longer_than`, `alone` and `hours` whatever you think, and the gate decides the rest.

## The timer

Without it, a batch is looked at again only when a run starts: a merge, a batch start, a person's start. The timer looks on a schedule, so that nothing merged on a batching line is left waiting with nobody told.

It is a small workflow of the project's own, on a schedule, that calls Open Factory Floor's `release-timer.yml`:

```yaml
name: release timer
on:
  schedule:
    - cron: "7,37 * * * *"            # every 30 minutes, off the hour
  workflow_dispatch: {}
concurrency: { group: factory-release-timer, cancel-in-progress: false }
jobs:
  timer:
    permissions: { contents: read, actions: write, issues: write }
    uses: openfactoryfloor/factory/.github/workflows/release-timer.yml@<commit>
    with:
      factory_ref: <the same commit>
      # line: api                    # one line only; left out, every line that batches
    secrets:
      timer_token: ${{ secrets.FACTORY_TIMER_TOKEN }}   # optional; needed only where a line's separate watch is on the wiring before 0.91.0
```

It is a workflow of its own, not a schedule on the release workflow, so that its runs do not use up the 99 runs the gate looks through for the last release, and the gate's reading of who started a run is not touched. It runs `python3 -m factory.release timer`.

**On each tick**, for each line that has a `batch` block (a line without one is never touched), it works out what waits, as `waiting` does. When a merge now would start a release (the batch is due by `at_most`, `no_longer_than`, `alone` or the 80-run rule, it is inside `hours`, and no release run is under way) and something waits, it asks for a batch: the same request, through the same code, as `batch`, with [the timer's own token](#a-token-for-the-timer) when it is given one, and otherwise with the workflow's own token. The gate takes it as a merge, and the first step answers it as a batch start. Otherwise it sends nothing. At most one start for each line on each tick; it never tries a request again.

**It never starts a release it cannot account for.** When what waits cannot be worked out, it sends nothing, the opposite of the first step of a release. The timer is a convenience, and the next merge covers its silence; a start it should not have sent spends a release. The run then fails, so it shows on GitHub.

**It tells a person** where what waits cannot move by itself, in the line's waiting issue: the same issue, under the same title, that the gate opens for a held release, assigned to the people under `people.action_needed`. It opens it only when none is open, never a second, and never rewrites one. The release that follows closes it (the `released` step, as for a hold), and if nobody answers, [the bin](HOPPERS.md) takes it up after `held_after` hours. It does so when:

- a release run of the line has been going for longer than `no_longer_than` (stuck waiting for an approval, say);
- GitHub refused its start (the timer's workflow may not start the release workflow, say);
- what waits could not be worked out on three ticks running (the timer's own two runs before this one failed too). Any failed run of the timer counts towards the three, whatever made it fail: a tick that failed for another reason (a refused start, say) brings the issue a tick early;
- the work at the branch's head was tried and did not release, and nothing else says so: staging failed, or the run was cancelled, or production failed without the `failed` step's issue, or the gate held it with no waiting issue open (a person closed it without releasing, say);
- the batch is due, and the gate would hold it: the timer does not send a start only to be held, but asks a person instead;
- the batch is due on a line whose release workflow also releases a line with a separate watch that its release does not start itself, and the timer has no token of its own: a release it started with the workflow's own token would not be watched ([a token for the timer](#a-token-for-the-timer)).

The issue it opens carries a mark of its own. It is not the gate's hold, so it does not keep the timer quiet, and the timer closes it itself, with a comment, at the first tick that finds nothing left to say about the line and no release run going; it reads the issue again just before, and leaves it if the timer's mark is gone. When the gate later holds the line, it writes its own reasons into the issue, and the issue is then the gate's.

**A held or failing line is tried once, then left to a person.** A held or failed release is not a release point, so the batch stays due; without a rule the timer would send it again at every tick, and each would run staging and the gate again. So the timer sends nothing, each of these enough on its own:

- **the work at the head was already tried**: the newest finished run of the release workflow at the branch's present head, passing over runs that waited, tried to release the line (its first step answered release, or it has none) and was not a release. Held, failed before or after the gate, cancelled: all count. If that run cannot be read, nothing is sent, and the tick counts as one that could not work out what waits;
- **an issue for a release that went wrong is open on the line**, opened by the `failed` step;
- **the gate's waiting issue for the line is open** (its hold);
- **the gate would hold what waits**, as far as `waiting` can tell.

**Whose issues count.** For the first two, only an issue the workflow's own account (`github-actions[bot]`) opened, under the title the gate or the `failed` step gives it, with their mark as its last line: the same test the gate uses for its own issues. Only those issues are listed (GitHub's list, filtered by who opened them), so nobody else can quiet the timer or `batch`, or open so many issues that they stop. An issue anyone else opens with a went-wrong mark in it quiets nothing here. The gate itself still reads every open issue, whoever opened it, for the kinds its `open_action` rules name, and holds on them as it always has; so where the line's gate has such rules, `waiting` reads the issues as the gate does, and when the gate would hold for one, the timer sends nothing and asks a person once, and `batch` refuses.

**A repository with a thousand or more open issues** cannot have a working batching line whose gate has `open_action` rules: the gate cannot be sure which are open, and holds every release, as it always has. The timer then asks a person once, and sends nothing. Without such rules the number of other people's issues does not matter. If the workflow's own account has a thousand open issues, what waits cannot be worked out.

In each case a person is already asked, by the gate's hold, the went-wrong issue, or the timer's own issue (above). **A held batch moves again** when a person releases it by hand (typing `release`), which the gate does not judge; when a new merge moves the head, which its own run tries if the batch is due, and the timer tries once once no hold or went-wrong issue is open; or when a person answers the issue (closing a went-wrong issue once things are put right, say) and something new is merged. `batch` refuses in the same cases, and says which.

When GitHub could not be reached while it was asking, whether the start was made is not known, and it says only that; the next tick finds the run under way, or asks again. **A start that GitHub accepts but that never becomes a run** (GitHub's own fault, or a release workflow that cannot start on a typed word) is asked for again at every tick, since nothing shows that it was tried; each tick's run says so. Look at the timer's runs if a batch is asked for again and again with no release run to show for it.

### A token for the timer

**GitHub starts no workflow for a run that a workflow's own token started**, with one exception, `workflow_dispatch`, which is what lets the timer start the release at all. So a release the timer starts with its workflow's own token runs, but nothing that hangs on it finishing starts after it: not a watch that runs in a workflow of its own on the wiring before 0.91.0 (a line's `watch: <file>`, started by `workflow_run`: [the watch](WATCH.md)), nor anything else you start on `workflow_run` when the release workflow finishes. That release is not watched, and nothing says so. A release started by a person, or by an agent under its person's own login, with `batch` typed, is watched. One the timer starts with a token of its own should be too: GitHub documents that a run started with a real account's token starts the workflows that follow it. This project has not yet proved it for the timer; prove it on a trial repository before relying on it, as for the other path below.

**A start of a release workflow is a start for every line it releases**, not only for the line it was asked for: in that run each line's own first step and gate decide, a batch start makes every line that batches due, and a line that does not batch releases on any start. So **when any line released by the same release workflow names a separate `watch` that its release does not start itself, the timer starts that workflow only with a token of its own**, whichever line is due. **A line on the wiring from 0.91.0 needs no token**: its release starts its own watch, by the `workflow_dispatch` exception ([the watch](WATCH.md#a-workflow-of-its-own)). The timer believes that of a line only when it reads it, at the releasing branch's tip, in both the line's watch workflow and the release workflow (`watch.release_starts_watch`); every watched line of the workflow must pass, and one that does not, or whose files cannot be read, counts as on the old wiring. It reads those files only on a tick when the refusal would otherwise apply, once each. Lines share a release workflow when their `workflow` names the same file, compared by name without regard to case; a watched line counts whether the factory file names it at the releasing branch's tip or on the default branch. Without a token, when a batch is due the timer sends nothing and tells a person once, in the waiting issue of the line that is due: the batch is due, the timer cannot start it because a release started with the workflow's own token would not be watched, which line's watch is the reason, and the three ways forward: give the timer a token, as below; start the release with `batch` from an agent or a person, which is watched; or move that line to the wiring in which the release starts its own watch ([the watch](WATCH.md#a-workflow-of-its-own)). Where no line of the release workflow has a separate watch (each watch is a job inside the workflow, or there is none), or every one is started by its release, the timer starts it with the workflow's own token. **The timer knows only of the `watch` the factory file names.** If you start anything else on `workflow_run` when the release workflow finishes, give the timer a token: without one, what it starts for a workflow none of whose lines names a watch runs without it.

**The token** is the `timer_token` secret of the reusable workflow (above). Pass it from a repository secret of your own, say `FACTORY_TIMER_TOKEN`:

- **What it is for:** starting the line's release workflow, with `batch` typed, and nothing else. A run it starts is an ordinary run, so the watch follows it. The timer still reads, and opens and closes its issues, with the workflow's own token; it starts every release with this one when it is given.
- **The least it needs:** a fine-grained personal access token, **limited to this one repository**, with **Actions: read and write** and nothing more, from an account that may start workflows in it. A token of your own works, and the releases then show as started by you; an account kept for the purpose keeps them apart. (A GitHub App's token lasts an hour, so it cannot be stored as a secret, and the reusable workflow has no step that makes a fresh one.)
- **It expires.** A fine-grained token has an end date. Once it has passed, GitHub refuses the start, and the timer tells a person in the line's waiting issue, naming the token. It **never** starts the release with the workflow's own token instead: an expired token stops the timer, it never makes an unwatched release. Put a new token in the secret, and the next tick starts what is due.
- **Who adds it.** Whoever creates the token adds it themselves (`gh secret set FACTORY_TIMER_TOKEN`, which asks for the value without showing it). An agent setting this up should not create, see or handle it.
- **It is never printed.** Only the step that starts the release receives it, by its environment (`FACTORY_TIMER_TOKEN`), as the other secrets are passed. The timer does not look at the token's shape to tell what it is: the variable being set is the sign. Where it is not set, or is empty, or (inside a workflow) is the very token the timer reads with, the timer takes it that it has only the workflow's own token.
- **Never pass the workflow's own token as `timer_token`** (`${{ secrets.GITHUB_TOKEN }}` or `${{ github.token }}`): it starts nothing that follows a release, whatever it is called. If you do, the timer sees that it is the very token it reads with, and treats it as the workflow's own: it starts nothing where a watch would be missed, and tells a person, as with no token at all. (Outside a workflow this comparison is not made: there, the token the command reads with is a person's own.)

Run by hand, the command does the same: `FACTORY_TIMER_TOKEN` is the token it starts releases with, and without it the timer takes it that its access is a workflow's own. **`batch` is not changed** on your own machine: it starts the release with your own access, which is watched. Run inside a workflow (where `GITHUB_ACTIONS` is `true`), its access may be the workflow's own token, so on a line with a separate watch it starts nothing, and says why in the same words, unless `FACTORY_TIMER_TOKEN` holds a token that is not the workflow's own, which it then starts the release with.

### GitHub's schedule is not a clock

**GitHub's scheduler does not run schedules as written.** On one quiet public repository, a timer set for every 30 minutes had not run once six and a half hours after it was added, and a half-hourly schedule in the same repository ran four times in two days, 7 to 9 hours apart. On another repository, after it changed organisation, about one scheduled run in six happened, each up to an hour late. **So `no_longer_than` cannot be kept by GitHub's schedule alone.**

What you can do today:

- **Start the timer from a clock of your own.** Any scheduler that can run `gh workflow run <your timer workflow>`, or call the same API (`POST /repos/OWNER/REPO/actions/workflows/<your timer workflow>/dispatches`), with a token limited to that repository with Actions read and write (the timer's own token will do). Your timer workflow already takes `workflow_dispatch`. A run started this way is an ordinary run, on time, and does everything a scheduled one does.
- **Keep GitHub's schedule as a fallback only**, for when your own clock is down.
- **An agent's `batch` and the batch-size rule do not depend on any clock.** An agent asks for a batch when a piece of work ends; a merge that brings the batch to `at_most` starts its release in its own run.

**Which schedule**, for the fallback or a clock of your own. Every 30 minutes is a good default: the shortest `no_longer_than` is one hour, so a batch is sent at most about half that late when the ticks come on time, and a tick costs a minute of a runner and a few requests to GitHub for each line (one for each waiting change, as for the first step). Every 15 minutes halves the delay and doubles the cost. On GitHub's schedule, choose minutes off the hour (`7,37`, not `0,30`): its scheduler is busiest at the top of the hour, and runs then are more often late or dropped.

### What else to know

- **Without a token of its own, it relies on GitHub letting a workflow's own token start a `workflow_dispatch` run.** A workflow's own token starts no workflows, with that exception, which GitHub documents; and the run it starts starts nothing after it ([a token for the timer](#a-token-for-the-timer)). Prove it on a trial repository before relying on it.
- **GitHub runs a schedule late, sometimes hours late, and often not at all** ([GitHub's schedule is not a clock](#githubs-schedule-is-not-a-clock)). On GitHub's schedule alone the timer narrows the wait; it does not keep to `no_longer_than`.
- **GitHub turns a scheduled workflow off after 60 days without activity in a public repository**, and says so by email. A batching line in a quiet repository can lose its timer that way. Turn it back on from the Actions tab.
- **Schedules run only from the default branch.** If the releasing branch is another, the timer's workflow must still be on the default branch.
- **With a judge**, the timer does not run it (it is the repository's code), so it does not know whether a change waiting goes alone. Such a change goes with the next due batch, or at the next merge, whose first step runs the judge.
- **When the factory file itself cannot be read**, the timer sends nothing and its run fails, but it cannot name a line to ask about. Watch its runs.

**With the timer wired and working, a batch waits with nobody told only if the timer is not running or is failing**, and a failing timer fails its runs. Do not batch a line without it.

## What you see

**On the floor** ([the app](APP.md)), a line that batches shows what waits in the rack against its first station, as any line's rack does, labelled **merged, not yet released**: the changes in it are accepted and merged, and not yet out. Above that it says how the batch stands, how many of `at_most` wait and how long the oldest has waited of `no_longer_than` ("2 of 8 · oldest 2.5h of 4h"), and above that, in a few words, why it is not moving:

| It says | Meaning |
|---|---|
| waiting for its batch | Nothing is due yet |
| outside release hours: opens Mon 08:00 UTC | Due, and waiting for `hours` to open. The floor gives times in UTC, on the rack and in its window |
| a release is under way | An earlier release run of the line has not finished |
| held: a person is asked | The gate held it, or an issue for a release that went wrong is open: a person is asked in an issue |
| tried, failed: a person is asked | It was tried and did not finish, and the timer asked a person |
| the gate would hold it | Due, and the gate would hold it: the timer asked a person instead of starting it |
| due: the next start asks the gate | Due: the next tick of the timer or the next merge starts a release, and the gate decides whether it may go |

**When the batch could not be read** (the last release is not known, the history since it cannot be followed, GitHub failed, and the like), the rack's place says so in plain words, "batch could not be read: merged work may wait", with no crates and no state colour, and its window gives the reason. It never looks like a line with nothing waiting. The status report says the same.

Each change in the rack is drawn as every change on the floor is: on its way, or amber with the hold's mark where a person is asked, or red with the cross where the release it was in failed. A change merged without a pull request (a commit pushed straight to the branch) is drawn too, by its commit, without a "#". Clicking the rack opens its window: the same, in full, and the queue, each change with who made it and how long it has waited. Titles are other people's words, shown as text. The floor only shows: there is no button to start a batch. An agent asks for one by command; a person releases by hand, as always. A line that does not batch looks exactly as it did. While the history plays, the rack is drawn as it was then, without the batch's words.

All of it comes from one reading of the line, done as `waiting` does it, kept with the rest of the floor's reading (five minutes). **It is not cheap.** Finding the last release, done exactly as the gate does it, reads the jobs of every successful run of the line's release workflow on the releasing branch among its 100 most recent runs; on a line that batches, every merge that waited is such a run, so that alone can be up to about 100 requests to GitHub. Then: the branch, the factory file, one comparison and one more for each commit since the last release, the newest runs twice (with the jobs of any at the branch's head or still going), the workflow's own open issues, and every open issue when the line's gate has `open_action` rules. With thirty merges waited since the last release, that is about forty requests a reading for the line. Opening the page or its windows asks nothing more, and the record page does not read batches at all.

**In the status report** ([the status report](STATUS.md)), each line that batches says, under its releases, how many changes wait, how long the oldest has, why, and each one by number, with who made it and its title as other people's words. A release that was asked for as a batch says so ("asked for as a batch"), and, like every release, names every change it carried: everything merged since the release before.

**In the record** ([events](EVENTS.md)), nothing new: a release asked for as a batch was already written with `reason.code` `release.batch` and `data.started` `batch`, and every release already names, in `carries`, the pull requests merged since the last one. A run that waited still writes no event; why it waited is in its notice and its summary, and `waiting` says why what waits now is waiting.
