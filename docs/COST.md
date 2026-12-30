# What the factory costs to run

One command says what a project's factory cost over the last days: the machine minutes its workflows used, and what its calls to a model spent. It only reads, and keeps nothing. [The app shows the same report](#in-the-app), and keeps a short history of it.

```
cd "$FACTORY"
GITHUB_REPOSITORY=owner/repo GITHUB_TOKEN=$(gh auth token) .venv/bin/python -m factory.cost
GITHUB_REPOSITORY=owner/repo GITHUB_TOKEN=$(gh auth token) .venv/bin/python -m factory.cost --days 30 --exact
GITHUB_REPOSITORY=owner/repo GITHUB_TOKEN=$(gh auth token) .venv/bin/python -m factory.cost --no-lines-or-hoppers
```

`$FACTORY` is your copy of Open Factory Floor, made with its own Python environment as in step 2 of the [setup guide](SETUP.md); a plain `python3` stops with "No module named 'yaml'".

```
What the factory at owner/repo cost to run, last 7 days

Machine minutes: $3.54 at list price, over 488 workflow runs.
Model calls: $1.20 at list price, over 31 calls.

  workflow                            runs  minutes   machines  calls     model
  the review gate                      216      216      $1.30
  the automatic reviewer               107      209      $1.25     29     $1.05
  tests.yml                            165      165      $0.99
  the builder                            2        9      $0.05      2     $0.15
```

## Two kinds of cost

**Machine minutes.** Every workflow run in the period, from GitHub's own list, priced by the minute.

- By default a run counts from its start to its end, rounded up to a minute. That is one question to GitHub for a hundred runs. It is close for a run whose jobs follow one another, short for one whose jobs run side by side, and **long for one that waited**: a run held for a person's approval, or for a free machine, counts its wait, and only the last try of a run that was run again is counted.
- `--exact` adds up each job's minutes, rounded up as GitHub bills them, by the kind of machine. It asks GitHub once more for every run, so use it for a figure to rely on, not for a quick look. A machine of your own, or a larger one, is priced as a standard Linux machine unless you give another price.
- Prices are US dollars a minute: `--linux` (0.006), `--windows` (0.010), `--macos` (0.062), GitHub's list prices for its standard machines in 2026. Give your own for larger machines or another year.
- **It is not a bill.** GitHub does not charge a public repository for standard machines, and a private one's plan includes minutes. The figure is what the minutes are worth at list price, so that one project, one week or one workflow can be compared with another.

