# Setup guide: stage 1

Stage 1 puts two stations in front of every change: the project's own tests, then an independent review. Nothing merges until both pass. This is the stage Open Factory Floor supports today.

This page is written for an agent setting it up with the repository's owner. A person can follow it too. Run [the readiness check](READINESS.md) first; this guide uses its report.

## Rules for whoever runs it

1. **The owner decides; you propose.** Three decisions are theirs and are marked **Owner decides** below: the rules, who reviews, and making the checks required. Do not go past one of those without their answer.
2. **Everything goes in by pull request.** No direct pushes, including the files this guide adds.
3. **Do not weaken anything already there.** If the repository has branch rules or a review habit, add to them. Never replace or remove one.
4. **Never record a review that did not happen.** Not to test the gate, not to unblock yourself. The test in step 9 shows how to see the gate work without one.
5. **Say what you did not do.** If a step was skipped or could not be checked, the hand-over in step 10 says so.

## What you will add

| File in the repository | What it is |
|---|---|
| `factory.yml` | The rules: which checks must pass, which changes need a review, which paths are risky and why |
| `docs/REVIEW_STANDARD.md` | What a reviewer checks and how the result is recorded |
| `.github/workflows/factory-pull-request.yml` | A workflow that does nothing when a pull request is opened or changed, so that the gate can start after it |
| `.github/workflows/factory-gate.yml` | A few lines that call Open Factory Floor's gate at one fixed version |
| A paragraph in the notes agents read (`AGENTS.md`, `CLAUDE.md` or the contributor guide) | How work is done here now |

And one setting: the test checks and `independent-review` become required to merge.

## Step 1. Check readiness

Use the readiness report. If its verdict is not stage 1, stop and give the owner the gaps. If it has an "unknown" in section A, get it answered first. The one exception is A1 graded unknown because Actions are limited to a selected list: only a run settles that, so carry on and watch for it in step 9.

## Step 2. Pick the Open Factory Floor version

```
git ls-remote --tags --sort=-v:refname https://github.com/openfactoryfloor/factory | head -2
```

Take the 40-character id on the line for the newest tag; if a second line for the same tag ends `^{}`, take that one instead. That commit id is the version. Write it down with the tag name; it is used in steps 3 and 6.

Use a version later than v0.76.0: the gate workflow in step 6 starts in a way that earlier versions cannot be started in. (The starter files and the preview this guide uses arrived in v0.2.0.)

Get a copy of Open Factory Floor at that version to work from, in a new directory outside the repository you are setting up. It needs **Python 3.13, 3.14 or 3.15**: its tests pass on 3.13 and 3.15 on a Mac, and on whatever GitHub's runners carry (3.14 at the time of writing; each run of its tests prints the version), and the app's container uses 3.13. 3.10, 3.11 and 3.12 can install its one dependency and should work, but nothing here tests them; 3.9 and older cannot install it. Nor can an Intel Mac on macOS 10.13 or 10.14, whatever its Python: the dependency's oldest file for an Intel Mac is for macOS 10.15. See which Python you have first:

```
python3 --version
```

