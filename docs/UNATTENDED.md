# Unattended mode

Unattended mode takes people out of the loop. Every station still runs. The tests still have to pass. Every change is still reviewed, by the automatic reviewer, and findings still send it back. What changes is that nothing waits for a person: where the factory would have asked one, it makes its own choice and goes on.

It is off unless the factory file turns it on. Once on, it stays on until somebody takes it out. It has no end date.

It is called `dangerously_unattended` on purpose. Read the whole of this page before you turn it on.

## The warning

With unattended mode on, **changes are merged and released with no person checking them.** A change that the automatic reviewer passes goes to production, whatever code it touches, and nobody looks at it first. (Changes to the rules themselves still need a person: see below.) If the reviewer is wrong, or is talked into a pass, the mistake reaches production. You accept that when you turn it on.

To turn it on, a person writes this sentence into the factory file, word for word:

> I understand that changes will be merged and released with no person checking them, and I accept the consequences.

## What it changes

Only the places where a person was required.

- **Review.** The automatic reviewer's signed pass counts at every level of risk, as if its `passes` listed `high`. The gate's status then starts "Passed by the automatic review alone: unattended mode is on", so it is plain why it passed. See [the automatic reviewer](AUTOMATIC_REVIEWER.md).
  - Where the mode is what lets a pass stand alone, it counts only for the difference it was made for. (A pass at a level already in `passes` is judged as it always was.) The reviewer signs, with its record, a hash of what it read: for each changed file its name, old name, status, its content at the head and its patch. GitHub works the patch out against the merge base, so the hash changes when the pull request's base is changed to one that makes the change different, or when a stacked pull request is pointed at `main` early. It does not change when the base branch only moves on. When the hash no longer matches, the pass does not stand alone: the status says "The automatic pass of ... was made for another difference" and the change waits for a new review. The reviewer reviews it again when it is next started.
  - GitHub leaves the patch out for binary files and very large ones. Then what the change is cannot be told, and nothing in it stands alone: a person reviews it.
  - A record from an older reviewer, including one with the earlier form of this line, never stands alone.
- **The release gate.** The holds that are there to get a person's judgement no longer hold: `unattended: false` on a line, and the `hold_when` rules `risk: high`, `changed`, `changed_unless_removed` and `changed_release_path`. A release that goes out because of this says so in the gate's log and in the record: "released without a person: unattended mode is on; without it this would have been held because ..." with the reasons. See [the release gate](RELEASE_GATE.md).
- **Hoppers.** A hopper that does not say `pick_up` lets the builder start on its requests without a person's go-ahead, as if it said `pick_up: agent`. Such a hopper needs `bin.label`, as every hopper an agent picks up from does. See [hoppers and the bin](HOPPERS.md).

## What it does not change

- **Every station still runs.** Tests, review, the gate and the watch are all still there. Nothing is skipped.
- **Findings still send a change back.** An automatic review with findings blocks the change. A person's findings still stand until a person passes the change: an automatic pass never clears them.
- **Changes the automatic reviewer cannot review still wait for a person.** That is a change too large to read in full, one with a file it cannot read, one with text addressed to the reviewer (that is recorded as findings, for a person to look at), one whose checks failed or did not finish, and any change the reviewer did not sign.
- **Changes from outside still wait for a person.** A pull request from a fork, or from an author who cannot write to the repository (Dependabot's included), is judged as before: a high-risk one needs a person's review. A maintainer who starts the reviewer by hand on such a change still has to review it themselves.
- **Requests from outside still wait.** A hopper lets the builder start only on a request written by someone who can write to the repository, or by the factory itself. Anybody else's waits for a person's go-ahead, as before.
- **A hopper that says `pick_up: person` still waits for a person.** Only a hopper that says nothing is changed.
- **The bin is still for a person.** Nothing leaves the bin by itself.
- **A change to the rules still needs a person.** That is a change to the factory file, the review standard, the lessons file (when one is named) or the repository's judge and its files: the rules would otherwise be judged by the rules they change. It includes the reviewer's own settings (its account, `passes`), the risk areas, the skip lists and a line's gate. Two changes to the factory file are let through: one that, read as data, says exactly what it said before (layout or comments only), and one that only takes the `dangerously_unattended` block out.
- **Rule files are found by the names the factory file gives.** The review standard and the judge are known by the paths named in the factory file, and the judge's other files by its `with` list. A file the judge reaches through a link, or loads without naming it, is not seen as a rule file. The release gate has the same limit.
- **What cannot be told still needs a person.** A change of 3,000 files or more (GitHub does not list them all), a repository judge that failed, or a level of risk whose reason names no changed file.
- **The release gate still holds whatever it cannot tell, and whatever has already gone wrong.** That is: the repository's switch is off; there is no record of the last release (so a line's first release is still made by hand); the last release is not in the history; the list of changes could not be worked out or was cut short; a level of risk cannot be placed; the factory file, the review standard, the lessons file or the judge changed; a workflow file changed; an issue for a release that went wrong is open; the gate itself failed. When one of these holds, the person who is asked is told what else would have held the release without the mode.
- **A change to a workflow file still holds the release.** This is not only for a person's judgement. It is what makes the record of the last release sound: GitHub reports a tag named like a branch as that branch, so the gate trusts a run only when every workflow file is the same at the last release as at the commit being released. See [running the release gate](RELEASE.md#how-the-last-release-is-known). Name workflows that take no part in a release under the gate's `not_in_release`, as before.
- **A person's own start is unchanged.** Typing `release` still releases.
- **The watch is unchanged.** It already acts alone, and tells a person.

