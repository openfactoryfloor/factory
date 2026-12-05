# Batched releases

Without batching, every merge to the releasing branch starts a whole release: the staging pass, the gate, the live pass. When small changes come in quick succession, that is a lot of releases. Batching lets them travel together.

**Batching decides when a release starts. It never decides whether a release may go without a person.** Every change is still its own pull request, tested, reviewed and merged as before. Every release it starts goes to [the release gate](RELEASE_GATE.md), which judges everything since the last release, exactly as it always has.

From version 0.85.0.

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
| Anything else | Go on to the gate, as before, which holds it |

**A batch is due** when any of these is true:

- as many changes are waiting as `at_most`;
- the oldest waiting change has waited `no_longer_than` hours or more;
- something waiting is at the `alone` level of risk or above. That includes a change to the rules (the factory file, the review standard, the judge), so that the gate holds it for a person straight away;
- the release workflow has run 80 times since the last release (see [Limits](#limits)).

**Outside `hours`, a batch that is due waits** for the next merge inside them. A person's start is never limited by `hours`.

> **A risky change merged outside `hours` waits like any other, and nobody is told.** A change at the `alone` level is released straight away only inside `hours`. Merged outside them, it waits with the rest until the next merge inside them, or until a person starts a release. Until the timer is built, nothing looks at it in between: if nothing more is merged, it can wait for days.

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
    uses: theaiengineers/factory/.github/workflows/release-start.yml@<commit>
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
    uses: theaiengineers/factory/.github/workflows/release-gate.yml@<commit>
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
- **Pin the same version for both**, 0.85.0 or later. **Raise the gate's version before adding `batch` to the factory file**: earlier versions refuse a line key they do not know, and every release would stop at the gate until you do.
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
- **Until the timer is built, a batch is looked at only when a run starts.** That is at each merge to the branch, and at a person's start. If nothing more is merged, a batch that is due by age, or that was due outside `hours`, waits until something is, or until a person starts a release. `no_longer_than` is checked then, not on the hour.
- **Two merges close together** each ask, and both may start a release. The gate handles that as it always has (the earlier one holds as "the last release is not in the history"; nothing need be done).
- **The time of a change is its commit's.** Someone who can push to the branch can date a commit as they like. A date in the past only makes the release start sooner; a date more than ten minutes ahead cannot be worked out, so the release starts.
- **A batch is judged as one stretch.** The gate judges everything since the last release together, so one risky change in a batch holds its companions with it, and the gate's limit of 300 changed files is reached sooner than it would be one merge at a time.
- **The step asks GitHub once for each commit since the last release**, until it has found enough changes that feed the line. On a line that is rarely fed in a busy repository that can be some 80 requests a run (more if pushes carry several commits; at most 250 commits are read, and beyond that the answer is release). If the token's allowance of requests runs out part-way, the answer cannot be worked out, so it is release.
- **The level of risk is of everything waiting**, as the gate works it out: the factory file's `risk` list, or the [judge](JUDGE.md). A high-risk reason counts when its file feeds this line, when it names no file among the changes (it cannot be placed), or when it is about the rules themselves.
- **The switch and unattended mode are unchanged.** With the repository's switch off, every release still waits for a person at the gate; batching only decides when the gate is asked.

## What is not built yet

- **A timer** that releases a batch once its oldest change has waited `no_longer_than` hours, without waiting for another merge.
- **A start by an agent** that asks for the waiting batch to go now (still subject to `hours`).
- **A command listing what waits** on each line.
- **The floor and the record** showing a waiting batch. For now the reasons are in the run's summary and its notice.
