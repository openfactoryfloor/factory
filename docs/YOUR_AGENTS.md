# Your agents

Let your own agent (Claude, Codex, a script) see your factory. **It can look, and nothing else.**

**Off on every floor unless whoever runs it turns it on, and not yet run against a real GitHub or a real AWS.** Everything below is tested against made-up ones.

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

**To switch agents off:** take `FACTORY_AGENTS` out, which refuses every agent at once. Then end the GitHub access kept for them, which would otherwise stay, locked, for up to six months: the same command with `off all`.

Without the client secret this command cannot tell GitHub: the access is no longer kept, and GitHub ends it within eight hours.

### Switching it on, on AWS

By hand: the hosting tool does not do this yet. While it is on, `update NAME --version VERSION` works as before. Any other setting `update` changes, `create` and `switch` are refused, with nothing changed: take `FACTORY_AGENTS` out first for a setting, and the two routes for the others. Run the version that has this first; an earlier one has no way in for the routes.

The front answers agents by two routes of their own and refuses those addresses by any other, so nothing works until both are there. Each needs a limit, well under the API's own.

```
aws apigatewayv2 create-route --api-id API --route-key 'POST /mcp' --target integrations/INTEGRATION
aws apigatewayv2 create-route --api-id API --route-key 'GET /agent/{proxy+}' --target integrations/INTEGRATION
aws apigatewayv2 update-stage --api-id API --stage-name '$default' \
    --route-settings '{"POST /mcp": {"ThrottlingRateLimit": 2, "ThrottlingBurstLimit": 10}, "GET /agent/{proxy+}": {"ThrottlingRateLimit": 2, "ThrottlingBurstLimit": 10}}'
```

`INTEGRATION` is the one the floor's `$default` route has (`aws apigatewayv2 get-routes --api-id API`). Write in `--route-settings` the limits of every other route that has one as well. Then set `FACTORY_AGENTS` on the function, with every setting it already has. No new table, key or permission is needed. (Take it that whatever is left out of `--route-settings` loses its own limit: this has not been tried on AWS.) To undo it: take the setting out, `off all`, then delete the two routes.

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
