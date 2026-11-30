# The factory app

See your factory: what it is, and what it is doing now. One command, on your own machine.

```
python3 -m factory.app --repo OWNER/REPO
```

Run it from a clone of the factory at the version you use, with its one dependency installed (as in step 2 of the [setup guide](SETUP.md)), signed in with `gh` (the GitHub command line). It starts a small web server that only this machine can reach, and opens the page in your browser. `--port` gives another port than 8787, and `--no-open` leaves the browser alone.

Without `--repo` it takes `GITHUB_REPOSITORY`, or the `origin` of the checkout it is started in. The project needs a `factory.yml` on its default branch.

## What you see

**The factory floor**, top to bottom, in the order work travels.

| Part | What it shows |
|---|---|
| Coming in | Each [hopper](HOPPERS.md): whether an agent may start on its items or each waits for a person, how many are waiting, and the first few |
| The front door | The stations every change passes before it may merge, with today's open changes placed where they stand: failing their tests, in review, or ready to merge |
| The lines | Each release line drawn left to right with its stations. A gate says whether it releases by itself, and opens to show what makes it wait for a person. Each line says whether it is flowing, held or stopped, and what it last released |
| The bin | What is waiting for a person to decide |

Click anything with a number to see it in full: where it stands, how long for, what the review said, and a link to it on GitHub.

The shape is drawn at once, from the factory file. Today's work is then read from GitHub, which takes up to a minute on a busy project; the page says so while it waits, reads again every two minutes, and has a button to read now.

## What it does and does not do

- **It looks, and changes nothing.** There is no button that releases, approves, labels or starts anything. The API it uses has no request that writes.
- **It runs for you alone.** The server listens on this machine only (127.0.0.1) and reads GitHub with the access you already have: `GITHUB_TOKEN` if it is set, otherwise the one `gh` is signed in with. The token stays in the server; the page never sees it.
- **It keeps nothing.** Answers are held in memory for a minute, to spare GitHub's hourly allowance, and are gone when you stop it.
- **It shows one project.**

Titles and review notes are other people's words. The page shows them as text, exactly as written.

## What to know

- **A line's releases are followed only when the line names its `workflow`** in the factory file, and only for releases the factory's own gate decided. A project that releases with its own tooling sees "no release seen yet" on that line.
- **"Releases by itself" is what the factory file says the gate may do.** Where a project's own tooling still decides releases, the factory file is a restatement of it.
- **Slow on a busy project.** Reading where every open and recently accepted change stands takes many requests. Keeping what was read, so that it loads at once, is planned.

## What comes next

This is the first step of a larger design: a change's whole journey, history, and for people who are allowed, deciding from the app (giving a go-ahead, releasing what is held). It is built so that the same app can later be hosted for a team. [The API](API.md) says how.