**Model calls.** Since version 0.59.0 every call the factory makes to a model (the automatic reviewer, the builder, the hopper review, the reviewer's health check) leaves a note on its run: the tokens used, and the model program's own estimate of the cost at list prices. The report reads those notes back.

- The note holds numbers and a model's name, and nothing the model wrote. Anybody who can read the run can read it.
- **On a subscription no call is charged.** The figure is what the same calls would have cost on a key.
- Runs from before 0.59.0 carry no note and count as having none. The reusable workflow a project calls must be at 0.59.0 or later for its calls to be noted.

## Cost against outcome

The report also says what the spending went on, by how each change ended:

```
  What it went on, by how each change ended (as each stands now):
    merged                     27 changes   109 runs   machines    $0.66   model    $0.41   $0.04 each
    in the bin                  1 change      3 runs   machines    $0.02   model    $0.15   $0.17 each
    closed without merging      1 change      2 runs   machines    $0.14   model    $0.00   $0.14 each
    still open                  2 changes     6 runs   machines    $0.04   model    $0.00   $0.02 each
    on no one change                        140 runs   machines    $1.00   model    $0.00
```

- **How a change ended** is how it stands when the report is made: merged; in the bin (it carries the factory file's `bin.label` and is not merged); closed without merging; or still open. A change taken out of the bin tomorrow is counted differently tomorrow.
- **Which change a run was for.** GitHub ties a run to a change only while the change is open, so the report ties them itself. A run a pull request started, or a push to a change's own branch, belongs to the change whose branch it ran on, while that change was open. A builder's run belongs to the change opened from a `factory/item-` branch while it ran, or, from 0.132.0, to the change built for the item its starter names (`build item N`). A run started after another workflow (`workflow_run`) belongs to the change whose runs ended in the thirty seconds before it began, when they are all one change's and none of them is tied to no change (from 0.132.0; the second part from 0.134.1). Where two changes fit, the run is given to neither.
- **A run a comment started is tied by title.** The review gate runs when a review record is posted, and GitHub does not say which change such a run was for: it gives the run the title of what was commented on, as it was then. The run is put to a change only when exactly one change read has that exact title and was open at the time. A change renamed since, two changes with one title, or a comment on a request that is not a change, leave the run on no change. One thing it can get wrong: a comment on a request (an issue) whose title is, word for word, that of one open change is taken for the change's.
- **On no one change** is everything else: runs started by a schedule, a release, a push to the main branch, a comment whose title is no one open change's, a builder's run that opened no change or built one again. The table of workflows above says what those runs were.
- The changes read are those touched in the period, at most 1,000; the report says when there were more.
- **Per merged change, in counts** (from 0.132.0): under the table, `Each merged change opened in these days took at least 22.4 machine minutes and 3.1 model calls, on average`, over how many changes, how many with no run tied to them were left out (never averaged in as nought), and how many machine minutes were tied to no change. The same runs and notes as the table, counted rather than priced, worked out as the [status report's numbers](STATUS.md#the-numbers) are, which says which runs can and cannot be tied. Only merged changes opened in the period count. With `--exact` the minutes are the time each job ran, so they are lower than the status report's by the waits. In `--json`: `merged_each`, with `changes`, `left_out`, `minutes`, `calls` and `untied_minutes` (null when no merged change had a run tied to it). It asks GitHub nothing more.
- The five changes that cost most are listed with how each ended. In `--json`: `outcomes`, `on_no_change`, `changes` (each with `ended`) and `changes_cut_short`.

## By release line and by hopper

When the factory file has release lines, or hoppers, the report adds a small table for each:

```
  By release line (the changes whose files feed each; one question to GitHub for each of 31 changes):
    api                        19 changes    84 runs   machines    $0.52   model    $0.38
    site                        9 changes    27 runs   machines    $0.16   model    $0.11
    on no line                  4 changes    11 runs   machines    $0.07   model    $0.07

  What the builder built, by the hopper each request came from:
    bugs                        2 changes     9 runs   machines    $0.06   model    $0.31
```

- **A change is on a line** when a file it changes is one the line's `feeds` name (either name of a renamed file). A change on two lines is counted under each, and the report says so when that happens: the rows then add up to more than was spent.
- **What it costs to ask.** GitHub's list of changes does not say which files each changes, so every change that had a run is asked about: **one more question to GitHub for each**, for its first hundred files. A change with a hundred files or more may be on a line that only its later files feed; the report says how many such changes there were. At most 500 changes are asked about, the dearest first; the rest are a row of their own, "not asked about".
- **A built change's hopper.** A change the builder built comes from a `factory/item-<n>` branch of the repository itself, and request `<n>`'s hopper is the first in the factory file whose label the request carries when the report is made: one more question for each request built for, however many changes were built for it. A request that has lost its label, or is gone, puts its change under "no hopper now". What the builder's own run spent is in the change's figure, with the reviews and tests that followed. A builder's run that opened no change is on no change, and so in no hopper's row.
- Neither table is made, and nothing more is asked, when the factory file has no lines (or no hoppers), or has them in a form the factory cannot use.
- **`--no-lines-or-hoppers` leaves both tables out,** and asks none of those questions: for a quick look at a project with many changes. The rest of the report is the same.
- In `--json`: `by_line` (`lines`, `on_no_line`, `not_asked`, `asked`, `more_files`) and `by_hopper` (`hoppers`, `no_hopper`, `asked`); each is `null` when the factory file has none.

## What it names

A workflow file named `factory…` under a name the factory does not know (`factory-shadow.yml`, say) is read once, and named for the one kind of the factory's workflows it calls. A workflow file with an ordinary name (`review.yml`, `gate.yml`, `builder.yml` and the like) is taken for the factory's only when its own text calls the factory; otherwise it is listed as the project's own. Its text, not its comments: a line beginning `#`, or what follows ` #` on a line, tells nothing. What tells is a step that runs one of the factory's programs (`python3 -m factory.…`), a `uses:` that calls a workflow of a repository called `factory`, or a `uses:` that calls a workflow and hands it `factory_ref` (as each of the factory's workflows asks, so a copy of the factory kept under another name is known too). A file that is not there is the project's own. If GitHub will not let the file be read (refused, or failing), the report says **NOT CHECKED** and names it: it is then listed as the project's own and no model calls are read for it, which may be short. In `--json`: `names_not_checked`. The factory's own workflows are named as the factory knows them (the review gate, the automatic reviewer, the builder, the hopper review, leftovers, the health check), and each release line's workflow and watch are named from the factory file. Everything else is the project's own, most often its tests, and is listed by its file's name.

"The changes that cost most" adds up the runs GitHub ties to one change. GitHub ties a run to a change only while the change is open and comes from the repository itself, so this is a guide to which open work is expensive, not a full account.

## In the app

[The app](APP.md) has a "Cost" button. It opens a window with this report for the last seven days, in the quick way (not `--exact`), with the tables by release line and by hopper when the factory file has them: the totals, the table of workflows, the table by how each change ended, and the five changes that cost most. It says, as the command does, that the figures are at list price and are not a bill.

- **It is worked out only when somebody presses "Cost".** A report is several hundred questions to GitHub, and far more on a busy project, so no ordinary reading of the floor makes one. One is worked out at a time.
- **The answer is kept for an hour.** Pressing "Cost" again within the hour shows the kept report and says how old it is. On a [hosted floor](HOSTING.md) the kept report is everybody's who is let in: whoever asks first pays for it from their own GitHub allowance, and the rest are given it. Nothing in the report depends on who asked: it is made of the project's workflow runs, their notes, its changes and their files and labels, which everybody who may read the project may read.
- **A short history is kept.** Each time a fresh report is made, a small dated summary of it is kept with the app's history: the day, the totals, and the rows by how each change ended. Not the workflows, and not any change. One is kept for a day (a later report the same day takes its place), and the last ninety. The window shows them as a small chart and a table, so you can see how the cost has moved. Each is a report of the seven days up to its date, so neighbouring ones overlap: they are for comparing, not for adding up. A history begins the first time "Cost" is pressed, and has a row only for the days it was.
- [The API](API.md#cost) gives the same answer as data.

## Minutes

On a public repository GitHub's standard machines cost nothing. On a private one, every job that starts a machine is billed, each rounded up to a whole minute, against the plan's included minutes: 2,000 a month on GitHub Free. A job skipped by its `if:` starts no machine and is not billed. So the starters count **jobs**, not seconds. From 0.122.0 nothing a starter does when nothing is happening comes near that allowance.

**Idle, a month of 30 days, with nothing happening.** Billed minutes per starter:

| Starter | Before 0.122.0 | From 0.122.0 | What it does on its schedule |
|---|---|---|---|
| `factory-gate.yml` | 1,440 (every half hour) | 30 (daily) | Judges the open pull requests again: a status left by a change of base while runs were skipped, a status judged by rules since changed, a pull request with no status |
| `factory-merger.yml`, `factory-merger-with-pass.yml` | 720 (hourly) | 30 (daily) | Looks after every pull request on auto-merge: the setting lowered, the gate's rule taken away, a run dropped from GitHub's queue; and judges a few others in turn |
| `factory-builder.yml`, `factory-builder-with-pass.yml` | 720 (hourly) | 30 (daily) | Builds the next item, if one may start ; plus, for each send-back of a built change, one short `start` job in the reviewer's run and one builder run. Each builder run reads the newest 100 pull requests once, when more than one requester is waiting, to take them in turn, and reads the comments of each built change carrying the bin's label (one read each) to tell whether the builder put it there |
| `factory-events.yml` | 120 to 240 (four a day) | 30 to 60 (daily) | Sends what no job sent itself |
| `factory-lessons.yml` | 30 (daily) | 30 | Turns send-backs into a request for a lesson |
| `factory-hopper-review.yml` | about 4 (weekly) | about 4 | A model's suggestions for the hoppers |
| `factory-reviewer-health.yml` | 1 (monthly) | 1 | Checks the reviewer's credential |
| `factory-pull-request.yml`, `factory-reviewer.yml`, `factory-leftovers.yml`, `factory-release.yml`, `factory-release-watch.yml` | 0 | 0 | Nothing on a schedule |
| **Gate and merger alone** | **2,160** | **60** | |
| **Every starter** | **about 3,000 to 3,200** | **about 155 to 185** | |

**Asking for updates** (`update_address` in `factory-merger-with-pass.yml`, from v0.123.0; [merging](MERGING.md#asking-for-updates)) is one more step in the merger's own scheduled job, not a job or run of its own. It adds no billed job, and usually a second or two within that job's minute; at most about a minute. With `update_address` empty, as in the starter, the step does not run.

**For each release that is watched.** The watch after a release ([the watch](WATCH.md)) holds its machine for every minute it watches, so on a private repository its length is its cost. Billed minutes for one release:

| `--minutes` | Billed minutes |
|---|---|
| 30 (the starter's) | about 31 to 35 |
| 15 | about 16 to 19 |
| 10 | about 11 to 14 |

`--every` alone saves nothing: the machine is held throughout. A shorter watch is a choice of cost against protection: it catches what breaks at once and misses what takes time to show (a nightly job, failures that build up slowly, a cache that runs out); with `--counts` it may need a lower `--min-errors`. The default stays 30 ([the trade](WATCH.md#what-to-know)).

**Waiting for free inside GitHub Actions is not possible on a private repository below Enterprise.** A GitHub environment's wait timer would let a job wait without a machine, but GitHub offers it on public repositories only, unless the plan is Enterprise: creating one on real private repositories on GitHub Free and on GitHub Team was refused on 26 December 2026 ("Please ensure the billing plan supports the wait timer protection rule"), and GitHub's own reference says the same. On a public repository GitHub's standard machines are not billed at all, so there is nothing to save there. So the watch waits on its machine.

**For each version of an ordinary change** (a pull request opened or pushed to, the automatic reviewer passing it, merging by itself on). Billed jobs, each at least a minute:

| Workflow | Before 0.122.0 | From 0.122.0 |
|---|---|---|
| `factory-pull-request.yml` | 1 | 1 |
| `factory-gate.yml`, after it | 1 | 1 |
| `factory-reviewer.yml`: finding the pull request, the review (about 4 minutes), the record | 1 + 4 + 1 | 1 + 4 + 1 |
| `factory-leftovers.yml` | 0 (its `if:`) | 0 |
| `factory-merger.yml`, after the pull request workflow | 1 | 1 |
| ... after the gate run that workflow started | 1 | 1 |
| ... after the reviewer | 1 | 1 |
| **In all** | **11** | **11** |

Nothing here is cut: each of these runs can be the one that sets, merges or takes off a change. The merger's run after the gate is the one that merges a change at once when it needs no review (or already has its record) and auto-merge is switched off in the repository, or GitHub would not switch it on before the gate had posted.

With the reviewer that posts as an App (`factory-reviewer-with-identity.yml`), its record starts the gate once more, and the merger after it: 2 more either way.

**Other things that happen to a pull request.** Billed jobs:

| What happened | Before 0.122.0 | From 0.122.0 |
|---|---|---|
| A comment that holds no review record (a remark, a bot's report) | 2 (gate, merger) | 0 |
| A comment that holds, or held, a record (written, edited or deleted) | 2 | 2 |
| Its title, description or base edited | 6 | 4 (pull request workflow, gate, the merger after each) |
| Closed or merged | 7 | 3 (pull request workflow, leftovers, merger) |

A change merged after one version, with one remark, then costs about 14 billed minutes in place of about 20, and the month's idle runs about 60 in place of about 2,160. The merger runs after every close because a merge may change the rules (lower `merge_by_itself`, tighten what counts as risky): that run is what takes a change already set to merge by itself off within minutes, before GitHub merges it under the old rules. The run's title says only "closed", for a merge and a close alike, so it cannot be skipped for a close alone.

**Making a schedule more frequent.** Each starter's `schedule:` line says what it costs and gives the more frequent line. More frequent puts the rare cases right sooner, at the cost shown. Each can also be run at once by hand (Actions, the workflow, "Run workflow"), and the gate looks at one pull request again when somebody comments `independent-review` on it.

**What a job's `if:` skips, and why it never skips a run that safety depends on.** Each one skips only what the event itself shows cannot change anything. When unsure it runs:

- **The gate, on a comment** (in `review-gate.yml`, so it comes with the version you pin): it runs only when the comment's text, or its text before an edit, holds `independent-review` or `factory-lessons-check`, in any letters. The gate reads only comments whose first line begins `<!-- independent-review` or `<!-- factory-lessons-check`, so every comment it could count, or stop counting, starts it. A deleted comment's event carries its text, so deleting a record starts it too.
- **The gate, after a pull request closed** (the pull request workflow's run title, a hint): a closed pull request is not judged. One fewer open pull request on a commit can only make that commit's status better, so skipping can only leave it stricter. A false title is no worse than a fork stopping its own copy of the pull request workflow, which it can already do.
- **The reviewer, after an edit or a close** (in `reviewer.yml` and `reviewer-with-identity.yml`): it already did nothing then. A false title only leaves a version unreviewed, so not passed.
- **The merger** (in the starter): only not after a run that did nothing at all (skipped): a gate run for a comment with no record, a gate or reviewer run after a close or an edit. Such a run set nothing, and the event behind it starts the merger by another way where it matters: the pull request workflow's run for that same close or edit, which the merger always follows. A failed or cancelled run is never skipped.

Not changed: a skip instruction such as `[skip ci]` still stops the pull request workflow, and with it the gate. A version with no gate status cannot merge.

**What now waits up to a day.** The daily sweeps leave three things longer than the half-hourly gate sweep did, up to a day instead of half an hour:

- a status judged by rules a merge has since changed on the default branch (`factory.yml`, the review standard, the risk rules);
- a status passed on the record of a reviewer whose write access has since been taken away;
- a status left standing when a pull request's base was changed while its runs were skipped (`[skip ci]`).

The merger is not fooled by any of these: it judges every change afresh before it sets or merges one, and takes off what no longer holds on its next run (after every close or merge, too). **A person pressing merge goes by the green status.** Where that matters, comment `independent-review` on the pull request to have it judged again at once, run the gate by hand (Actions, factory-gate, Run workflow) after changing the rules, or make the gate's sweep more frequent: hourly (`"11 * * * *"`) is about 720 minutes a month on a private repository, every half hour (`"11,41 * * * *"`) about 1,440. On a public repository any of these is free.

## What it does not do

- It does not know what a project actually pays: the plan, included minutes, discounts and a subscription's price are not GitHub's to tell.
- It does not count what the project's own release spends at its host.
- GitHub lists at most 1,000 runs for any one day. The report asks a day at a time, and says so when a day had more: its figures are then short.
- The model figure is only as trustworthy as the people who can change the project's workflows: a workflow with one of the factory's file names can write any note it likes. Nothing is decided by it.
- A project that calls the reviewer or the builder from a workflow file with another name gets no model figure for it: the report reads notes only on the factory's own file names.
- The command keeps no history. Run it when you want to know; `--json` gives the same report for anything that wants to keep it. Only [the app](#in-the-app) keeps one, and a short one.
