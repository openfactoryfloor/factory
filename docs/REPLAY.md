# Replaying past send-backs

Before you change the review standard, the lessons file or the reviewer's model, you can ask how the change would have judged what your review already caught. The replay finds the changes the automatic reviewer sent back and later passed, and has the candidate review them again. From version 0.136.0.

```
cd "$FACTORY" && .venv/bin/python -m factory.replay --repo OWNER/REPO --standard my-new-standard.md
```

| Option | What it does |
|---|---|
| `--repo OWNER/REPO` | The repository whose history is replayed. Required |
| `--standard FILE` | A candidate review standard, a file on your machine. Without it, the project's own, from its default branch |
| `--lessons FILE` | A candidate lessons file, a file on your machine. Without it, the project's own |
| `--model ID` | A candidate model, as a full model id. Without it, the program's default |
| `--days N` | How far back to look for merged changes: 60 unless said, at most 365 |
| `--most N` | How many cases at most: 20 unless said, and never more than 30, whatever is asked |

## What a case is

A case is a merged pull request with a review record that says **findings** on one version (A) and a record that says **pass** on a later, different version (B). Only records the review gate could count by who wrote them are used: a collaborator's, a member's, the owner's, or a bot's. Cases are worked out from GitHub each time the replay runs. Nothing is stored, so new send-backs become cases by themselves.

For each case the candidate reviews A and B as the automatic reviewer would: the same prompt, the same form, the same rules. The level is fixed at "code", and no script of the repository's own (its judge) is run. Where the candidate sends A back, one short call more asks whether its findings cover what the recorded findings said, from the record's "In short" lines. Each case is then:

| Result | Means |
|---|---|
| caught | A sent back, and its findings cover what was recorded |
| sent back, other | A sent back, for something else |
| missed | A passed |
| B sent back | the candidate sent back the version that was passed (beside the above) |

The replay prints a table of pull request numbers, short commit ids and results, then the totals. It never prints anybody's titles, descriptions, diffs or findings.

## It cannot post or change anything

- **Its GitHub client refuses every request that is not a read,** in code, before anything is sent: no comment, no status, no label. The reviewer's own code posts records; the replay never reaches that path.
- **It takes no token, or a token GitHub itself shows is read-only.** With no token it reads a public repository as anybody may. GitHub shows a token's scopes only for a classic personal access token, so the only token taken is a classic token with no scopes. That reads public repositories only. Any token with a scope, or any other kind of token (whose powers GitHub does not show), is refused before anything is read. Set it as `FACTORY_REPLAY_TOKEN`. So a private repository cannot be replayed yet; running it inside a workflow that holds only `contents: read` is the next step.
- **What it reads is other people's words.** Old pull requests' text, diffs and records go to the model as fenced material, exactly as in a review. The reviewer's model has no tools, and its answers are only scored.

## What it costs

- **Model calls:** at most three a case (A, B and the judgement), counted before the first call: "20 cases, at most 60 model calls." On a subscription no call is charged. On an API key, two of the three are full reviews of the change as it stood, the same cost as the automatic reviewer's review of it, and the third is a short comparison. Twenty cases cost about forty reviews and twenty short calls.
- **GitHub:** about two reads for each merged pull request in the days looked at (its comments, and its list on a page of a hundred), and for each case two compares and each changed file's text at A and at B. With no token, GitHub allows 60 reads an hour, enough for a small replay. A classic token with no scopes allows 5,000.

## The model's credential

It is taken as the automatic reviewer takes it, from the environment: `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`. It is handed to the model's program and never printed, and the program's answers are checked for it as a review's are.

## What it does not do

- Store a set of cases, or a history of scores.
- Replay a private repository.
- Run in a workflow.
- Judge a change by its risk level: every case is judged at the "code" level.
