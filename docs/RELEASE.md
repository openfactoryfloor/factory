# Running the release gate

[The release gate's rules](RELEASE_GATE.md) answer whether what has been merged since the last release may go out without a person. This page is about putting them to work: where the gate sits in a release workflow, where its facts come from, and what a person sees when it holds.

**The gate releases nothing.** It answers `go` or not. Your own workflow deploys, and must do so only when the answer is exactly `true`.

## In your release workflow

```yaml
on:
  push:
    branches: [main]
  workflow_dispatch:
    inputs:
      release: { description: 'Type "release" to release by hand', required: false, default: "" }

jobs:
  staging:
    ...
  gate:
    needs: staging
    permissions: { contents: read, issues: write, deployments: read, actions: read }
    uses: theaiengineers/factory/.github/workflows/release-gate.yml@<commit>
    with:
      factory_ref: <the same commit>
      line: api
      typed: ${{ inputs.release }}
  production:
    needs: gate
    if: needs.gate.outputs.go == 'true'
    permissions: { contents: read, issues: write, deployments: write }
    steps:
      - ... deploy ...
      - name: Record the release
        run: python3 -m factory.release released --line api      # after everything has succeeded
      - name: Say that it did not finish
        if: failure() || cancelled()
        run: python3 -m factory.release failed --line api
```

The last two steps need the factory checked out and its one dependency installed, as the reusable workflow does, and `GITHUB_TOKEN` in their environment.

In the factory file, the line's gate must say which run may record a release:

```yaml
released_by: { workflow: .github/workflows/deploy.yml, job: production }
```

`job` is the job's name as GitHub shows it in the run.

## Where each fact comes from

| Fact | From |
|---|---|
| Who started it | A push to the releasing branch is a merge. `workflow_dispatch` on the releasing branch with exactly `release` typed, by an account that is not a bot, is a person. Anything else is neither, and holds |
| The switch | The repository variable `FACTORY_UNATTENDED_RELEASES`. Unset, `on`, `true`, `1`, `yes`, `enabled`: on. `off`, `false`, `0`, `no`, `disabled`, `stop`: off. Anything else is not understood, and holds |
| The settings | `factory.yml` at the commit being released. It is on the releasing branch, so it has been reviewed; and a change to it always holds |
| The last release | The newest GitHub deployment in the environment `factory-<line>`, that is marked a success **and is believed** (below) |
| What changed since | GitHub's comparison of the last release with this commit. It lists at most 300 files: at 300 the list is treated as cut short, and holds |
| The level of risk | The factory file's `risk` list; or, when it names a [judge](JUDGE.md), the judge's answer for everything since the last release. The judge is read from the commit being released, as the factory file is |
| Earlier problems | Open issues carrying this line's went-wrong mark. With a thousand or more open issues the gate cannot be sure it has seen them all, and holds |

What cannot be found out is handed to the rules as not known, which holds, and is noted in the run's summary.

## Which record of a release is believed

Anyone who can push to a repository can create a deployment. So the record is believed only when the workflow run it names is, by GitHub's own account:

- a run in this repository,
- of the workflow `released_by` names,
- on the releasing branch,
- started by a push or by hand,
- at the record's own commit,
- in which the job `released_by` names succeeded.

A record that fails any of these is passed over. A run of the right workflow that was held does not count: its releasing job was skipped. **So `released_by.job` must name a job that runs only when the gate says go**; a job that also runs on a hold would make every held run look like a release. Two lines must not share a releasing job, and two jobs in one workflow must not share its name.

**Which settings a record is checked against.** `released_by` is in the factory file, which a merged change can edit. So each record is checked against `released_by` as the factory file had it **at the release before that record**, never as the commit now being released has it. A change to `released_by` therefore counts only after a release made under the old settings has carried it out, and that release is held for a person, because the factory file changed. Without this a merge could rename the releasing job to one that succeeds in every run, and a forged record naming a held run would be believed and hide the merge.

**Where the chain starts.** A record with no believed record before it is believed only if its run was started by hand, by a person's account. So a line's first release is made by a person, and that is also how to recover when no record is believed: release once by hand. The requirement on `released_by.job` above matters most here: a run started by hand in which the gate held must not show that job as successful.

**Every record of the line is read**, oldest first, so the start of the chain cannot be pushed out of sight by piling newer records on top. The price is a limit: at 300 records in the environment `factory-<line>` the last release is "not known" and every release waits for a person. Clear old deployments from that environment well before then (GitHub's API deletes inactive ones); after clearing, the next release must be started by hand to begin the chain again. Someone who can write deployments can also fill the environment with false records to force this: it costs a person's time and cannot cause a release.

Falling back to an older record is safe: it makes the gate judge more, not less. One edge: a file changed and then changed back between two releases is not in the comparison at all.

This trusts GitHub's account of its own runs. It does not replace protecting the releasing branch: the workflow, the factory file and the judge are all read from the commit being released, so the gate is only as sound as the rule that nothing reaches that branch unreviewed. **Tie your production credentials to the releasing branch** (a GitHub environment restricted to it): a run started by hand on some other branch reads that branch's factory file, which can name itself the releasing branch.

## What a person sees

**When the gate holds**, one issue, assigned to the people under `people.action_needed` in the factory file:

> **What is stopped:** the release of line `api`. Commit `1a2b3c4` passed everything before the gate and was not released.
> **If you do nothing:** it stays unreleased, and so does everything merged after it.
> **What to do:** read the reasons below. If it should go out, start the release by hand: run the workflow `.github/workflows/deploy.yml` on `main` and type `release`.

then each reason with its files. A later merge that is also held brings the same issue up to date and adds a comment; there is never a second. The release that follows closes it. A start that is neither a merge nor a person's (the workflow run by hand without the word, say) holds too, and leaves the issue as it is.

If the factory file names nobody, or GitHub will not accept the names or the label, the issue is still opened, with a warning in the run's log that nobody is notified by it.

**When a release does not finish**, `failed` opens an issue that holds every unattended release on the line while it is open. A person finds out what state things were left in, puts it right, and closes it. Nothing closes it automatically; a later failure adds a comment to it. For this to hold the line, the gate's `hold_when` must include `open_action: release-failed`: without it `failed` still opens the issue and warns in the log that it holds nothing. A hand-started release does not close it either. If the repository has a workflow that closes stale issues, exempt the labels `release-held` and `release-went-wrong`.

## What to know

- **`go` is written `false` before the gate does anything, and `true` only as its last act.** A gate that fails part-way leaves `false`, and the job fails. Use `if: needs.gate.outputs.go == 'true'` exactly: not `!= 'false'`, and not `success()`.
- **A hold whose issue could not be written still holds**, and the job fails so that someone notices.
- **The issues are anyone's to open.** Someone who can open an issue can hold a line by writing a went-wrong mark in it. That costs a person's time; it cannot cause a release. The gate treats as its own only an issue written by the workflow's account (`github-actions[bot]`), under exactly the title the gate gives it, with the gate's mark as its last line: it never updates, closes or counts as "already open" any other. Every workflow in a repository writes as that account, so the title is part of the test; a workflow that let a visitor choose both an issue's title and its last line could still imitate one. A workflow that runs the gate with another account's token would not find its own issues again, and would open a new one each time.
- **A person is an account that is not a bot.** A workflow's own token or an app starting the release workflow with the word typed is refused. An agent acting with a person's own token cannot be told from that person: whether agents may release by hand is for the repository to rule on.
- **Re-running.** Re-running a run that a person started is that person's start again, at the old commit. "Re-run failed jobs" on a run whose gate said go re-uses that answer and does not ask the gate again.
- **The record is written last.** If `released` creates the record and then cannot mark it a success, the record is never believed, and the next release holds as "last release not known" until a person releases by hand.
- **Check the factory out to its own folder** in the production job (for example `path: .factory`, then `PYTHONPATH=.factory`), so that a folder called `factory` in your own repository cannot stand in for it.
- **The judge, if the factory file names one, is run here** as it is for reviews: fetched from the releasing branch, with no token in its environment. See [the judge's guide](JUDGE.md) for what that does and does not protect.
- **Releases on one line should not overlap.** Give the releasing job a `concurrency` group in your workflow; the gate does not serialise them.

## What is not built

- Waiting while the previous release is watched; watching a release; undoing one.
- Events for holds and releases in the [record](EVENTS.md), so they do not yet appear in the status report, the connector or the record page.
- A check again just before production, for a release that waited in a queue.
- More than 300 changed files, or 1,000 open issues: both hold.