If it says 3.13, 3.14 or 3.15, carry on. If it says anything else, see whether a 3.13 is there beside it (`python3.13 --version`); if not, install one (on a Mac with Homebrew, `brew install python@3.13`; elsewhere, your system's packages or python.org), and write `python3.13` in place of `python3` in the third line below. Only that line: everything after it uses the environment it makes.

```
FACTORY=$(mktemp -d)
git clone https://github.com/openfactoryfloor/factory "$FACTORY" && git -C "$FACTORY" checkout COMMIT
python3 -m venv "$FACTORY/.venv"
"$FACTORY/.venv/bin/pip" install --require-hashes --only-binary :all: -r "$FACTORY/requirements.txt"
```

Here `COMMIT` is the id you wrote down above. With a Python that is too old (the `/usr/bin/python3` that comes with a Mac's developer tools is 3.9), or newer than 3.15, or on an Intel Mac older than macOS 10.15, the last line stops with `ERROR: Could not find a version that satisfies the requirement pyyaml==6.0.4` (and `No matching distribution found`): the pinned PyYAML has no ready-built file for it, and the install will not build one from source. Delete `$FACTORY/.venv` and make it again with 3.13.

The later steps call this directory `$FACTORY`. If your shell does not keep variables from one command to the next, write the directory's path down and use it in place of `$FACTORY`; a later step that fails with "no such file or directory" on `.venv/bin/python` has lost it.

**Every command that runs Open Factory Floor on your own machine** runs from inside this copy, with the environment's Python: `cd "$FACTORY" && .venv/bin/python -m factory...`, as step 4 does. A plain `python3 -m factory...` stops with "No module named 'yaml'", because the dependency is installed only in the environment. (Inside a workflow on GitHub it is different: the workflow installs the dependency itself, and runs `python3`.)

## Step 3. Write the rules

Copy `starter/factory.yml` from your copy of Open Factory Floor to the root of the repository as `factory.yml`, and fill it in from the readiness report's "For setup" section. [The factory file spec](../spec/factory-file.md) says what each key means. `factory:` is only a name for the group of repositories run this way: the factory's description in the [API](API.md) and every [exported event](EVENTS.md) carry it, and nothing decides anything by it. The organisation's name will do.

**Owner decides** two lists. Put your proposal in front of them with the reason for each entry.

**The risky areas.** For each: a name, the paths, and a `why`. The `why` is shown to the reviewer on every high-risk change, so write what goes wrong for a real person, not what the code is ("moves money; a mistake charges real customers", not "billing module"). If the repository already has rules, as code, that say more than a path can (an edit to one function of a large file, a migration that only adds), it can name them as its judge and keep one set of rules: see [a repository's own judge](JUDGE.md). Fewer, sharper areas are better than many. If everything is high risk, nothing is. A small repository may have only one, usually its workflows; that is a fine answer. Rewrite the `why` of every example you keep so that it is true of this repository.

**The paths a review may skip.** A change that touches only these needs no review at all. The starter names none, so every change is reviewed, Markdown too. Leave it so unless the owner asks. Six things to tell them before they add any:

- A skipped path is skipped even inside a risky area.
- Skipping tests means a change can delete a test, or loosen what it asserts, with nobody looking.
- Generated files are safe to skip only if something else checks they match their source.
- Markdown is not always only words. It can carry instructions that agents follow (`AGENTS.md`, `CLAUDE.md`, a command, a skill, a file one of those points to). Where changes [merge by themselves](MERGING.md), one that is skipped merges with nobody having looked at it. Where a person merges every change by hand, skipping Markdown (`"**/*.md"`) saves a review each time: the starter has the two lines for it, commented out.
- With Markdown skipped, naming a file as a risky area does not help, because a skipped path is skipped first. `never_skip` keeps a file reviewed whatever the skip list says. Set it to the file this repository's agents actually read (the one step 7 adds to), and add any other prose that steers the work, such as a runbook. It needs v0.5.0 or later: an earlier gate ignores the key without saying so.
- If what the project publishes is itself documents kept as Markdown (policies, articles, guides), do not skip Markdown: see [documents](DOCUMENTS.md).

A `factory.yml` made from an older starter has `skip_when_only: ["**/*.md"]` as a live line. It keeps working as it did: nothing changes until you take that line out, and `never_skip` with it.

Two files are always high risk whatever the lists say: `factory.yml` itself and the review standard it names.

Leave [unattended mode](UNATTENDED.md) off. It takes people out of the loop altogether, and is for a project that has run with them for long enough to trust its tests, its reviewer and its watch. It is not part of setting up.

The preview in step 4 follows `never_skip` too, so it shows what the list does.

When the file is filled in, delete the starter's comments about replacing values; `grep -n CHANGE factory.yml` should then find nothing. The gate accepts a file with a placeholder left in: a placeholder path never matches, and a placeholder `why` is shown to reviewers as it stands.

Set `require` under the `testing` station to the test check names from the readiness report. The gate does not enforce that list yet. It is the record of what step 8 makes required, and it is where a later version of Open Factory Floor will read it from.

A risk area may name paths that do not exist yet (the scripts a later step will add): it does no harm, and it is in force the moment they appear.

## Step 4. Try the rules on changes that have already merged

Before anyone depends on the rules, see what they would have said about recent work. From the root of the repository:

```
REPO=$PWD
gh pr list --state merged --limit 30 --json number,title,files |
  (cd "$FACTORY" && .venv/bin/python -m factory.preview --rules "$REPO/factory.yml")
```

It prints one line for each change with its level, then the totals. It calls nothing and changes nothing. A repository with no merged pull requests yet has nothing to try the rules on: the preview says so, and the three pull requests in step 9 are then the first trial of the rules. If it stops with a one-sentence error, the file has a mistake; fix it and run again.

Read the output with the owner:

- A change they think of as risky that shows `code`: a risk area is missing, or its paths are wrong.
- A change they think of as routine that shows `high`: an area is drawn too wide.
- A change that shows `none` and touched something that runs: a skip path is too generous.
- A risk area listed as touched by no change: either a quiet area, or a path that does not match how the repository spells it. Check the path exists.

Change the rules and run it again until the owner is content. Its limits: it sees at most the first 100 files of a change (it marks a change listed with that many) and only the new name of a renamed file, so the real gate can be stricter than this preview on very large changes and on moves. If the file has no `independent-review` station, the preview says so and shows every change as needing no review, because the gate then checks nothing.

## Step 5. Add the review standard

Copy `docs/REVIEW_STANDARD.md` from your copy of Open Factory Floor to the same path in the repository, or point `standard:` in `factory.yml` at a standard the team already has. If the team writes its own, it must keep the record section word for word: the gate reads that marker and nothing else.

## Step 6. Add the workflows

Copy two files from your copy of Open Factory Floor:

- `starter/factory-pull-request.yml` to `.github/workflows/factory-pull-request.yml`, unchanged. Keep its `name:`: the gate starts when a workflow of that name finishes.
- `starter/factory-gate.yml` to `.github/workflows/factory-gate.yml`, and replace `COMMIT`, in both places, with the id from step 2. Then tidy the comment at the top: the lines about copying the file and finding the commit id have done their job; keep the sentences that say when the workflow starts and that it never runs a pull request's code.

**Why there are two.** The gate has to set a status on a pull request, including one from a fork, and may need a secret (the automatic reviewer's key), and it must never run the pull request's code. A workflow started by `pull_request` cannot do that for a fork's pull request: GitHub gives it no secrets and a token that can only read. So `factory-pull-request.yml` starts on `pull_request` and does nothing else; it exists so that its finishing is something to start after. The gate starts on `workflow_run` when it finishes, which GitHub always runs from the default branch, with the repository's secrets and a token that can write. On a fork's pull request the small workflow is the fork's own copy, which the fork can change, so the gate believes nothing it says or leaves behind: it looks the pull request up through GitHub's API from the commit GitHub says the run was for, and reads that pull request's head as it is at that moment. No Actions policy is needed, on a public repository or a private one. (Until v0.76.0 the gate started from `pull_request_target`, which GitHub has not started on a public repository since 2 December 2026 unless the owner allows it by a policy.)

What this means day to day, which the owner should know:

- The gate's first status comes after the small workflow has run: usually some 10 to 30 seconds later than when the gate started straight from the pull request, the time GitHub takes to queue and start one more short job.
- The pull request no longer shows a check called `gate / gate`. A run started by `workflow_run` belongs to the default branch, so its check is not shown on the pull request. The `independent-review` status is unchanged, and its "Details" link still leads to the run. The pull request shows `factory-pull-request / changed` instead. Never require that one: on a fork's pull request it is the fork's to make green, so requiring it adds no protection, and a pull request whose runs are skipped (below) or whose copy of the file is renamed could then never merge.
- On a public repository GitHub holds the workflows of a first-time contributor's pull request until a maintainer approves them (the repository's Actions setting says whose). Until then the gate's run on a push does not start. GitHub also runs no `pull_request` workflow while a pull request has a merge conflict. The sweep (below) gives such a pull request its status anyway: it reads the pull request as data and runs nothing of the contributor's.
- **Two ways a pull request's own runs can be stopped, the first with no file changed.** First, a skip instruction: when the head commit's message contains `[skip ci]`, `[ci skip]`, `[no ci]`, `[skip actions]` or `[actions skip]`, or ends with the trailer `skip-checks: true` after two empty lines, GitHub runs no workflow that starts on `pull_request` (or `push`) for it, so `factory-pull-request.yml` does not run and nor do the gate's and the reviewer's runs that follow it. (`pull_request_target` ignored these, so this is new.) Anyone who writes the commit can put one there, by accident or on purpose. Second, a fork can change, rename or delete its own copy of `factory-pull-request.yml`; that is a change under `.github/workflows/`, so keep `.github/` out of `skip_when_only` and such a change needs a review.
- When that happens to a new commit, the commit has no status, so with `independent-review` required (step 8) it cannot merge. It gets one when anybody comments `independent-review` on the pull request (the gate's run on a comment is not affected), or at the next sweep. From 0.122.0 a comment starts the gate only when it holds, or held, a review record or a lessons check, or names `independent-review`: other comments change nothing the gate reads, and start nothing.
- **What is weaker than before.** A status belongs to a commit, not to a pull request. If a commit already has a status and its runs are stopped, then changing the pull request's base branch, or opening a second pull request from the same branch, starts no gate run: the commit keeps the status it had until somebody comments `independent-review` or the next sweep. The old trigger judged a change of base at once. So a commit that was green because, against its first base, it changed only prose can show green against a base where the same commit changes code. What can come in that way is limited to the difference between the two bases: commits that are already in this repository, on another of its branches, which somebody with write access put there. Nothing the contributor wrote can be brought in that the gate has not judged. And a person with write access still has to press merge. A comment `independent-review` on the pull request, or the next sweep, puts the status right.
- **Pull requests that share a commit are judged together, always.** GitHub's list of a commit's pull requests leaves out every fork's, so each gate run (after a push, after a comment, and in the sweep) also reads every open pull request of the repository and judges each whose head is that commit, whatever fork or branch it comes from; the worst answer is the one set. That costs one request for each hundred open pull requests, every time the gate looks. With more than 1,000 open pull requests the gate will not judge on part of the picture: every run says `error`, and nothing can merge until there are fewer.
- **A denial anybody can cause.** A commit's status belongs to the commit. So anybody can open a second pull request from somebody else's fork branch into a branch where that commit changes code, and the commit, and with it the first pull request, shows not passed until a maintainer closes the second one. That is right for a status that belongs to a commit, and the old trigger did the same.

**The sweep.** The starter also starts the gate once a day (`schedule`; every half hour before 0.122.0), and lets you start it by hand (Actions, factory-gate, "Run workflow"). It puts right what a push does not: a status left standing by a change of base while the runs were skipped, a status judged by rules `factory.yml` has since changed, and a pull request that never got a status (skipped runs, a first-time contributor's runs waiting for approval, a merge conflict). Each time it:

1. reads every open pull request (as above; with more than 1,000 it judges nothing and the run fails);
2. groups them by head commit, over the whole list;
3. chooses at most 20 commits (`sweep_limit` in the gate workflow's `with:` changes it): all of them when there are no more than that; otherwise half are the commits whose pull requests changed most recently, and half are taken in turn from all of them, moving on with each sweep, so every commit is reached however the changes are ordered;
4. judges each with every open pull request on it, exactly as a push would, and writes a status only where the one there is not what it should be. A sweep that finds nothing wrong writes nothing.

It posts nothing, starts no review and reads no closed pull request. Anything it cannot read keeps the status it has, and the run fails; anything it reads but cannot judge gets `error`, never a pass. Where `factory.yml` names a judge, each sweep runs it once for every pull request it judges, which is that judge's cost every day.

How long something wrong can last: with 20 or fewer commits at the head of open pull requests, until the next sweep, up to a day. With more, until the commit's turn comes: with 100 open pull requests on different commits, up to 10 sweeps (ten days, once a day); with 500, up to 50. A more frequent schedule or a larger `sweep_limit` shortens that and costs more. GitHub can start a scheduled run late when it is busy; a schedule runs only from the default branch; and on a public repository GitHub turns schedules off after 60 days without activity in the repository. A comment `independent-review` on the pull request, or a push, puts its status right at once.

What it costs. Requests: about one for each hundred open pull requests to read the list, then about eight for each commit judged, and some twenty more for each commit whose status it corrects. So a sweep is about 160 requests at 20 or at 100 open pull requests, and about 165 at 500; once a day that is a small part of the 1,000 an hour GitHub gives a workflow's token in each repository (15,000 on GitHub Enterprise Cloud). A run after a push is about 20 requests, after a comment about 19, plus two for each further hundred open pull requests. If the allowance runs out GitHub refuses requests for the rest of the hour; the gate tries each three times, then the run fails: a status it had not yet written stays as it was, one it could not finish is `error`, and none is ever turned green by a refusal. Keep `sweep_limit` times the sweeps an hour times ten well inside the allowance. Minutes: on a public repository nothing. On a private one each sweep is a short billed run, rounded up to a minute: once a day is about 30 minutes a month, hourly (`"11 * * * *"`) about 720, every half hour (`"11,41 * * * *"`) about 1,440 ([every cost](COST.md#minutes)). Without it, a status left standing by a change of base lasts until somebody comments `independent-review` on or pushes to the pull request, and a pull request whose runs were skipped has no status until then. A private repository can also simply stay on `pull_request_target` (below), which needs no policy there and judged a change of base at once.

**Already set up with `pull_request_target`?** You need not move if the repository is private, or if its owner has allowed `pull_request_target` by an Actions policy: the old starters keep working, and a newer version of Open Factory Floor serves them exactly as before. To move, in one pull request: add `factory-pull-request.yml`; in `factory-gate.yml` replace the `pull_request_target:` trigger and its `types:` line with the three `workflow_run:` lines from the new starter (keep `issue_comment`); move both commit ids to a version later than v0.76.0. Do the same for the reviewer and the leftovers if you have them (see [the automatic reviewer](AUTOMATIC_REVIEWER.md) and [hoppers](HOPPERS.md)). That pull request is judged by the workflows already on the default branch. On a public repository whose old trigger has stopped starting, it gets its status when its review record is posted: the gate's run on a comment was never affected. Once it has merged, every pull request is judged the new way from its next push.

Check before you commit:

- Both places carry the same full commit id. A tag name or a branch name there means the code that judges every change can be swapped without a review.
- The `permissions` block is unchanged. The job needs to write one status and read pull requests, and nothing more. `factory-pull-request.yml` has `permissions: {}`, no secrets and no checkout, and must keep them: on a fork's pull request it runs as the fork wrote it, so it is never given anything worth taking.
- The file is valid YAML: `"$FACTORY/.venv/bin/python" -c 'import sys, yaml; yaml.safe_load(open(sys.argv[1]))' .github/workflows/factory-gate.yml` prints nothing when it is.

If the repository already enforces a review rule of its own and the owner wants to compare before switching, uncomment `context: independent-review-trial`. The gate then reports under that name beside the existing rule, and step 8 leaves it out of the required checks.

## Step 7. Arrange the reviewer, and tell the agents that work here

**Owner decides** who reviews.

The gate needs a comment on the pull request, from an account that can write to the repository, whose first line is the marker for the exact head commit. How the review comes to be done is up to the team. Three arrangements work today:

- **The automatic reviewer** (v0.3.0 or later): a model reviews each change when its tests pass, with nobody starting it. It needs a model credential, a signing key and a line in `factory.yml`, and by default a high-risk change still needs a person. Set it up after this guide, from [its own page](AUTOMATIC_REVIEWER.md).

- **A person** reads the change against the standard and posts the record.
- **A fresh agent**, started for this one review and given only the pull request and the standard. It must not be the session that wrote the change, and it must not be shown the author's reasoning: a reviewer handed the author's conclusion tends to confirm it. A brief that works:

  > Review pull request NUMBER in OWNER/REPO against docs/REVIEW_STANDARD.md in that repository. You did not write this change and you have been told nothing about it on purpose. Read the diff, follow the changed code through its callers, and run the tests that cover it. Post your result as a new comment in the form the standard gives, for the head commit as it is when you finish. If you find something blocking, record findings; do not fix it yourself.

**Working alone?** Then the reviewer is a fresh agent, as above: one you start for this review that did not write the change, given the diff and the review standard and nothing of the author's reasoning. It posts its record from your account (the account that can write, which is also the author's, so the record says so, as the standard asks), and says it is an agent's: the record's first line ends `by=agent`, for the exact head commit, like this:

```
<!-- independent-review sha=0123456789abcdef0123456789abcdef01234567 verdict=pass by=agent -->
```

The [review standard](REVIEW_STANDARD.md) gives the rest of the record. That is the honest route, and rule 4 still holds: you never write a record for a review that did not happen, and never put `by=person` on an agent's. Know what it is: a process control you keep, not proof. The gate sees one account and a record; it cannot tell whether the agent was fresh, whether it saw the author's reasoning, or whether a review happened at all.

A reviewer that posts through a GitHub App does not count, and neither does the workflow's own token, unless `factory.yml` names that account as its automatic reviewer. If author and reviewer share one login, the gate cannot tell them apart; the standard says so, and the owner should know it.

Then add a short section to the file the repository's agents read at the start of their work. If the repository has no such file, create `AGENTS.md` at its root. Without it, an authoring agent does not know the line exists. Adapt this:

> **How changes are made here.** Every change goes in by pull request. Run the tests before you open one: `THE TEST COMMAND`. Do not review your own change and do not post a review record for it. When the checks are green, ask for an independent review as `docs/REVIEW_STANDARD.md` describes. A new commit after a review needs a new review. Changes to `factory.yml` and the review standard are always high risk, and so is anything in the risk areas `factory.yml` lists. If a check blocks you, say so; do not look for a way round it.

Then paste the factory's own block into the same file, exactly as it is in [starter/AGENTS.md](../starter/AGENTS.md), marker lines included (at the end of the file is fine):

```markdown
<!-- open-factory-floor:agents:begin -->
## Open Factory Floor

This project uses Open Factory Floor. After you open a pull request, wait for the factory's review, which is posted on the pull request as a comment; a change the rules need no review for passes its checks without one. If the review sends the change back, fix what it says and push again; the new version is reviewed again. Do not merge the pull request yourself unless you are asked to. Where the project is set to merge by itself, the factory merges it once the review and the checks have passed, unless it is a change a person must merge.
<!-- open-factory-floor:agents:end -->
```

It tells an agent to wait for the factory's review after it opens a pull request, to fix what a send-back says and push again, and not to merge the pull request itself unless asked. It is written to be true of every change, at every setting of `merge_by_itself`: a change the rules need no review for gets no review comment, and a change a person must merge is left for them. Keep the two marker lines: the hosted service's setup writes the same block and finds it again by them, so it is replaced, never written twice. **Do not change what is between the marker lines; write your own notes outside them,** since the block is written again each time. Claude Code's own documentation ([Claude Code memory: AGENTS.md](https://code.claude.com/docs/en/memory)) says it reads `AGENTS.md` by itself only when the project has no `CLAUDE.md`; a project that has a `CLAUDE.md` should add the line `@AGENTS.md` to it, so that Claude reads the note too.

## Step 8. Merge, then make the checks required

Open one pull request with the files from steps 3, 5, 6 and 7. The gate will not report on it: the workflow only starts once it is on the default branch. Have it reviewed and merge it. If the repository has no way of reviewing yet, use the reviewer from step 7. Tell them that the standard is not on the default branch yet: they read `docs/REVIEW_STANDARD.md` from this pull request's branch, and there is no gate summary to consult for this one change.

The order from here, since steps 8 and 9 take turns:

1. Merge that pull request.
2. Step 9, first half: open the three test pull requests and read the status on each, with nothing required yet. Leave them open.
3. The rest of this step: make the checks required.
4. Step 9, second half: the review, then the new commit, on one of the three. It then also shows merging being blocked and unblocked.

**Owner decides** the last part, and an administrator makes it. In the rules for the default branch:

- require a pull request before merging;
- require these status checks: each test check from the readiness report, and `independent-review`;
- do not let administrators bypass the rules. An administrator's merge that skips the gate is the one nobody will notice.

Require `independent-review` by that exact name. A fork's pull request can add a workflow with a job of its own called `independent-review`, and a job's check carries the job's name. Branch protection can tie a required check to the source it must come from ("expected source" in the settings, the `app_id` of each required check in the API), and then refuses the merge when another source sets it. The gate writes its status with the workflow's own token, which GitHub shows as `github-actions`. You may not need to choose it as a separate act: in a trial run of this guide, the request below, sent after the gate and the tests had reported (the order above), tied both checks to the GitHub Actions app by itself. Read back what it did, whichever way you made the change:

```
gh api repos/OWNER/REPO/branches/BRANCH/protection --jq '.required_status_checks.checks'
```

Each required check is listed with its `context` (the name) and its `app_id`, the source it is tied to; GitHub Actions is `15368`. If `independent-review` shows no app there, choose the source in the settings ("expected source", the one GitHub offers once the gate has reported). That stops a status of that name written by any other app or by a person's token. It cannot stop a fork's job, which runs under GitHub Actions as well. GitHub's documents also do not say how a required name is counted when a failing status and a passing check of that name are on the same commit, beyond warning that one name used twice "can cause ambiguous status check results"; try it (below) before you rely on it. What does protect you is approving outside contributors' workflows before they run: the repository's Actions setting "Approval for running fork pull request workflows from contributors" set to "Require approval for all external contributors". A maintainer then sees a new or changed workflow in a fork's pull request before any of it runs. (The gate's status itself does not wait for that: the sweep sets it.) A pull request also shows a check called `factory-pull-request / changed`: that is the small workflow the gate starts after, and on a fork's pull request it is the fork's own. Do not require it. (A repository still on the old trigger shows `gate / gate` instead, the job that works the answer out, green whenever it reached an answer; do not require that either.)

GitHub's own "required approvals" can stay at zero. The independent review is recorded as a comment and enforced by the status, and where one account does all the work nobody could give a GitHub approval anyway. A team that already requires approvals can keep them; the two do not conflict.

Read the rules that are there before changing anything, and add to them. If you make the change through the API, do not send a request that replaces the whole protection with a new one: it silently drops every rule you did not repeat. Afterwards read the rules back and show the owner the result.

When the branch has no rules at all (readiness A4 found no ruleset and "Branch not protected"), there is nothing to drop, and one request sets everything above. Put the test check names in `contexts`, and if step 6 gave the gate another name, use that name in place of `independent-review` only once the owner has decided it should block:

```
gh api -X PUT repos/OWNER/REPO/branches/BRANCH/protection --input - <<'EOF'
{
  "required_status_checks": {"strict": false, "contexts": ["YOUR-TEST-CHECK", "independent-review"]},
  "enforce_admins": true,
  "required_pull_request_reviews": {"required_approving_review_count": 0},
  "restrictions": null
}
EOF
gh api repos/OWNER/REPO/branches/BRANCH/protection
```

`strict: false` means a pull request need not be up to date with the branch before merging; that is the owner's choice and not something Open Factory Floor needs. Read the protection again just before sending it, in case something was added since the readiness check. When rules already exist, do not send this request. Change them in the repository's settings pages; or, if status checks are already required, add the names and nothing else with `gh api -X POST repos/OWNER/REPO/branches/BRANCH/protection/required_status_checks/contexts -f 'contexts[]=independent-review'`.

Once `independent-review` is required, a pull request on which the gate has not reported cannot merge. That is intended. It also means that if the workflow is ever removed or cannot start, merging stops until it is fixed or the requirement is lifted (see "Turning it off").

## Step 9. See it work

Open a small pull request for each row that fits your rules, and watch the `independent-review` status on it. Close the ones that were only for testing.

| Change | What the status should say |
|---|---|
| Only a file the review skips, if your `factory.yml` names any under `skip_when_only` | Passed: "No code changed: no independent review needed" |
| A line of real code outside every risk area | Not passed: "No independent review recorded for" the commit. The summary on the run lists the code that changed |
| A file inside a risk area | Not passed, naming the area. The summary gives the area, the file, the rule and why the area matters |

The summary is on the workflow run's page: follow the "Details" link beside the status. From the command line, this prints the status and that link for one pull request:

```
gh pr checks NUMBER --repo OWNER/REPO --json name,state,description,link --jq '.[] | select(.name == "independent-review")'
```

Open the link, or give the run's number (the digits after `/runs/` in it) to `gh run view RUN --repo OWNER/REPO --log`. The same text is printed in the job's log. Do not try to pick the run out of `gh run list --workflow factory-gate.yml`: every gate run there has the same title, because it starts after another workflow, on a comment or on the schedule, and the pull request is not known until it has looked it up.

On one that is waiting, have the reviewer from step 7 do a real review and post the record (working alone, a fresh agent, posting `by=agent`). The status should turn to passed once the workflow has run again, which the comment starts. Then push another commit to it: the status should go back to not passed, saying the review is for the earlier commit.

**On a public repository, try a fork too**, from a second account, before you rely on the gate there. Each of these settles something only a real run can:

- A fork's pull request: the status arrives on the fork's head commit once its runs are approved (and the sweep gives it one before they are).
- A fork's pull request whose copy of `factory-pull-request.yml` fails, is renamed, or has `if: false` on its job: no status, or a status that is not passed; never a pass the commit should not have. A comment then sets the right one.
- A head commit whose message says `[skip ci]`: no status until a comment or a sweep. Then change the pull request's base to a branch against which the commit changes code: the status is put right by the next comment or sweep.
- One fork branch opened into two branches, one where it is prose only: the status is the worse of the two, after a push, after a comment on either, and after a sweep.
- A job called `independent-review` in a fork's workflow that passes while the gate's status says not passed: whether the pull request can merge. If it can, the expected source does not protect you, and approving outside contributors' workflows is what does.
- A new push while the small workflow is still running: the older commit is left alone and the newer one is judged.
- The sweep, started by hand (Actions, factory-gate, "Run workflow") and then by the schedule: that it runs with the gate's settings and the reviewer key, that its token may read a commit's statuses and write the gate's, how late GitHub starts the scheduled runs, and, on a private repository, the minutes it costs.
- A commit whose message ends with the `skip-checks: true` trailer: the same as `[skip ci]`.
- A first-time contributor's pull request waiting for approval, and one with a merge conflict: the sweep gives each its status.
- A comment on a pull request far down the list: that it moves to the top of GitHub's list of the most recently changed, which is the half of each sweep that follows changes.

If the status never appears, look at the workflow's runs. The usual causes: the workflow is not on the default branch yet; outside workflows are not allowed (readiness A1); `COMMIT` was not replaced; `factory-pull-request.yml` is missing or renamed, or did not run on the pull request: the head commit's message holds a skip instruction such as `[skip ci]`, a first-time contributor's runs are waiting for a maintainer's approval, or the pull request has a merge conflict. A comment on the pull request, or a sweep started by hand, gives it a status in each of those cases. The gate's run says in its log which pull request it found for the commit, or that it found none. If it says `error`, the description says what could not be read; it is usually `factory.yml` failing to parse on the default branch.

## Step 10. Hand over

Tell the owner, in plain words:

- what is now required to merge, and which Open Factory Floor version is pinned;
- the rules they agreed, and where to change them (`factory.yml`, by pull request, always reviewed);
- who reviews;
- anything from the readiness report still open, with the worst test gap first;
- what was skipped or could not be checked.

## Keeping it running

**Changing the rules.** Edit `factory.yml` by pull request. The gate reads the rules from the default branch, so a change to the rules is judged by the rules as they were, and takes effect when it merges. Run step 4 again before proposing it.

**Taking a new Open Factory Floor version.** Nothing arrives by itself. To move, replace the commit id in both places in `factory-gate.yml`, by pull request. Read what changed between the two versions first. To go back, restore the old id.

**Set up before 5 December 2026?** That day Open Factory Floor's repository moved from theaiengineers/factory to openfactoryfloor/factory. This applies only to a project set up before then. A gate that is not stuck (step 1 says which) needs only step 2 below and an ordinary review. For a gate that is stuck, there was no moment to change the lines ahead of time: before the move the new address did not exist, so a line pointing at it could not start either, and after it the old one no longer starts. Steps 3 to 5 are for that case.

Web links and git remotes to the old address are redirected, so a clone or a `git ls-remote` of it still works. A workflow that calls one of the factory's reusable workflows is not: a `uses: theaiengineers/factory/.github/workflows/...` line no longer starts. A checkout step with `repository: theaiengineers/factory` (the release watch starter has one) is redirected and still works, but change it too. The commits are the same at the new address, so keep the commit id after `@` and in `factory_ref` as it is.

1. Who is stuck. A gate workflow that starts from the default branch, as the starter's does (`workflow_run`, `issue_comment` and `schedule`), runs the file that is on the default branch, and that file still has the old `uses:` line. So no gate run can start, and nothing can set `independent-review` on the pull request that fixes it, or on any other. (A gate that starts on `pull_request` from a branch of the same repository runs the fixed file from that pull request and sets its status as usual; it is not stuck.)
2. From the root of your repository, run this one command. It changes the old address wherever it is written, in any capitals, in the workflows git knows about, and leaves alone any other repository whose name only begins the same way:

   ```
   git grep -il 'theaiengineers/factory' -- .github/workflows | xargs perl -pi -e 's{theaiengineers/factory(?![-\w])}{openfactoryfloor/factory}gi'
   ```

   Then read `git diff`: every changed line must differ only in the address.
3. Open the pull request as usual. The tests still run on it; the gate cannot.
4. An administrator takes `independent-review` (or the name step 6 gave the gate) out of the required checks for this one merge, merges the pull request, and puts the check back at once. Take the check out; do not lift "do not let administrators bypass the rules" (`enforce_admins`) in its place, which would let an administrator skip the tests too. Through the API, where step 8 set the rules up through it:

   ```
   gh api repos/OWNER/REPO/branches/BRANCH/protection --jq '.required_status_checks.checks'
   gh api -X DELETE repos/OWNER/REPO/branches/BRANCH/protection/required_status_checks/contexts -f 'contexts[]=independent-review'
   gh pr merge NUMBER --repo OWNER/REPO --merge
   gh api -X POST repos/OWNER/REPO/branches/BRANCH/protection/required_status_checks/contexts -f 'contexts[]=independent-review'
   gh api repos/OWNER/REPO/branches/BRANCH/protection
   gh api repos/OWNER/REPO/branches/BRANCH/protection --jq '.required_status_checks.checks'
   ```

   The first command notes the source (`app_id`) each required check is tied to now. Merge the way your repository allows: `--merge` above, or `--squash` or `--rebase` if its settings permit only those. Where the rules were set in the repository's settings pages, or in a ruleset, untick the check there, merge, and tick it again. Either way, read the rules back and see that `independent-review` is required again, that its `app_id` is what the first command showed (if not, choose that source again in the settings, "expected source"), and that `enforce_admins` is still on. Then see that the next pull request gets an `independent-review` status: on its next push, or at the next sweep, within about half an hour.
5. This one merge has no review record. The factory's record (the [events export](EVENTS.md) and the record page) shows it merged without a review, and the leftovers step finds no review for it. That is the truthful record of it; do not post a review afterwards to make it look otherwise.

A pin older than version 0.89.0 checks the factory out inside the workflow from `theaiengineers/factory`, and so keeps working only through GitHub's redirect. That redirect ends if a repository is ever created again under the old name, and a workflow given `factory_ref: main` or a tag would then fetch whatever sits there: one more reason step 6 pins both places by full commit id, which nothing at another address can stand in for.

**The automatic reviewer's credential.** If you use the automatic reviewer, its model credential will one day expire or be withdrawn. Nothing merges unreviewed when it does, but reviews stop until a person replaces it. Add the health check so that somebody is told: see [when the credential stops working](AUTOMATIC_REVIEWER.md#when-the-credential-stops-working).

**Turning it off.** Remove `independent-review` from the required checks, then remove the workflows (`factory-gate.yml`, and `factory-pull-request.yml` once nothing else starts after it). Do it in that order, or merging is blocked in between. Both are the owner's decision.

**Seeing what happened.** From your copy of Open Factory Floor (step 2), with the repository named and a token:

```
cd "$FACTORY" && export GITHUB_REPOSITORY=OWNER/REPO GITHUB_TOKEN=$(gh auth token)
.venv/bin/python -m factory.events export > events.jsonl
.venv/bin/python -m factory.status
```

The first writes out the record of each change (opened, reviewed, sent back, merged) from what GitHub already holds: see [the record of every step](EVENTS.md). The second is a short report in plain words of where every open change stands: see [how is the factory getting on?](STATUS.md).

## What stage 1 does not do

- It does not do the review. It checks that one was recorded for the exact commit. The [automatic reviewer](AUTOMATIC_REVIEWER.md) is the optional station that does.
- It does not check that the tests passed. The required checks in step 8 do that.
- It does not check that the reviewer is a different account from the author.
- It does nothing after a change merges: no release decision, no release, no watch, no alerts. Those are [the release half](SETUP_RELEASE.md), for a project with something live to release to.
- It works on GitHub only.
