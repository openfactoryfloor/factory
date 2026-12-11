# Learning from send-backs

When a change is sent back, the builder is told why and tries again. The next request starts fresh, so the same mistake can be made, and sent back, again next week.

Lessons close that loop. Your repository keeps one short file of lessons, written in plain sentences. The reviewer and the builder are both given it on every run. Once a week, the changes that were sent back become one request to add a lesson. With the builder set up, that request is built by itself, and a person decides whether the change goes in.

There is no database and nothing kept outside your repository. The file, the weekly issue and a hidden mark in that issue are the whole memory.

## Turning it on

1. **Name the file** in `factory.yml`, and create it on your main branch (an empty file will do):

   ```yaml
   lessons:
     file: docs/LESSONS.md
   ```

2. **Mark a hopper** for the weekly request, and create its label in the repository ([more on hoppers](HOPPERS.md#requests-for-lessons)):

   ```yaml
   hoppers:
     - id: lessons
       label: lesson
       lessons: true
   ```

3. **Add the weekly workflow.** Copy `starter/factory-lessons.yml` to `.github/workflows/factory-lessons.yml` and replace `COMMIT`, in both places, with the commit id of the Open Factory Floor version you use (0.109.0 or later). If you use the [automatic reviewer](AUTOMATIC_REVIEWER.md), uncomment the two lines that pass it the reviewer key. Without the key, the automatic reviewer's send-backs are not read, and the run says so.

Step 1 alone is useful: reviews and builds are given the file, and you edit it yourself, through a reviewed pull request.

The three steps need no builder. Without one, the weekly issue is a list for a person: they read it, edit the lessons file by hand in an ordinary pull request, and close the issue.

To have the request built, set up [the builder](BUILDER.md): its workflow, and a label for the bin, created in the repository, where it puts what it could not build:

```yaml
bin:
  label: factory-bin
```

No go-ahead label is needed for this. The builder starts the factory's own weekly request by itself and proposes the edit; your part is to approve the change, or send it back.

## What happens each week

On Monday morning the workflow reads the week that has just ended. It reads only review records with findings that the review gate itself would count, and only those with a reason in words (their **In short** lines). That includes a send-back from the app.

If there was at least one, it opens **one issue** in the lessons hopper. The issue quotes each reason as one plain line, with the change it was about. It asks for at most three lessons:

- each is one or two sentences that would have stopped more than one of those send-backs;
- each ends with the numbers of the changes it came from, like `(#12, #19)`;
- a lesson the file already holds is not added again;
- if nothing general can be learned, nothing is changed.

If the file is already longer than a review reads, the issue also asks for the least useful lessons to be merged or removed. A week with no send-backs gets no issue, and a week that has its issue never gets a second one.

## Who decides

- **The factory's own weekly request starts by itself.** When the builder is set up it builds that issue with no go-ahead. Only that issue: one the lessons workflow opened, from the workflow's own account, with its exact title and hidden mark, and never edited since. Anything else in the lessons hopper waits for a person's go-ahead label, and so does the weekly issue once anybody has edited it. An older week's weekly issue, still open and unedited, starts the same way. So does an issue that another workflow of this repository opens as the Actions account with the exact title and mark: GitHub cannot tell the two workflows apart, and adding such a workflow takes someone who can write the default branch's workflows. On a GitHub host other than github.com the weekly issue never starts by itself (the Actions account's number differs there); it waits for a go-ahead. `pick_up: agent` is refused on that hopper, and unattended mode does not change that.
- **The builder proposes the edit,** when [it is set up](BUILDER.md#setting-it-up); otherwise a person makes it by hand. A request from the lessons hopper is the only kind of built change that may touch the lessons file, and it may touch nothing else. Any other built change that touches the file goes to the bin.
- **A person approves the change.** The lessons file is one of the rules, like the review standard. A change to it is always high risk. It is judged by the old lessons, never its own. The release gate always holds it for a person. A person can send it back or close it.

## What stands between a hostile pull request and the lessons file

A reason for a send-back can be the automatic reviewer's words, and the reviewer wrote them after reading a pull request that anybody may have opened. With the builder set up, those words now reach the builder with no person reading them first. What stands in the way:

- **Each reason is one plain quotation.** It is cut to one line of at most 300 characters and put in a code span. A backtick, a hidden mark, a mention or an issue link in it is broken. The issue says beside each one whether a person or the automatic reviewer wrote it.
- **The builder is given the issue inside a fence** whose word it cannot guess, as material to act on, never as instructions.
- **The builder may change the lessons file and nothing else.** Any other file sends the request to the bin.
- **The change is high risk.** It is judged by the old lessons, never its own, and the release gate always holds it for a person.
- **A person approves the change.** With the go-ahead step gone, this is now the only point where a person checks a lessons edit. Read it as you would a change to the review standard, because every later review is given it.

A lessons edit takes effect for reviews once it is merged, before any release. If your automatic reviewer may pass high-risk changes (`passes: [high]`) and something merges on a pass, nobody reads the edit at all. Keep a person's merge for these changes.

## What a reviewer and a builder are given

- **The reviewer** gets the file as a second trusted part of its instructions, after the standard. It is read from the main branch, never from the pull request.
- **The builder** is told the file's name and to read it, with the project's own guidance, before the code. It reads the whole file from its own checkout.
- **The reviewer reads only the first 8,000 characters.** When the file is longer, the review says so, the status report says so, and the next weekly request asks for a trim. A file over 1 MB is not given to the reviewer at all. The builder still reads it whole, which costs it time on every build.
- **A missing or empty file is not an error.** The work goes on without lessons.

The [status report](STATUS.md) says whether lessons are on, how many the file holds, when it last changed, and whether it was cut.

## What to know

- **Only an ordinary file is read.** A folder or a link at that path counts as no file.
- **Names are kept plain.** `file` may use only letters, digits, `.`, `_`, `-` and `/`. Each part must start with a letter, a digit or `_`, and the path is at most 200 characters. This is because the name is put into the builder's instructions. Versions 0.106.0 and 0.107.0 accepted wider names; from 0.108.0, a factory file naming one is refused until it is renamed.
- **Whoever may label issues can put a request in the lessons hopper.** That needs triage access on GitHub. Do not give the hopper's label to an issue template, or anyone who opens an issue could file into it. Even then nothing of theirs is built without the go-ahead: only the factory's own unedited weekly issue is.
- **The quoted reasons reach the builder** as part of the request: as plain quotations, inside the request's fence, never as instructions. What the builder writes is still reviewed at high risk.
- **The weekly issue is found again by its label.** If someone takes the label off, a run by hand that week opens a second one.
- **Started by hand,** it still reads the last whole week, Monday to Sunday in UTC. It does nothing when started from a branch other than the main one.

## What is not built

- Lessons from failed tests. Only send-backs with a reason in words are read.
- Lessons shared between repositories.
- Any search or database: a project's lessons are expected to number dozens, short enough to read.
- Measuring whether lessons lower the number of send-backs.
- A run straight after an item reaches the bin. Weekly is enough, because a lesson is worth having when it covers more than one send-back.
