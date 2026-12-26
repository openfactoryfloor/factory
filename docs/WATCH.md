# The watch after a release

A release that passed every test can still be wrong in ways only the live system shows: a function that now fails one call in ten, a page that is slow, a job that fails the next time it runs. **The watch keeps asking whether the live system is well for a while after a release, and undoes the release if it is not.**

The factory does not know where your project is hosted. So you supply the commands that reach your live system, and the factory supplies everything round them: when to look, **whether failures have risen**, when a bad look counts, running the undo once, telling a person, and holding later releases.

## Your commands

| | What it does | How it answers |
|---|---|---|
| **The check** | Asks the live system whether it is well. Whatever "well" means for you: a page answers, the error rate is no higher than last week, a queue is not growing | Exit `0`: well. Exit `10`: **not well**. Anything else, or taking too long: could not tell |
| **The counts** | Prints how many runs and failures each part of the live system has had since the release, and over a time before it (a week, say). The factory judges them: see below | Exit `0` with the numbers as JSON. Anything else: could not tell |
| **The undo** (optional) | Puts back what was live before the release | Exit `0`: done |

**"Not well" is `10`, not `1`, on purpose.** A script that crashes ends with `1` (an uncaught error in Python or Node, a failed command under `set -e`), and a check that crashed has not seen the live system. So only a check that looked, found the live system unwell, and said so with `10` can undo a release. Everything else, a crash included, is "could not tell", and the watch never undoes a release on the strength of that.

**The check asks whether the live system is well, not whether it is the release being watched.** A later release, or an undo, changes what is live while a watch is going; a check that compares versions calls a healthy system unwell. And **your release job must not end by running the check**: a release that goes red because the system is unwell is not a release at all, so nothing watches it and nothing is undone.

Give the check, the counts, or both. With both, a look is well only if both are: the counts are asked first, and the check only if they are steady.

## Judging counts: have failures risen?

Most live systems fail a little all the time, so "is there an error?" is the wrong question. The right one is "is it worse than before the release?" Your counts command prints the numbers, and the factory answers:

```json
{"since":  {"api": {"errors": 7,  "calls": 90},    "nightly-job": {"errors": 2, "calls": 2}},
 "before": {"api": {"errors": 40, "calls": 10000}, "nightly-job": {"errors": 1, "calls": 30}}}
```

A part has gone wrong when either:

- **every run since the release failed**: at least 2 runs, all failed, and before the release fewer than half did. This catches a job that runs rarely and now fails every time;
- **failures have risen**: at least 5 failures since the release, at a rate above 2%, and at least 3 times the rate before.

All three conditions of the second rule must hold, so a single failure, a rate that was always high, and a tiny rate on a busy part are none of them a rise. The three numbers are `--min-errors`, `--rate-floor` and `--rate-multiple`; a part can give its own least number of failures as `"min_errors"` beside its counts. A part with no history counts as never having failed before. A part's name is letters, digits, spaces and `. _ : / -`, at most 80 characters, and there may be up to 200 parts.

**Print every part every time, with both numbers, and noughts when nothing has happened yet.** The watch looks first straight after the release, when there may be nothing to count. An answer with no parts, a part without `errors` or `calls` under exactly those names, or more failures than runs (two numbers not counting the same thing), is "could not tell", never "well": a misspelt field read as nought would let every release pass unwatched. Three such answers in a row end the watch and tell a person. A part missing from `before` is fine: it has no history.

A part's name starts with a letter or digit, and `"min_errors"` is a whole number.

`since` must count from the release to now, every time it is asked: the numbers grow through the watch. `before` can be any stretch you choose that shows what normal is.

These rules were taken from a watch that has guarded a production system since November 2026, and the factory's answers were checked against that program's on 200,000 sets of numbers: none differed.

When the counts say a release has gone wrong, the issue lists each part with its numbers. After an undo, the counts cannot say whether things are well again, because they count everything since the release; if you also gave a check, that is asked.

All commands must be runnable as written: a script named by itself needs its executable bit, or name the program that runs it (`python3 scripts/live_check.py`).

Each command is a program and its arguments, run without a shell. For pipes or several steps, write a script and name it.

## Running it

A job in your release workflow, after production. It needs whatever your two commands need (a checkout, your cloud role), plus a checkout of Open Factory Floor and `issues: write`:

