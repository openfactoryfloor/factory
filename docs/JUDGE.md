# A repository's own judge

The factory file sorts changes by path: these paths are risky, those need no review. Some repositories know more than a path can tell. An edit inside one ordinary function of a large file is not the same as an edit to its sign-in code. A migration that only creates tables is not the same as one that drops them. Deleting a file that was only ever a plan needs nobody's eyes.

A repository that has such rules, as code, can name them as its **judge**. The gate then asks the judge how much care each change needs, and so does the automatic reviewer. The repository keeps one set of rules, in one place, for everything that asks.

## Naming a judge

```yaml
intake:
  - station: qa
    uses: independent-review
    standard: docs/REVIEW_STANDARD.md
    never_skip: ["**/AGENTS.md"]
    judge:
      run: scripts/ci/factory_judge.py          # a Python script in this repository
      with: [scripts/ci/risk_rules.py]          # other files it needs beside it
      contents: [api/index.py]                  # changed files whose text, before and after, it is handed
```

| Key | Meaning |
|---|---|
| `run` | The script. A path in the repository ending `.py` |
| `with` | Up to 20 other files it needs. They are put beside it at the same paths, so it can import them |
| `contents` | Path patterns. A changed file that matches (added or modified, at most 20) is handed over with its whole text at the pull request's head and at the point it branched from |

When a judge is named, **it decides the level of the whole change**. The factory file's `risk` list and `skip_when_only` are not used for that; keep them only if something else reads them.

It needs factory v0.8.0 or later. An earlier gate ignores the key and uses the lists.

## What the judge is given and must answer

The gate runs `python3 scripts/ci/factory_judge.py` with one JSON object on standard input:

```json
{"factory_judge": 1, "pull_request": 12,
 "files": [{"filename": "api/index.py", "status": "modified", "patch": "@@ -1 +1 @@ ...",
            "content": "the whole file at the head commit", "base_content": "the whole file where the branch left"},
           {"filename": "b.py", "status": "renamed", "previous_filename": "a.py"}]}
```

`files` is GitHub's list of the pull request's files. `patch` is absent when GitHub gives none (a binary file, a very large diff). `content` and `base_content` are present only for files matching `contents`; either is `null` when the text could not be had or is over two million characters, and `base_content` is `""` for a new file.

It must print one JSON object on standard output and exit 0:

```json
{"review": "high",
 "reasons": [{"area": "auth", "file": "api/index.py", "rule": "login() changed", "why": "decides who is let in"}],
 "code": ["api/index.py"]}
```

| Field | Meaning |
|---|---|
| `review` | `none` (no review needed), `code` (a review) or `high` (a review, and high risk) |
| `reasons` | For `high`: one for each thing that makes it so. `area` is required and is what the status names; `file`, `rule` and `why` are shown to the reviewer |
| `code` | The changed files the review is of. Left out, it is every changed file |

A script that already has such rules needs only a few lines:

```python
import json, sys
import risk_rules

files = json.load(sys.stdin)["files"]
print(json.dumps(risk_rules.classify(files)))
```

## What stays the factory's

Whatever the judge answers:

- **The factory file, the review standard, the judge's script and the files named in `with` are always high risk.** A change to the rules is judged by the rules as they were, and always gets the most careful review.
- **A path listed under `never_skip` always needs a review.**
- **A reason makes a change high.** An answer cannot name a risk and call the change safe.
- **A judge that fails makes the change high risk.** If it exits with an error, takes more than 60 seconds, prints something that is not the answer above, or one of its files is missing from the default branch, the change is treated as high risk, with the area `judge failed` and what went wrong. A judge can never make a change need less care by breaking.

## How it is run, and what that means for safety

- **The judge is read from the default branch**, through the API, as the factory file is. A pull request cannot change the judge that judges it; its change to the judge takes effect when it merges, having been reviewed as high risk.
- **It runs as a separate program with nothing to use.** Its environment has no token and no secret, only a search path and a language setting. It runs in an empty temporary directory that holds just its own files. It has 60 seconds.
- **The pull request reaches it only as data**, on standard input: file names, diffs and file text chosen by the pull request's author. The judge must treat all of it as text to examine. It must never execute, import or evaluate any of it. Parsing it (as Python's `ast.parse` does) is fine; running it is not.
- **It is your code, running in your workflow.** The factory does not sandbox it beyond the above: it can use the network and read the runner's disk. That is the same trust the repository already gives any script its workflows run from the default branch.
- **Its words are shown to people.** The areas and reasons it returns appear in the commit status and the run's summary, cut to a line each. If it builds them from the pull request's text, that text appears there.

## Seeing what it decides

The gate's status names the judge's areas, and the run's summary lists each reason. `factory.preview` cannot run a judge: with one named it says so, and shows only what the lists would have said.

To try a judge before relying on it, run it yourself on a change, the way the gate does:

```
gh api repos/OWNER/REPO/pulls/NUMBER/files --paginate \
  | python3 -c 'import json,sys; print(json.dumps({"factory_judge": 1, "files": json.load(sys.stdin)}))' \
  | python3 scripts/ci/factory_judge.py
```

(That hands it no `content`; add it by hand for files your rules read.)

## What is not built

- A judge in a language other than Python.
- Handing the judge more than the changed files: other files of the repository, the pull request's description, earlier results.
- Running the judge from the preview.
