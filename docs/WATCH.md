# The watch after a release

A release that passed every test can still be wrong in ways only the live system shows: a function that now fails one call in ten, a page that is slow, a job that fails the next time it runs. **The watch keeps asking whether the live system is well for a while after a release, and undoes the release if it is not.**

The factory does not know where your project is hosted. So you supply two commands of your own, and the factory supplies everything round them: when to look, when a bad look counts, running the undo once, telling a person, and holding later releases.

## Your two commands

| | What it does | How it answers |
|---|---|---|
| **The check** | Asks the live system whether it is well. Whatever "well" means for you: a page answers, the error rate is no higher than last week, a queue is not growing | Exit `0`: well. Exit `10`: **not well**. Anything else, or taking too long: could not tell |
| **The undo** (optional) | Puts back what was live before the release | Exit `0`: done |

**"Not well" is `10`, not `1`, on purpose.** A script that crashes ends with `1` (an uncaught error in Python or Node, a failed command under `set -e`), and a check that crashed has not seen the live system. So only a check that looked, found the live system unwell, and said so with `10` can undo a release. Everything else, a crash included, is "could not tell", and the watch never undoes a release on the strength of that.

Both commands must be runnable as written: a script named by itself needs its executable bit, or name the program that runs it (`python3 scripts/live_check.py`).

Each command is a program and its arguments, run without a shell. For pipes or several steps, write a script and name it.

## Running it

A job in your release workflow, after production. It needs whatever your two commands need (a checkout, your cloud role), plus the factory and `issues: write`:

```yaml
  watch:
    needs: production
    runs-on: ubuntu-latest
    timeout-minutes: 60                                  # at least twice --minutes: if GitHub stops the job, nothing is undone and nobody is told
    permissions: {contents: read, issues: write}
    steps:
      - uses: actions/checkout@<commit>                     # your own repository, for your two scripts
      - uses: actions/checkout@<commit>
        with: {repository: theaiengineers/factory, ref: <commit>, path: .factory, persist-credentials: false}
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
| `--check-seconds`, `--undo-seconds` | 120, 900 | How long one look, and the undo, may take |

## What happens

- **Well to the end:** the job passes. Nothing is written anywhere but the run's summary.
- **Not well, twice with no "well" between:** the release has gone wrong. (A look that could not tell, between two that said not well, does not clear the first.) The undo runs, once. The check runs once more, to say what state things were left in. An issue is opened, assigned to the people under `people.action_needed`, and the job fails.
- **Could not tell, three times in a row:** nothing is undone, since nothing is known to be wrong. But nobody is watching, so the same issue is opened, saying that, and the job fails.

The issue says what happened, whether the release was undone, whether the live system was well afterwards, and what to do. While it is open, every unattended release on the line is held. A person closes it; nothing else does. If it happens again while the issue is open, a comment says what happened that time.

## What to know

- **One bad look never undoes a release.** A check can fail for a moment by itself. Raise `--confirm` if yours is jumpy.
- **The undo does not fix the branch.** The branch still holds the change that went wrong, and the next release would send it out again. Revert or fix it first. The issue says so, and holds the line until then.
- **The undo undoes what your command undoes.** If a release also changed a database or a setting and your undo puts back only code, say so in your own notes: the factory cannot know.
- **A failed watch makes the run fail, and a failed run is not counted as a release** by the [gate](RELEASE.md). The next release is then judged against the release before, which is the cautious reading whether or not the undo worked.
- **While the watch runs, the run has not finished.** If your release workflow has a `concurrency` group for the whole workflow, the next release waits for the watch, which stops two releases landing inside one watch. The price is that a second merge waits up to `--minutes`. To avoid the wait, run the watch in a workflow of its own started when the release finishes; the next gate then does not wait for it, and a release can go out over one still being watched.
- **Nothing your commands print is copied into the issue.** Their output stays in the run's log, where GitHub hides secrets. The issue holds only the factory's own words and a link to the run.
- **The check's token.** Your commands run with the job's environment, the GitHub token included, as any step of your own would.
- **If the issue cannot be written** the job still fails, and the run's summary says so.

## What is not built

- A comparison with how the system was before the release. Your check decides what "well" is; if it should compare with last week, it does that itself.
- Watching more than one thing with different rules. One check, one answer.
- Releases, watches and undos in the [record](EVENTS.md), so they do not yet appear in the status report or the record page.