```yaml
  watch:
    needs: production
    runs-on: ubuntu-latest
    timeout-minutes: 60                                  # --minutes plus the undo's time (--undo-seconds, 15 minutes unless said) plus ten: if GitHub stops the job while it looks, nothing is undone and nobody is told
    permissions: {contents: read, issues: write}
    steps:
      - uses: actions/checkout@<commit>                     # your own repository, for your two scripts
      - uses: actions/checkout@<commit>
        with: {repository: openfactoryfloor/factory, ref: <commit>, path: .factory, persist-credentials: false}
      - run: python3 -m pip install --require-hashes --only-binary :all: -r .factory/requirements.txt
      - env:
          GITHUB_TOKEN: ${{ github.token }}
          PYTHONPATH: .factory
        run: python3 -m factory.watch --line api --minutes 30 --check "scripts/live_check.sh" --undo "scripts/undo_release.sh"
```

And in the factory file, so that a release that went wrong holds the next one:

```yaml
      - gate:
          unattended: true
          hold_when:
            - open_action: watch-failed
```

| Setting | Unless said | Meaning |
|---|---|---|
| `--minutes` | 30 | How long to watch |
| `--every` | 5 | Minutes between looks. After a look that was not "well" it looks again one minute later |
| `--confirm` | 2 | Looks in a row that must say "not well" before the release counts as gone wrong |
| `--lost` | 3 | Looks in a row that could not tell, before the watch gives up |
| `--min-errors`, `--rate-floor`, `--rate-multiple` | 5, 0.02, 3 | The counts rules above |
| `--check-seconds`, `--undo-seconds` | 120, 900 | How long one look (the check, and the counts), and the undo, may take |

## What happens

- **Well to the end:** the job passes. Nothing is written anywhere but the run's summary.
- **Not well, twice with no "well" between:** the release has gone wrong. (A look that could not tell, between two that said not well, does not clear the first.) The undo runs, once. The check runs once more, to say what state things were left in. An issue is opened, assigned to the people under `people.action_needed`, and the job fails.
- **Could not tell, three times in a row:** nothing is undone, since nothing is known to be wrong. But nobody is watching, so the same issue is opened, saying that, and the job fails.

The issue says what happened, whether the release was undone, whether the live system was well afterwards, and what to do. While it is open, every unattended release on the line is held. A person closes it; nothing else does. If it happens again while the issue is open, a comment says what happened that time.

## What to know

- **One bad look never undoes a release.** A check can fail for a moment by itself. Raise `--confirm` if yours is jumpy. With counts the second look reads nearly the same numbers as the first, so it protects less: there the protection is the rules themselves, and `--min-errors` is the one to raise.
- **The undo does not fix the branch.** The branch still holds the change that went wrong, and the next release would send it out again. Revert or fix it first. The issue says so, and holds the line until then.
- **The undo undoes what your command undoes.** If a release also changed a database or a setting and your undo puts back only code, say so in your own notes: the factory cannot know.
- **A failed watch makes the run fail, and a failed run is not counted as a release** by the [gate](RELEASE.md). The next release is then judged against the release before, which is the cautious reading whether or not the undo worked.
- **While the watch runs, the run has not finished.** If your release workflow has a `concurrency` group for the whole workflow, the next release waits for the watch, which stops two releases landing inside one watch. The price is that everything about the second merge waits up to `--minutes`: its tests and its staging as well as its release, and the run of the first shows as unfinished throughout. To avoid that, run the watch in a workflow of its own: see below.
- **Nothing your check or undo prints is copied into the issue.** Their output stays in the run's log, where GitHub hides secrets. From the counts, the issue carries the names of the parts that rose and their numbers, and nothing else: do not put anything private in a part's name.
- **The check's token.** Your commands run with the job's environment, the GitHub token included, as any step of your own would.
- **If the issue cannot be written** the job still fails, and the run's summary says so.
- **The watch leaves one notice on its job** (`factory-watch`), saying how it ended. The record reads it back, so that a release the watch undid is recorded as undone.
- **The watch undoes by itself only when it knows the release it watched is still the one live for its line** (from 0.124.0). An undo puts back what was there before, so it is a destructive act on production. Whenever the watch cannot establish that, it does not undo, and it opens the `watch-failed` issue, which holds the line, saying exactly what it could not tell; a person decides. It never reasons "could not read, so carry on". Before an undo it judges every later run of the line's release workflow on the releasing branch (started by a push or by hand), each by itself:
  - **Released, or may have:** with `--release-job`, that job succeeded in some attempt, or is queued or under way; without it, the gate said go in some attempt. Nothing is undone, and the issue says the line was released again (`superseded`).
  - **Known not to have released:** the run has finished, and with `--release-job` that job did not succeed in any attempt; without it, the gate ran in every attempt and never said go.
  - **Anything else is not known:** a run still going that has not shown it will not release, one whose jobs cannot all be read (a failed read, more than ten pages, fewer listed than GitHub counts), one with no gate job to read and no `--release-job`, a list of runs that cannot be read or may leave runs out (more than one page since this release, or more than 20 later runs). Nothing is undone, and the issue says what could not be told (`undo-held` in the record).
  - In a re-run, an earlier attempt of the same run that started an undo (its "undoing", "undone" or "undo did not finish" notice), or earlier attempts whose notices cannot be read, also means no undo: running it again could put back an older version still.
  - A watch run as a job of the release workflow needs its line to name the release `workflow` in `factory.yml` (as the setup guide does) for the question to be asked; without it, it never undoes by itself, and says so. Give it `--release-job` where the line's releases are not decided by the factory's gate. **So a watch run as a job of the release workflow is not unchanged on a first attempt:** it now reads the line and the branch, and asks this question, before any undo.
