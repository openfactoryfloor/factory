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
| Who started it | A push to the releasing branch is a merge. `workflow_dispatch` on the releasing branch with exactly `release` typed is a person. Anything else is neither, and holds |
| The switch | The repository variable `FACTORY_UNATTENDED_RELEASES`. Unset, `on`, `true`: on. `off`, `false`, `0`, `no`, `disabled`, `stop`: off. Anything else is not understood, and holds |
| The settings | `factory.yml` at the commit being released. It is on the releasing branch, so it has been reviewed; and a change to it always holds |
| The last release | The newest GitHub deployment in the environment `factory-<line>` that is marked a success **and is genuine** (below) |
| What changed since | GitHub's comparison of the last release with this commit. It lists at most 300 files: at 300 the list is treated as cut short, and holds |
| The level of risk | The factory file's `risk` list; or, when it names a [judge](JUDGE.md), the judge's answer for everything since the last release |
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

A record that fails any of these is passed over and the next older one is tried. A run of the right workflow that was held does not count: its releasing job was skipped. If no record passes, the last release is not known, and the gate holds until a person releases once by hand. That is also how a line's first release is made.

This trusts GitHub's account of its own runs, and trusts that only reviewed code reaches the releasing branch's workflow. Someone who can change that workflow on that branch can already release.

## What a person sees

**When the gate holds**, one issue, assigned to the people under `people.action_needed` in the factory file:

> **What is stopped:** the release of line `api`. Commit `1a2b3c4` passed everything before the gate and was not released.
> **If you do nothing:** it stays unreleased, and so does everything merged after it.
> **What to do:** read the reasons below. If it should go out, start the release by hand: run the workflow `.github/workflows/deploy.yml` on `main` and type `release`.

then each reason with its files. A later merge that is also held brings the same issue up to date and adds a comment; there is never a second. The release that follows closes it.

**When a release does not finish**, `failed` opens an issue that holds every unattended release on the line while it is open. A person finds out what state things were left in, puts it right, and closes it. Nothing closes it automatically. For this to hold the line, the gate's `hold_when` must include `open_action: release-failed`.

## What to know

- **`go` is written `false` before the gate does anything, and `true` only as its last act.** A gate that fails part-way leaves `false`, and the job fails. Use `if: needs.gate.outputs.go == 'true'` exactly: not `!= 'false'`, and not `success()`.
- **A hold whose issue could not be written still holds**, and the job fails so that someone notices.
- **The issues are anyone's to open.** Someone who can open an issue can hold a line by writing a went-wrong mark in it. That costs a person's time; it cannot cause a release. The gate treats as its own only an issue written by the workflow's account (`github-actions[bot]`): it never updates, closes or counts as "already open" an issue somebody else wrote, so a look-alike cannot stand in for the real one. A workflow that runs the gate with another account's token would not find its own issues again, and would open a new one each time.
- **The judge, if the factory file names one, is run here** as it is for reviews: fetched from the releasing branch, with no token in its environment. See [the judge's guide](JUDGE.md) for what that does and does not protect.
- **Releases on one line should not overlap.** Give the releasing job a `concurrency` group in your workflow; the gate does not serialise them.

## What is not built

- Waiting while the previous release is watched; watching a release; undoing one.
- Events for holds and releases in the [record](EVENTS.md), so they do not yet appear in the status report, the connector or the record page.
- A check again just before production, for a release that waited in a queue.
- More than 300 changed files, or 1,000 open issues: both hold.
