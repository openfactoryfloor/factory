# Feeding a hopper from other tools

A [hopper](HOPPERS.md) is where requests wait before anybody works on them. It is fed by GitHub issues: an open issue that carries the hopper's label is waiting in it. So anything that can open a GitHub issue with a label can feed a hopper today, with nothing added to the factory. That covers Zapier, Make, n8n, a form tool with a GitHub step, or a short script.

This page says how to do it, and what the factory then does with what arrives. A person who may change the project can use the [Request page](REQUESTS.md#the-request-page) on its factory floor, with no key. A tool that should hold no GitHub token can use [the request door](REQUESTS.md#the-request-door-for-programs) instead: a key of its own, and every request waits for a person. Read the second half before you turn anything on: whose account opens the issue decides whether work can start on it by itself.

## How to feed one

1. **Choose the hopper.** Name it in `factory.yml`, with the label its issues carry. For requests from outside the team, use a hopper of their own that says `pick_up: person` in so many words (see [below](#keeping-outside-requests-waiting-for-a-person)):

   ```yaml
   hoppers:
     - id: outside
       label: request
       pick_up: person
   ```

   Create the label in the repository too (Issues, Labels, New label).

2. **Give the tool an account and a token.** Make a fine-grained personal access token for that account, for this one repository, with one permission: **Issues: Read and write**. Nothing else is needed to open an issue (GitHub's [permissions for fine-grained tokens](https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens), checked 11 December 2026). Choose whose account it is with care: it decides what happens next (below).

3. **Keep the token secret.** Anyone who has it can open, edit, close and comment on this repository's issues as that account. Store it only in the tool's own place for secrets (a Zapier or Make connection, an n8n credential, a secret in your script's host). Never put it in `factory.yml`, in the repository or in any other file someone else can read.

4. **Have the tool open an issue** with a title, a body and the hopper's label. In GitHub's API that is one request:

   ```
   POST https://api.github.com/repos/OWNER/REPO/issues
   Authorization: Bearer <the token>
   Accept: application/vnd.github+json

   {"title": "Export orders as a spreadsheet", "body": "Asked for through the support form.", "labels": ["request"]}
   ```

   Zapier, Make and n8n each have a "create issue" step that does the same: pick the repository, map the title and body from your form, and type the label.

**Never let the tool add the go-ahead label.** The go-ahead is a label too (`builder.go`), and the tool's own token can add it; a tool that does, or anyone who has its token, can start a build on any issue's words. Keep the token to opening issues, and leave the go-ahead to people.

**The label only sticks if the account may write to the repository.** GitHub's documentation for [creating an issue](https://docs.github.com/en/rest/issues/issues#create-an-issue) says: "Only users with push access can set labels for new issues. Labels are silently dropped otherwise." (checked 11 December 2026). An issue opened by an account that may not write arrives with no label, so it is in no hopper until a person or a second request adds it.

## What the factory does with it

The issue now waits in the hopper. The [status report](STATUS.md) and the [floor](APP.md) show it, and a [hopper review](HOPPER_REVIEW.md) may suggest what to do with it. Whether [the builder](BUILDER.md) may start on it by itself is the hopper's rule:

- **It goes ahead when a person gives it the go-ahead label** (`builder.go` in `factory.yml`), whatever its hopper.
- **Or it goes ahead by itself only when both are true:** its hopper says `pick_up: agent`, **and** the issue was opened by an account that may write to the repository (GitHub says its permission is admin, maintain or write), or by the factory itself (the workflow account, `github-actions[bot]`).
- **Otherwise it waits for a person.**

The factory sees only the account that opened the issue. It cannot tell who typed into the form behind it. So for an issue opened by a tool:

| The tool opens the issue as | In a hopper that lets an agent start (`pick_up: agent`; or, with unattended mode on, one that says no `pick_up`) | In a hopper that waits for a person (`pick_up: person`; or no `pick_up` while unattended mode is off) |
|---|---|---|
| A person on the team (their own token) | **Starts by itself:** the builder works on whatever the form said | Waits for the go-ahead |
| A machine account with write access | **Starts by itself**, the same | Waits for the go-ahead |
| A workflow in the repository, with its own token | **Starts by itself:** it counts as the factory's own | Waits for the go-ahead |
| An account that may not write (read or triage) | Arrives with no label, so it is in no hopper. Once labelled, it waits for the go-ahead | Arrives with no label; once labelled, waits |

So a tool that opens issues with a team member's token, or a bot account with write access, into a `pick_up: agent` hopper **will** start the builder on text that came from a form, unread by anyone. The line still judges what is built: tests, review, the release gate. But work starts on a stranger's words, and it costs model time.

## Keeping outside requests waiting for a person

Either of these keeps a request from the outside world from starting work by itself:

- **A hopper of its own that does not let an agent start.** Write `pick_up: person`, not merely leave `pick_up` out. With [unattended mode](UNATTENDED.md) on, a hopper that says nothing is read as `pick_up: agent`; one that says `pick_up: person` always waits. A person reads each request and gives the ones worth building the go-ahead label.
- **An account that may not write.** Then its issues arrive unlabelled, and a person decides which hopper each goes into. That is triage by hand, and it also keeps work from starting by itself. Even once labelled into a `pick_up: agent` hopper, such an issue waits for the go-ahead.
- **Safest of all: a machine account with the triage role.** GitHub's [repository roles](https://docs.github.com/en/organizations/managing-user-access-to-your-organizations-repositories/managing-repository-roles/repository-roles-for-an-organization) let the triage role apply labels (checked 11 December 2026), and the factory does not count triage as writing, so its issues never start work by themselves, whatever the hopper says. Because GitHub drops labels given when the issue is opened by an account that may not push, the tool must add the label in a second request after opening the issue (`POST /repos/OWNER/REPO/issues/NUMBER/labels` with `{"labels": ["request"]}`).

Do not feed outside requests into a hopper that says `pick_up: agent` with an account that may write.

## A worked example

A small company runs `example-org/web-app` and takes feature requests through a form on its help pages. It wants them in the factory without anyone retyping them, and it wants a person to choose what gets built.

1. In `factory.yml`, a hopper for them:

   ```yaml
   hoppers:
     - id: outside
       label: request
       pick_up: person
   bin:
     label: factory-bin          # the builder needs somewhere to put what it could not build
   builder:
     go: factory-go
   ```

   For step 5 the builder must be set up too: its workflow and its model credential ([the builder](BUILDER.md)). Without it, the go-ahead label marks what a person has chosen, and someone builds it by hand.

2. They make a machine account, `example-intake`, give it write access to `example-org/web-app` (so the label sticks), and make a fine-grained token for it: this repository only, Issues: Read and write. They paste the token into a Zapier GitHub connection and nowhere else. The account's role would let it push code; the token is what limits the tool to issues, so the token, not the role, is the thing to keep narrow and secret.

3. A zap: when the form is sent, create an issue in `example-org/web-app`, with the title from the form's "What would you like?", the body from its "Tell us more", and the label `request`.

4. The status report now shows:

   ```
   Waiting to be worked on
     outside (each waits for a person's go-ahead): 1 waiting, the oldest for 2 hours.
       #31: waiting 2 hours.
         title: Export orders as a spreadsheet
   ```

5. A product owner reads #31, thinks it worth building, and adds the `factory-go` label. The builder picks it up on its next run and opens a pull request, which goes down the line like any other.

Had the hopper said `pick_up: agent`, step 5 would not wait for anybody: `example-intake` may write, so the builder would start on #31 as soon as it arrived.

## What to know

- **A title and a body are other people's words.** The report shows a title on a line of its own after `title:`, and never as an instruction. The builder reads a request as what to build. The line still judges what comes of it.
- **The token can do more than open issues.** With Issues: Read and write it can also edit, close and comment on issues. If it may have leaked, revoke it in GitHub's settings and make a new one.
- **Who may write is asked of GitHub each time**, so an account that loses write access stops starting work at once.
- **Only open issues wait.** A tool that closes its own issue takes it out of the hopper.
- **An issue that carries two hoppers' labels** waits in the first one listed in `factory.yml`.

## What is not built

- Knowing who filled in a form. GitHub sees only the account that opened the issue, so the rule can only go by that account.