- **An undo is said to be starting before it starts** (from 0.124.0): a notice of its own, `factory-watch-undoing`. From then until the issue and the watch's final notice are written, a stop that GitHub signals (a cancel, or the job's time limit: GitHub signals first and ends the job a few seconds later) is caught. During the undo it ends the undo's wait at once, and the issue says "The undo was started, and the job was stopped before it ended (cancelled, or out of time). What is live now is NOT KNOWN", with the notice `undo-failed`. During the look after the undo, that look is given up, and the issue says the release was undone and whether the live system is well now could not be told. While the issue is being written, the stop is only noted, so the writing goes on. **What is guaranteed:** if the issue and the notice can be written in the few seconds GitHub leaves, they are; if the machine is lost, or GitHub ends the job before they are written, the record still reads the notice that the undo was starting as an undo that did not finish. So an undo, once begun, is never read as "nothing was undone". Only those last cases leave no issue: look at a watch run that ends without one.
- **A re-run long after the release does nothing** (from 0.124.0). GitHub's "Re-run failed jobs" and "Re-run all jobs" both run the watch's job again, in a new attempt of the same run, perhaps days later. A watch in a workflow of its own, started by the release, always refused a release that finished more than an hour before, on every attempt. Now a watch run as a job of the release workflow refuses too, in any attempt but the first, when its run last released more than an hour ago. That is dated only from a real release: the `completed_at` of the `--release-job` where it succeeded, or, without it, of the gate's go job in an attempt in which the gate said go, never from any other job. So a re-run of the watch alone, long after, looks at, concludes on and undoes nothing, and its run is red; but "Re-run all jobs", which releases again, is watched as any release is. When it cannot be dated so (the jobs cannot all be read, no gate went and no `--release-job` is given), it refuses and opens the `watch-failed` issue, which holds the line. `--release-job`, where given, must name a job of the run, or the watch does not start and says so in the issue. A watch started when the release workflow finished (the wiring before 0.91.0) refuses when the release run was last changed more than an hour ago, and opens the issue when that cannot be read.

