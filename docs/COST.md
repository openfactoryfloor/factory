# What the factory costs to run

One command says what a project's factory cost over the last days: the machine minutes its workflows used, and what its calls to a model spent. It only reads, and keeps nothing.

```
GITHUB_REPOSITORY=owner/repo GITHUB_TOKEN=$(gh auth token) python3 -m factory.cost
GITHUB_REPOSITORY=owner/repo GITHUB_TOKEN=$(gh auth token) python3 -m factory.cost --days 30 --exact
```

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

## What it names

The factory's own workflows are named as the factory knows them (the review gate, the automatic reviewer, the builder, the hopper review, leftovers, the health check), and each release line's workflow and watch are named from the factory file. Everything else is the project's own, most often its tests, and is listed by its file's name.

"The changes that cost most" adds up the runs GitHub ties to one change. GitHub ties a run to a change only while the change is open and comes from the repository itself, so this is a guide to which open work is expensive, not a full account.

## What it does not do

- It does not know what a project actually pays: the plan, included minutes, discounts and a subscription's price are not GitHub's to tell.
- It does not count what the project's own release spends at its host.
- GitHub lists at most 1,000 runs for any one day. The report asks a day at a time, and says so when a day had more: its figures are then short.
- The model figure is only as trustworthy as the people who can change the project's workflows: a workflow with one of the factory's file names can write any note it likes. Nothing is decided by it.
- A project that calls the reviewer or the builder from a workflow file with another name gets no model figure for it: the report reads notes only on the factory's own file names.
- It keeps no history. Run it when you want to know; `--json` gives the same report for anything that wants to keep it.
