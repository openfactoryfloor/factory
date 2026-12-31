# Your agents

Let your own agent (Claude, Codex, a script) see your factory. **It can look, and nothing else.**

From 0.157.0. **Off on every floor unless whoever runs it turns it on, and not yet run against a real GitHub or a real AWS.** Everything below is tested against made-up ones.

## Connect one

1. On your factory's page, open the menu under your name and press **Your agents**.
2. Name it and press **Connect an agent**. GitHub is asked who you are, once.
3. Copy the key and the address, and give both to your agent. The key is shown once.

An agent that speaks [MCP](https://modelcontextprotocol.io) is given the address `https://YOUR-FLOOR/mcp` and the key as a header, `Authorization: Bearer KEY`. Anything else can ask by address: `/agent/...` answers what the page's own `/api/v1/...` answers.

```
curl -H "Authorization: Bearer $FACTORY_AGENT_KEY" https://YOUR-FLOOR/agent/projects
```

A few apps take an address and no key. Those cannot be connected yet.

## What it can do

It has the looks on [the one list](API.md#every-address-on-one-list): your projects, where every change stands, what happened, what it cost, your own requests. It sees what you see and no more. Its answers say what *it* may do, look, and never what you may decide.

It cannot ask for work, merge, reject, release or give a go-ahead. When something needs you, its answer has one link.

**What it reads goes to whoever makes it.** If your project is private, that is private work going to them.

**Titles and names are other people's words.** Each answer by MCP says so first. An agent that does as a title tells it is a risk of the agent's own, and looking is all it could do here.

## Keep it to some organisations

Under **Your agents**, open "In all your organisations" and tick those it may look in. It then sees no other, nor any you join later. Only the box "All, and any you join later" lets it see all of them again.

## Turn one off

**Your agents**, then **Turn off**. It stops at its next question. **It goes on when you sign out.** Losing a project on GitHub stops them seeing it, within five minutes.

One also ends by itself: after 30 days unused, or six months.

## For whoever runs a floor

| Setting | What it does |
|---|---|
| `FACTORY_AGENTS=on` (`--agents on`) | Lets people connect agents. Only on a floor [serving the records in its store](SERVERLESS.md#serving-the-records-factory_projectsstore) that signs people in with one click. Anything else: nothing is started |
| `FACTORY_AGENTS_SINCE=2027-01-31T09:00:00Z` | Refuses every agent made before then |

To turn off one person's, from your copy of Open Factory Floor (`gh api users/LOGIN --jq .id` says the number; they can connect again):

```
.venv/bin/python -m factory.agents --hosted https://YOUR-FLOOR --store dynamodb://TABLE off PERSON_NUMBER
```

**To switch agents off:** take `FACTORY_AGENTS` out ([on AWS](#switching-it-on-on-aws), `--agents off`), which refuses every agent at once. Then end the GitHub access kept for them, which would otherwise stay, locked, for up to six months: the same command with `off all`.

Without the client secret this command cannot tell GitHub: the access is no longer kept, and GitHub ends it within eight hours.

### Switching it on, on AWS

For a floor at [an address of its own](SERVERLESS.md#an-address-of-its-own). Agents come by two routes of their own, each with a limit under the whole floor's, so that they cannot use up what everybody may ask.

1. Move the floor to 0.157.0 or later.
2. Make the two routes:
   ```
   python3 hosting/aws_serverless.py update NAME --agent-routes
   ```
3. **Give them their limits, by hand, once.** The tool may not change a stage, so it prints the command. It looks like this:
   ```
   aws apigatewayv2 update-stage --api-id API --stage-name '$default' \
       --route-settings '{"POST /mcp": {"ThrottlingRateLimit": 2, "ThrottlingBurstLimit": 10}, "GET /agent/{proxy+}": {"ThrottlingRateLimit": 2, "ThrottlingBurstLimit": 10}}'
   ```
   **Changing a stage may drop the limits of routes left out of it.** The command as printed carries every limit there is now: run it as printed, soon after it is printed. Then look that every route still has its limit: `aws apigatewayv2 get-stages --api-id API`. None of this has been tried on AWS: try it first on an API that does not matter.
4. Let agents in. It is refused until all of that is there:
   ```
   python3 hosting/aws_serverless.py update NAME --agents on
   ```

**Any later change of the stage by hand must carry every route's limits too**, these two among them. While agents are let in and a route or a limit is missing, `list` and every `update` say so, and print what puts it right.

No new table, key or permission is needed. Every other `update` goes on as before, and so do `create` and `switch`, unless the API has some other route as well.

**Off:** `update NAME --agents off`, then the `off all` command it prints. The two routes may stay: they lead to "nothing at that address". To take them off, `aws apigatewayv2 get-routes --api-id API` gives each one's `RouteId`, then `aws apigatewayv2 delete-route --api-id API --route-id ROUTE`.

### What is kept, and how it is held

| In the store | What it holds |
|---|---|
| `agent/HASH` | Under a hash of the key, which is never kept: whose it is (GitHub's number), its name, the organisations it is held to (`null` for all of them, never an empty list), when it was made, the day it was last used, which `agentpass` it looks with |
| `agents/PERSON` | That person's agents, ten at most, and the name of their `agentpass` |
| `agentpass/PERSON.ID` | One pair of GitHub tokens for all of that person's agents, **locked** for words that name its kind and the person. It is kept and renewed as [a sign-in is](SERVERLESS.md), for six months at most, and only while it is used. Refused by GitHub, it ends, and its agents with it |
| `agentpass-renewing/…`, `agentpass-refused/…` | As `renewing/` and `refused/`, for it |
| `agentsall` | A hash and an ending for each agent: 1,000 at most on a floor |
| `agentspeople` | The number of everybody who connected one, for six months: 5,000 at most. `off all` goes by it |
| `agenttrips/PERSON` | When GitHub made a token for this person in the last hour |
| `connecting/HASH`, `agentattempt/HASH` | An agent being connected, ten minutes at most: its name, and for a moment the pair and the verifier, both **locked** |
| `agentfresh/PERSON/PROJECT` | For a minute: a new reading was asked for |

- **An agent never holds your GitHub access, only its key.** The floor looks with a pass of its own, apart from your sign-in.
- **The floor cannot write for an agent.** What answers it holds a word in place of a token. The token is put on in one place, which sends a `GET` to `api.github.com` and refuses everything else, GraphQL and redirects included.
- **So two things differ from the page.** An agent is told whether there are pictures and given a link, never a picture: which ones the page showed *you* is written down with what you decide, and an agent's look must never pass for yours. And a reading made for an agent lacks what only GraphQL says, so it is kept apart (`agents.reading.json`), never shown to people and never put in the project's history. An agent is given a person's reading when that is the newer.
- **Connecting is held to three an hour**, and refused when GitHub has already made six tokens for the person in the hour. GitHub drops the oldest past ten, which would sign somebody out. Nothing an agent does begins a trip through GitHub.
- **An agent may ask 60 times a minute and 1,000 an hour**, and have one new reading a minute for each project, whoever's agent asks for that person. The first two are counted by each copy of the function alone, so with several copies running the true limit is higher; the routes' own limits hold for all.
- **A key and a sign-in in one request are refused**, and so is a request from another website's page.
- **Turning off a person's last agent** also ends that one token at GitHub, never their permission for the app.