**A shorter watch costs less** on a private repository, where the watch's job is billed for every minute it holds its machine. Thirty minutes, the starter's, is about 31 to 35 billed minutes for each release; fifteen about 16 to 19; ten about 11 to 14 ([minutes](COST.md#minutes)). `--every` alone saves nothing: the machine is held throughout. A short watch catches what breaks at once, and misses what takes time to show (a nightly job, failures that build up slowly, a cache that runs out). With `--counts` a short watch sees fewer calls, so a rise may not reach `--min-errors` in time: lower it with the minutes. Keep 30 or more where faults take time to show.

## A workflow of its own

Run as a job of the release workflow, the watch keeps the run open until it ends. Run in a workflow of its own, it does not: the release run finishes when the release does, the next merge's tests and staging start at once, and only the next *release* waits for the watch to end. This is also the place for a watch that needs a stronger cloud role than the rest of the release.

**The release starts its own watch.** The last job of the release workflow, after production has succeeded, starts the watch workflow on the releasing branch and hands it the release run's id. So every release is watched, however it was started: by a merge, by a person, or by [the batching timer](BATCHING.md) with its workflow's own token. (GitHub starts no `workflow_run` workflow for a run that a workflow's own token started; a `workflow_dispatch` start is the exception GitHub documents, and is what the release uses. No extra credential is needed.)

**1. The release workflow's last job.** In `starter/factory-release.yml` it is already there, as `start-watch`:

```yaml
  start-watch:
    needs: production
    if: ${{ !cancelled() && needs.production.result == 'success' }}      # exactly this: see below
    permissions: {actions: write, contents: read, issues: write}
    uses: openfactoryfloor/factory/.github/workflows/release-watch-start.yml@<commit>
    with:
      factory_ref: <commit>
      line: api
      watch: release-watch.yml
```

**Keep its `if:` exactly as it is.** Without one, GitHub skips the job whenever any job before production was skipped (a second gate that is not used, an optional step), even though production succeeded; a skipped job does not turn the run red, so the release would count as done with nothing watching it and nobody told. The condition runs it whenever production succeeded, and not in a run that was cancelled. Its job that starts the watch has `actions: write` and nothing else, runs no code but the request, and holds none of production's credentials; production gains nothing. **If the watch cannot be started** (the watch workflow does not take `workflow_dispatch`, its name is wrong, GitHub refused), the run ends red, so it is not counted as a release, and the issue `watch-failed` is opened, which holds the line's unattended releases until a person closes it. A release nobody watches never looks finished and well.

**2. The watch workflow.** It starts only when started (`workflow_dispatch`), and is named by the release run it watches:

```yaml
name: release-watch
run-name: watch after release run ${{ inputs.release_run }}      # exactly this: it is how two watches of one release are told apart
on:
  workflow_dispatch:
    inputs:
      release_run: {description: The id of the release run to watch, required: true, type: string}
permissions: {contents: read, issues: write, actions: read}
jobs:
  watch:
    runs-on: ubuntu-latest
    timeout-minutes: 70
    steps:
      - uses: actions/checkout@<commit>                     # the releasing branch's scripts: no `ref:`
      - uses: actions/checkout@<commit>
        with: {repository: openfactoryfloor/factory, ref: <commit>, path: .factory, persist-credentials: false}
      - run: python3 -m pip install --require-hashes --only-binary :all: -r .factory/requirements.txt
      - env:
          GITHUB_TOKEN: ${{ github.token }}
          PYTHONPATH: .factory
          RELEASE_RUN: ${{ inputs.release_run }}
        run: python3 -m factory.watch --line api --release-run "$RELEASE_RUN" --minutes 30 --counts "scripts/live_counts.sh" --undo "scripts/undo_release.sh"
```

**3. The factory file.** Name both workflows on the line, so the gate knows there is a watch to wait for and the record knows where to read how it ended:

```yaml
  - id: api
    workflow: release.yml
    watch: release-watch.yml
```

**What a started watch refuses.** Anyone who can write to the repository, and any workflow's own token that may start workflows, can start the watch workflow too, with any run id typed in. So before it looks at anything, the watch proves from GitHub's own account what it was given, and does nothing unless all of it holds:

- the id is a plain run id (digits, as GitHub gives them). Otherwise it ends at once, red;
- the watch was started on the releasing branch, and the factory file names this workflow as the line's `watch`. Started elsewhere it ends green; not named, red;
- the run has finished (the watch waits up to ten minutes for it: the release starts its watch from its own last job), and is a release of this line, by the same reading the gate uses to find the last release: this repository, the line's release workflow, the releasing branch, started by a merge or by hand, succeeded, and the gate said go in it. A run that is not ends the watch green, as before: there is nothing to watch. One that had not finished after ten minutes ends it red;
- it is the line's newest release: no other release of the line finished that was started later. Otherwise green: the newer release has its watch;
- it finished no more than 60 minutes ago. Otherwise red: a watch started now would judge a stretch it never saw, and could undo a release long settled;
- no other watch is already on it (below). Otherwise green.

A watch that refuses undoes nothing, opens and comments on no issue, and leaves no notice for the record. Red means "a release may be going unwatched": look at it. Green means there was plainly nothing for it to do.

**One watch for one release.** Each watch run is named `watch after release run <id>`. A watch stands down, green, when another run of the same watch workflow names the same release run and is numbered before it, was started from the releasing branch by `workflow_dispatch` (or by `workflow_run`), was made after the release run began (a watch of an earlier attempt does not count), and has not finished, or finished well or not after the release did (one cancelled, or that ended before the release did, watched nothing to the end). A run so named is a watch of that release whoever started it: it runs the workflow file on the releasing branch, which a pull request had to bring in, and it proves the rest before watching. So a second start of the same release, by a person, a retried request, or a workflow that still also starts on `workflow_run`, does not watch twice or undo twice.

What `--release-run` does:

- **Decides whether there is anything to watch.** A run that held, failed before releasing, released nothing on this line, or was on another branch ends the watch at once, green. A run counts as a release when it succeeded and the gate said go in it. If a release can be live in a run that later turned red (a tidy-up step after it failed), also give `--release-job "<the name of your job that does the releasing>"`: the run is then watched whenever that job succeeded. The name must be exactly one job's, as GitHub shows it; if it is no job's, the watch fails rather than watch nothing.
- **Tells your commands which release.** They are run with `FACTORY_RELEASE_RUN`, `FACTORY_RELEASE_HEAD` (the commit) and `FACTORY_RELEASED_AT` (when it went out) in their environment, so your counts can count from the right moment.
- **Never undoes over a later release.** Just before the undo, the watch asks whether the line has been released again, or is being. If so the undo is not run, since putting back what was there before would take the later release away too; the issue says so. (The gate's wait, below, means this should happen only when a person released by hand during the watch.) A later run counts once the gate has said go in it, even if its release then failed part-way: what is live is then not known, and the undo is left to a person. If the question cannot be answered at all, the undo runs: a release known to be wrong is the surer harm.
- **Writes the issue about the release,** not about its own run.

What the gate does, for a line that names `watch`:

- **A release that would go out unattended first waits** until no run of the watch workflow is queued or going, no run of the release workflow finished in the last two minutes (its watch may not be listed yet), and no other run of the release workflow is still going in which the gate has already said go (that release is on its way out, and its watch follows it). Two releases inside one watch could leave live the code the first watch meant to take away. Then it asks everything again, because the watch may just have ended badly.
- **It waits up to 75 minutes** (`watch_wait_minutes` on the gate's workflow, 1 to 180), then holds and tells a person. Set it above your `--minutes`. If GitHub cannot be asked, it holds.
- **A release a person starts by hand does not wait for the watch.** But one gate decides at a time for a line, so if a merge's gate is already waiting, the person's run queues behind it. To release at once, cancel the waiting run first; what it carried goes out with yours.
- **Only the newest waiting run is kept.** GitHub keeps one run queued behind a gate that is deciding and cancels an older queued one when a newer arrives. Nothing is lost: the newest run releases everything merged since the last release. But the older run shows as cancelled.
- **A release run stuck part-way** (waiting for an approval, say) after its gate said go makes later merges wait, then hold. Finish or cancel it.

What to know:

- **The release run has succeeded before the watch ends,** so a release the watch undoes still counts as the last release when the gate next works out what has changed. What keeps the undone change from going out again unattended is the watch's issue, which holds the line until a person closes it: fix or revert on the branch first, as the issue says.
- **The watch runs the releasing branch's copy of its workflow and scripts,** the branch the release ran on. (A watch started by `workflow_run`, before 0.91.0, runs the default branch's.) Do not download anything a run produced and execute it.
- **A change to the watch workflow holds the next release,** as a change to any workflow file does (it holds even if the gate's `not_in_release` names it).
- **On the wiring before 0.91.0, a release started with a workflow's own token is not watched.** GitHub starts no `workflow_run` workflow for a run that a workflow's own token started. So where any line released by the same release workflow names a `watch` that its release does not start itself, the [batch timer](BATCHING.md#a-token-for-the-timer) starts that workflow only with a token of its own (`timer_token`); without one it starts nothing and tells a person. On the wiring from 0.91.0 the release starts its own watch, by the `workflow_dispatch` exception, so the timer's own token is enough. A merge, a person's start and an agent's `batch` under its person's own login are watched either way.
- **If the watch's run cannot read the release it is for,** it fails and says that nothing is being watched. Nothing is undone and no issue is opened: the red run is how a person sees it.
- **The gate waits for any watch.** It waits while any run of the watch workflow is unfinished, which a watch someone else started counts as too: such a start can only make the next release wait, or hold.
- **Nothing in the factory checks afterwards that a release was watched.** The way to know is the release run itself: its last job, `start-watch / factory-release-watch-start`, is green, and one run of the watch workflow is named `watch after release run <that run's id>`. A `start-watch` that shows as skipped, or is not there, means that release went out with no watch. The moment to look is when either workflow file changes: a change to the release workflow or to the watch workflow holds the next release for a person, so the wiring is never changed without a person seeing it. **The release that person then starts by hand runs on the changed wiring**: look at its `start-watch / factory-release-watch-start` job and at its watch run before walking away. And without a token of its own, the batching timer (and `batch` run inside a workflow) starts a release workflow only when every line it releases that names a separate `watch` is recognised at the releasing branch's tip (`watch.release_starts_watch`): the line's watch workflow takes `workflow_dispatch` with a `release_run` input and has the `run-name` that names it by that input, and the release workflow has a job calling `release-watch-start.yml` for that line and that watch, needing `production`, with exactly the condition above. If any such line is not recognised, or its files cannot be read, it starts nothing and tells a person.
- **A run cancelled after production** is not a release (it did not succeed), so the next gate judges what it carried again; but nothing starts its watch and no issue is opened. Cancel a release run only before production, or look at the live system yourself.
- **A cloud role the watch assumes must trust the releasing branch.** The watch now runs from the releasing branch, started by `workflow_dispatch`, where before it ran from the default branch, started by `workflow_run`. If the role's trust names a branch (an OIDC subject such as `repo:OWNER/REPO:ref:refs/heads/main`) it must be the releasing branch's; if it names the event, it must allow `workflow_dispatch`. Let it trust only that branch: anyone who can write can start the watch on another branch with a workflow file of their own, and that run must not get the role.
- **A watch started some other way is not a new way to undo.** Without the checks above, anyone who could start the watch could have it watch an old release and undo it during an unrelated fault. With them, the most a hostile start can do is watch the newest release within its first hour, which the release's own watch is already doing: the later of the two stands down.

## Before 0.91.0: started by `workflow_run`

Until version 0.91.0 the watch workflow started on `workflow_run`, when the release workflow finished. **GitHub does not start a `workflow_run` workflow for a run that a workflow's own token started**, so a release started by the batching timer (or by any other workflow's own token) went out, passed, and was never watched, and nothing said so. A release started by a merge or by a person was watched.

A watch on that wiring keeps working exactly as before for releases started by a merge or by a person: it is started by GitHub, asks nothing of the checks above (none of them could be forged there), and watches whatever finished run it was handed that was a release. It stands down only if a watch the release itself started is already on the same release.

**To move**, in one pull request, with both commit ids moved to 0.91.0 or later:

1. In the release workflow, add the `start-watch` job above, after `production`, naming the line and the watch workflow's file name, with its `if:` exactly as shown. Without it GitHub skips the job whenever any earlier job was skipped, and the release goes out unwatched with the run still green.
2. In the watch workflow, replace the `workflow_run:` trigger (its `workflows:` and `types:` lines) with the `workflow_dispatch:` trigger and its `release_run` input, add the `run-name:` line exactly as above, and set `RELEASE_RUN` from `${{ inputs.release_run }}`.
3. Remove the watch workflow's `concurrency:` group, which was keyed on the `workflow_run` event: two watches of one release are now told apart by the watch itself.
4. Raise the watch job's `timeout-minutes` by ten: the watch may wait up to ten minutes for the release run to finish.
5. Check that the line names `watch:` in the factory file, and that its gate has `open_action: watch-failed`.
6. After it merges, make one small release and look at its run: its last job, `start-watch / factory-release-watch-start`, succeeded, and one run of the watch workflow, named `watch after release run <that run's id>`, is watching it. **A `start-watch` that shows as skipped is the failure to look for**: a green release run with no watch run named for it means the wiring is wrong, and that release is not watched. Nothing in the factory checks this afterwards: look now, and again whenever either workflow file changes (such a change holds the next release for a person). **The release a person then starts by hand runs on the changed wiring**: look at its `start-watch / factory-release-watch-start` job and at its watch run before walking away.
7. If the watch assumes a cloud role, move the role's trust to the releasing branch and `workflow_dispatch` (above) in the same pull request; otherwise the first watch cannot reach the live system and ends "could not tell".

**Move the two files in one pull request.** Half moved one way, it is safe: a release workflow with the new job and a watch workflow that does not take `workflow_dispatch` cannot start the watch, so the release ends red and the issue holds the line (the old watch still watches releases started by a merge or a person). A watch workflow that takes both triggers gets two runs for a merge's release; the `workflow_run` one stands down. **Half moved the other way, it is not:** a watch workflow moved to `workflow_dispatch` alone, with a release workflow that has no `start-watch` job, is started by nothing, and the release goes out green and unwatched. That order must never land alone. Nothing afterwards says so: the release run is green, and only the missing watch run shows it.

## What is not built

- Different rules for different parts, beyond each part's own least number of failures.
