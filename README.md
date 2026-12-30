# OnduAI

Finds companies that may need Tarento's services, proves why with evidence, and scores each opportunity for Sales to
review. Built by Team ENO-ONDU for TRON 3.0.

**Current stage: tested and ready to demo.** All 15 agents work in the browser. All companies are fictional and the model
answers are canned until an admin chooses a model, so nothing is charged. Accuracy with a real model is not measured yet.

## Start

You need Docker running (Docker Desktop, Colima or Podman), `make` and Python 3.

```bash
make up
```

The first start takes several minutes and downloads about 150 MB of search models. Then open <http://localhost:3000>,
choose **Sales** and follow the three steps:

1. **Find**: press **Find companies**, type a business domain such as Banking, and press **Search the internet**. Choose
   companies from the list and press **Check**. The agents collect the proof and give a score.
2. **Reach**: open an opportunity and press **Draft a message**. An admin approves it. You send it yourself and report it.
3. **Win**: report the reply and the meeting. **Meetings** shows what is booked and how it ended.

With sample data the search looks through made-up companies. See "Search the real internet" below.

To run a campaign from the terminal instead, use `make demo`. The API is described at <http://localhost:8000/openapi>.
If a port is taken, set `WEB_PORT` or `API_PORT` in `.env`.

```bash
curl http://localhost:8000/health/ready
curl -X POST http://localhost:8000/api/v1/auth/demo -H 'Content-Type: application/json' -d '{"role":"SALES"}'
```

Use the returned `accessToken` as `Authorization: Bearer <token>` for `/api/v1/me` and `/api/v1/agents`.

`make down` stops everything and keeps the data.

## Show it

[docs/demo/script.md](docs/demo/script.md) is the demo, step by step. [docs/evaluation.md](docs/evaluation.md) has what was
measured and its limits. [docs/test-cases.md](docs/test-cases.md) lists the tests for each case of the specification.

- **Our services**: as Admin, upload and approve a document, then press **Draft services**. Write `Industries:`,
  `Technologies:` and `Problems solved:` under each service; the canned answers need these words.
- **New campaign**: checks every company that fits a customer profile, without a search first.
- **Watched companies**: open a company and press **Watch this company**.

## BMAD mode and plugins

Everything in `plugins/` is off at first. Sign in as **Admin**, open **Settings** and turn on:

- **BMAD-format agents**: a campaign can then run with BMAD, without BMAD, or both side by side with **Compare both**.
- **Sample event news**: one more fictional news source. A run then finds one more event for Placeholder Bank.

With canned answers both modes give the same result. The comparison says something about accuracy only with a real model.
To add your own plugin, read [plugins/README.md](plugins/README.md).

## Test