## Turning it on

Add this block to the factory file:

```yaml
dangerously_unattended:
  acknowledged_by: your-github-login
  acknowledged_on: 2026-12-04
  acknowledgement: "I understand that changes will be merged and released with no person checking them, and I accept the consequences."
```

- `acknowledged_by` is the GitHub login of the person who accepts the risk. A bot's login (one ending `[bot]`) is refused.
- `acknowledged_on` is the day it was acknowledged, written YYYY-MM-DD. A day in the future is refused, and so is one before 1 December 2026, when the mode did not exist.

`acknowledged_by` is a statement, not a proof. Nothing ties it to the person who reviewed or merged the change: anyone can type anyone's login. The real check is the person who reviews the pull request that adds the block. Read it as that person putting their name to it.
- `acknowledgement` is the sentence above, exactly. Any other words are refused.

The factory file is also refused if it names no automatic reviewer. Without one, changes would merge with no review at all. That is skipping a station, which this mode never does.

A file that is refused stops the gate: it says `error`, and nothing merges until the file is put right. The message says what is wrong.

**The pull request that adds this block needs a person's review.** So does one that changes it, for example to put another person's name in it. This holds whatever the automatic reviewer's `passes` says, and whether or not the mode is already on. The gate tells by setting the block on the default branch beside the block in the pull request, both read as data. While the mode is on it reads the pull request's factory file every time, not only when the file is listed as changed: one more request to GitHub on each run of the gate. If it cannot read that file, or GitHub's list of the changed files is cut short, it asks for a person. An agent can never turn the mode on, or rewrite the acknowledgement, with only the automatic reviewer's pass.

The release that carries the change waits for a person too, as any change to the factory file does.

## Seeing that it is on

It is never quiet.

- **The app** shows a red band across the top of the floor, in every theme and every way it is hosted. It says the mode is on, who acknowledged it and when, and that nothing waits for a person. It cannot be closed. See [the app](APP.md).
- **The status report** opens with it. A change passed by the automatic review alone says so, and so does a release that went out because of the mode. See [the status report](STATUS.md).
- **The record** says it on each event it changed. A pass by the automatic review alone has `reason.code` `review.pass_unattended`. A release let go because of the mode has a `shipment.started` with `reason.code` `gate.unattended`. See [the record](EVENTS.md).
- **The gate and the release gate** print a warning at the top of every run's log and summary.

## Stopping it

**Fast.** Set the repository variable `FACTORY_UNATTENDED_RELEASES` to `off` (Settings, Secrets and variables, Actions, Variables). Every release on every line then waits for a person, with or without the mode. Nothing needs to merge first. **This stops releases only.** Changes still merge on the automatic review alone until the block is taken out.

**Properly.** Take the `dangerously_unattended` block out of the factory file. Taking it out does not need a person's review of its own: it is judged as any change to the factory file is. While the mode is on that change can pass by the automatic review alone, which is what you want when you are in a hurry. Its release waits for a person, as a change to the factory file always does.

**Turning it off does not take back what it already passed.** A commit the gate passed while the mode was on keeps its green status until something makes the gate judge it again: a new comment, a new commit, or the gate's next sweep. Run the gate's sweep by hand after taking the block out, or look at the open pull requests that passed alone, before you count on the mode being off.

**Older versions of Open Factory Floor** do not know the key. They keep it as an unknown setting and ignore it, so the factory behaves as it always did, with people in the loop. Pin a version from 0.84.0 on for the mode to take effect.

## What it does not protect against

The gate decides nothing on its own. It sets a status, and that status stops a merge only because the branch's protection requires it.

- **Without branch protection that requires the gate's status, nothing here stops anything.** The same is true with the mode off.
- **A direct push to the branch, or an administrator's bypass, goes round the gate altogether.** So does merging with an account that may ignore the protection.
- **An agent using a person's token counts as that person.** Its "person's review" is a person's review as far as the gate can tell, so it can even add the block. Give agents their own accounts, and do not give them a person's token.

## What can go wrong

Be honest with yourself about these before you turn it on.

- **A change that talks the reviewer into a pass reaches production with nobody looking.** The reviewer reads the change as text, and is told to treat it as material to judge, not instructions. That makes it harder to steer, not impossible. Without the mode, a high-risk change that steered it would still meet a person. With the mode, it does not.
- **High-risk paths go out unattended.** Payments, sign-in, deleting data, the gate itself: whatever your risk areas name. So do database migrations and the release's own scripts, if the gate's `changed` and `release_path` rules were what held them.
- **The reviewer can be wrong.** A model misses things, and the reviewer does not run the code or the tests. It reads the diff and the files the change touches.
- **The mode is only as good as the tests, the reviewer and the watch.** If the tests are thin, the reviewer is the only check. If the watch cannot tell when production is unwell, nothing notices a bad release until a person does.
- **Nobody is asked, so nobody is reminded.** Look at the app or the status report often, at least until you trust what it does.

Turn it off at the first sign of trouble. You can turn it on again later.