You also need [uv](https://docs.astral.sh/uv/) and Node.js 22 or newer.

```bash
make test
make lint
make test-db-stop
```

`make evaluate` measures the labelled sample cases and `make speed` the running app.
`make test-screens` tests the running app in a browser. It adds sample records to that app's database.

## What works now

| Part | State |
| --- | --- |
| Schemas and prompts of all 15 agents | Done, generated from `AGENT_SPEC.md` |
| Database with tenant isolation | Done |
| Demo sign-in with three roles | Done |
| Company sign-in (OIDC) | Written, not tested with a real provider |
| Score formula and evidence gate | Done |
| Policy gateway: permissions, budgets, address safety, audit | Done |
| Fictional company sources | Done |
| Full run with the core agents on Google ADK | Done, with canned model answers |
| Background worker: resume after a crash, cancel, retries, time and cost limits | Done |
| Live progress, campaigns and opportunities API | Done |
| Document upload (.pdf, .docx, .md, .txt), chunking and search | Done |
| AI model chosen in Settings, with locked keys and a connection test | Done |
| Local model with Ollama | Done, tried with a real model (see [docs/evaluation.md](docs/evaluation.md)) |
| Claude, Gemini, OpenAI and Hugging Face | Written, not tested with a real key |
| Drafting services and customer profiles, for a person to approve | Done, with canned model answers |
| Contact roles, vendors, message drafts with approval, watching, feedback analysis | Done, with canned model answers |
| Screens for all of the above, on desktop and phone | Done |
| One flow from an internet search to a meeting, with conversations reported by people | Done with sample data |
| Search of the real internet through Claude | Written, tested only against a stand-in |
| BMAD mode with the agents as skills, and a comparison of both modes | Done, with canned model answers |
| Plugins: agent packs and data sources, switched on by an admin | Done |
| Scoring an old opportunity again with other weights, with every earlier score kept | Done |
| Notices in the app: a run ended, news of a watched company, a draft that needs a decision | Done |
| Changing the search model: stored documents are indexed again by themselves | Done |
| Deleting old data after a set time | Done, off until an admin turns it on |
| Traces with OpenTelemetry | Done, off until you turn them on |

## Choose the AI model

Sign in as **Admin**, open **Settings** and choose under **AI model**. The model is tested first and used for new runs.

| Choice | What you need |
| --- | --- |
| Sample answers | Nothing. This is the start |
| Local model with Ollama | [Ollama](https://ollama.com) on this computer and a model that can call tools: `ollama pull qwen3:8b` |
| Other local model server | Its address, such as `http://host.docker.internal:1234/v1` for LM Studio |
| Hugging Face | A token that may call Inference Providers |
| Anthropic Claude, Google Gemini, OpenAI | An API key, the model's two prices and the most one run may cost |

A Claude Pro or Max plan cannot be used: Anthropic lets other programs use an API key only. Keys are locked in the
database and never shown again. They need `KEY_ENCRYPTION_SECRET` in `.env`; `make setup` adds it to an older `.env`.

A local model is slow: a run of a few companies takes many minutes. Companies stay fictional until you turn on the real
internet. On Linux, containers reach Ollama only if it listens on the Docker network: start it with
`OLLAMA_HOST=0.0.0.0`, and set `LOCAL_MODEL_URL` and `LOCAL_MODEL_HOSTS` to the Docker gateway, often `172.17.0.1`. The
reasons for all this are in [ADR 10](docs/ADR/0010-model-settings.md).

## Keep it in order

- **Other weights**: as Admin, open **Customers and services**, press **Draft other weights** and approve them. An open
  opportunity then has **Score again**.
- **Deleting old data**: as Admin, in **Settings**. It is off. It shows what would go before you turn it on. Deleted data
  cannot be brought back.
- **Traces**: `make traces` starts OnduAI with a viewer at <http://localhost:16686>. A run's trace ID is the ID in its web
  address, without the hyphens. To send traces to your own collector, set `TRACES_ENDPOINT` in `.env`.
- **Another search model**: set `EMBEDDING_MODEL` and `EMBEDDING_DIMENSION` in `.env`, then run `make up`.

The reasons are in [ADR 11](docs/ADR/0011-upkeep.md).

## Search the real internet

Ask the team first: it costs money and reads public web sites. In `.env`, set:

```bash
DATA_MODE=live
LIVE_DATA_ENABLED=true
LOCAL_LIVE_SIGN_IN=true
```

Run `make up` again. You then sign in to an empty organisation, apart from the sample data. As Admin, save a Claude API key
in **Settings**, then choose a model and the most one run may cost. Claude does the searching, also when the agents use
another model. The search then works at once. The check of chosen companies first needs an approved customer profile and
service list.

One search reserves up to about 1 USD, so the limit for one run must not be lower. `claude-opus-5-6` needs an account with
30-day data retention. Nobody has tried this with a real key yet. The reasons for this search service, and what
`LOCAL_LIVE_SIGN_IN` changes, are in [ADR 9](docs/ADR/0009-find-reach-win.md).

## Development with BMAD

BMAD Method 7.3.0 is installed for Claude Code in `.claude/skills`. Open this folder in Claude Code and ask for an agent by name.
The stories are in `_bmad-output`. These agents help to build OnduAI; they do not run in it.

| Agent | Role | What it does |
| --- | --- | --- |
| Mary | Business Analyst | Checks whether and why something is worth building, with market research |
| John | Product Manager | Turns the idea into requirements and keeps them true |
| Sofia | Product Owner | Splits the work into epics and stories, and decides what counts as done |
| Sally | UX Designer | Designs how people use the product |
| Winston | System Architect | Makes the technical decisions and names what each option costs |
| Amelia | Developer | Builds, tests, repairs and reviews the code |

The 15 agents that run in OnduAI, and their BMAD skills, are described in the app under **Agents**.
# OnduAi
