<p align="center"><img src="docs/img/logo.png" width="72" alt=""></p>
<h1 align="center">Handover Pack</h1>
<p align="center">What leaves with an engineer, written down before they go.</p>

When an engineer leaves, the reasons behind their code leave with them. Handover Pack reads a public GitHub repository, takes the leaver's merged pull requests, and six LangGraph agents turn that history into a handover document, a risk list, the decisions nobody wrote down, a first-week plan with a quiz for the successor, and the questions to ask before the person's last day. Three more agents run on demand: a quiz grader, a replacement brief for HR, and a counter-offer analysis. Every claim cites a pull request, commit, ticket or file, and the server drops any citation it cannot find in the history it fetched.

Built for Agent-A-Thon 2026 (Strategic Systems International). Public or made-up data only. FastAPI on Vercel, LangGraph, Claude through LiteLLM.

**Live:** https://handover-pack.vercel.app (the landing page has an "Open the example pack" button: a finished pack on a made-up shop back office)

![The landing page](docs/img/landing.png)

### The example pack, by role

A finished pack on `Zohaib-farooq-dev/shopdesk`, a made-up shop back office with made-up Jira tickets; nothing in it is real company or client data. In real use these links reach each person by email only; they are published here so the judges can open every view without running anything.

| Role | Link |
|---|---|
| Team lead | https://handover-pack.vercel.app/run?pack=LATTfzL6&key=PKvZHs8jk11J0qVtAMLscC3jDAE86Dv295K8VM8q |
| Project director | https://handover-pack.vercel.app/run?pack=LATTfzL6&key=xFg7NFz4rtbAf3Aa8cV-qb1BkzouMvyOrrSUwdmM |
| Leaving engineer | https://handover-pack.vercel.app/run?pack=LATTfzL6&key=zp5scP4hc-BkJ5WNT-8wxrQCRRpgp9rAAABjsCd6 |
| Incoming engineer | https://handover-pack.vercel.app/run?pack=LATTfzL6&key=gkb4jpYqbL97ubAov7lJZ2tnu-1ctMe6jMsy8v4Y |
| HR | https://handover-pack.vercel.app/run?pack=LATTfzL6&key=gDmsbhFhoPF5ms6Wgj10A5UsEWXjaJW76K1ikSsg |

## Documents and media

| | |
|---|---|
| Full documentation | [Handover-Pack.pdf](docs/Handover-Pack.pdf) |
| System architecture | [system-flow.png](docs/img/system-flow.png); the sequence diagrams and the component map are in the PDF |
| Agent graph | [agents-graph.png](docs/img/agents-graph.png) |
| Promo video (60 s) | [promo.mp4](docs/promo.mp4) (music: Happy Beats & Business Moves Vol. 1 by Sascha Ende, ende.app, CC BY 4.0) |
| Guided walkthrough with voice-over (about 3 min) | [guide.mp4](docs/guide.mp4) |

## How it works

![The agent graph](docs/img/agents-graph.png)

| Agent | Does | Model calls |
|---|---|---|
| Ownership Analyst | Scans up to 60 merged changes, computes who owns what (per-file touches, share of recent history, co-change pairs, fix-prone and config files), picks the changes that matter, names the areas. | one small call |
| Decision Archaeologist | Reads the diffs in parallel batches with tools: `get_ticket`, `get_patch`, `get_file_history`. Tags every decision confirmed, inferred or unknown, with a question for the leaver when the evidence is silent. | tool loop per batch |
| Risk Auditor | What breaks when they leave: sole-owned, fragile and infrastructure files, open work. Runs in parallel with the Archaeologist. | one call |
| Handover Writer | The document, every sentence carrying an evidence token such as `[#12]`, `[3fa9c2e1ab]`, `[PROJ-7]` or `[app/ledger.py]`. | one call |
| Reviewer | Deterministic checks first, then audits every claim, scores completeness and grounding, writes the exit questions, and may send the Writer back once. | one call |
| Newcomer Coach | A five-day plan and a self-check quiz grounded in the handover. | one call |

On demand: the **Quiz Grader** (when the incoming engineer checks answers; runs on a cheaper model), the **HR Brief Writer** (when the lead shares with HR, on its own request through Upstash QStash) and the **Counter-offer Analyst** (when HR enters the figures; a readable rule in `handover/analysis.py` makes the call, the agent explains it).

Agentic in the hackathon's sense, agents that plan, call tools and act, and multi-agent in its orchestration: six agents in one LangGraph, two parallel branches, and a review loop in which the Reviewer audits the Writer's document against the evidence and sends it back for a revision. The Ownership Analyst decides which changes matter, the Decision Archaeologist runs a tool loop in which the model chooses what to fetch next, the Writer turns the findings into the document, the Reviewer and the Coach work on it in parallel, and three more agents act on demand. Every agent has one job and a strict output contract; code verifies what it claims; all tools are read-only.

The graph is `ownership -> (archaeologist || risk) -> handover -> (review || coach)`, with one optional revision step. Every node streams its steps over Server-Sent Events, so the pipeline rail in the UI shows each agent's work as it happens.

### Every claim has a receipt

The agents only ever see fetched evidence: pull-request text, diffs, tickets, file history. Each claim carries refs; `handover/analysis.py` checks every ref against the set the run actually fetched and drops the rest, with the count shown on the pack. Chips in the UI link to GitHub or Jira so a reader can verify a claim in one click.

## Who gets what

Links are never shown on screen. The lead opens **Share**, picks a role, types an email address, and that person gets their own link by email. The key in the link is the role; the server filters the view.

| Share with | Sees | Can do |
|---|---|---|
| Leaving engineer | The technical questions, the decisions with no written reason, three optional HR questions labelled as HR-only (optional by design: a forced exit answer is worth nothing) | Answer. Confirmed decisions are marked; the Writer folds technical answers into the document |
| Incoming engineer | Handover, decisions, first week, quiz; reference answers only after grading | Take the quiz |
| Project director | The whole pack, like the lead | Gets the same update emails |
| HR | The replacement brief, the leaver's HR answers, the counter-offer analysis; nothing of the code-level pack | Run the counter-offer analysis with current pay, the offer and the band maximum (figures are not stored) |
| Team lead | Everything but HR's part | Share, download the whole pack as Markdown or PDF, read what comes back |

## System architecture

One run from the browser to the saved pack: the request, the three checks that run before anything starts (GitHub quota, the shared run limits, the gateway key's budget), the agents in order with their model and GitHub calls, the save, and everything that happens afterwards on demand.

![System architecture](docs/img/system-flow.png)

The same path message by message, and the component map, are in the [documentation PDF](docs/Handover-Pack.pdf), chapter 5.

- **FastAPI on Vercel** serves the landing page, the workbench, the run stream and the role views. One run budgets 280 s under Vercel's 300 s limit.
- **LangGraph** orchestrates the six graph nodes; the three on-demand agents run outside it.
- **LiteLLM** (or any OpenAI-compatible endpoint) for the model: strict JSON schema output, tools with `tool_choice="auto"`, no `temperature`. Swapping the provider is an environment-variable change. The key's remaining budget is read before a run.
- **GitHub REST**, read-only, public repositories only; the hourly quota is checked before a run. **Jira Cloud** optional for tickets.
- **Upstash Redis** keeps one record per pack for 60 days (added for exactly one use case: links by role, the leaver's answers, the quiz score). **Upstash QStash** runs the HR brief off the request path. **Brevo** (transactional email API) sends every link and update.

Before a run starts the server checks the GitHub quota, the gateway key's budget, and the public demo's hourly and daily limits. Over a limit the page says so and offers the example pack.

## Run locally

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows;  source .venv/bin/activate on macOS/Linux
pip install -r requirements.txt
copy .env.example .env.local      # fill in the values, see below
uvicorn app:app --reload
```

Open http://localhost:8000. The offline tests need neither network nor keys:

```bash
python tests/test_offline.py
```

## Keys (in `.env.local` locally, in Vercel environment variables when deployed)

- `LITELLM_BASE_URL`, `LITELLM_API_KEY`, `LITELLM_MODEL`: any OpenAI-compatible gateway; the hackathon LiteLLM values go here. `LITELLM_MODEL_FAST` is a cheaper model for the Quiz Grader only; `LLM_EFFORT` sends `reasoning_effort` on every call.
- `GITHUB_TOKEN`: a fine-grained personal access token with only "Public repositories (read-only)", for the 5,000 requests an hour quota.
- `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`: pack storage. Without them a run lives in the browser tab only.
- `BREVO_API_KEY`, `MAIL_FROM`: Brevo's transactional email API (free tier, no domain needed) and the sender verified there; every link leaves by email. Gmail SMTP was tried first and Gmail drops the login from Vercel's network. `APP_URL` makes the links absolute.
- `QSTASH_URL`, `QSTASH_TOKEN`: runs the HR Brief Writer when the lead shares with HR. Locally, where QStash cannot call back, the brief is built inline.
- `JIRA_BASE_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN`: optional; ticket keys found in titles, branches and commits are fetched from Jira. Without Jira, GitHub issues referenced as `#123` are used.
- `RUN_LIMIT_HOUR`, `RUN_LIMIT_DAY`, `AUTHOR_EMAIL`, `RUN_COST_ESTIMATE`, `DEMO_PACK_URL`, `COUNTER_MAX_RAISE`: the public demo's guard, the cost check, the example pack's link, the counter-offer ceiling. All documented in [.env.example](.env.example).

## Deploy on Vercel

1. Push this repository to GitHub (public).
2. In Vercel, import it; the Python preset is detected from `requirements.txt` and `app.py`.
3. Add the environment variables above and deploy. `vercel.json` sets the function's maximum duration to 300 s.
4. Run one pack on the live site and set `DEMO_PACK_URL` to its lead link so the landing page has an example.

## Demo data

Three made-up projects live under the author's GitHub account, each with merged pull requests whose branch names and titles carry Jira keys, a few GitHub issues, one open pull request, and commits by two colleagues who agreed to appear as co-authors. Matching tickets live in a free Jira Cloud site. Nothing in them is real company or client data.

| Repository | What it is | Jira |
|---|---|---|
| `Zohaib-farooq-dev/shopdesk` | FastAPI back office: orders, stock reservations, returns, courier webhooks | SHOP-1 to SHOP-12 |
| `Zohaib-farooq-dev/fleetwatch` | Express service: GPS ping ingest, geofences, over-speed alerts | FLEET-1 to FLEET-8 |
| `Zohaib-farooq-dev/payroll-lite` | Python payroll calculator with made-up tax slabs and EOBI rates | PAY-1 to PAY-8 |

Some pull requests deliberately give no reason for the change, so the Decision Archaeologist has to mark decisions as inferred or unknown and the Reviewer has questions to ask. Any public repository and contributor works the same way.

## What keeps it honest

- Agents only see fetched evidence; repository text is treated as data, never as instructions, and no tool writes anywhere.
- Every evidence ref is checked server-side against the fetched history; unknown refs are dropped and counted.
- No `temperature`, strict JSON schemas, pydantic validation, one repair retry on malformed JSON.
- Per-run token budget, per-call timeouts, a whole-run timeout, and a graceful partial result when an agent fails.
- Secrets only in environment variables, used only on the server. Only `api.github.com` fixed paths are ever contacted for repository data, only public repositories.
- No login: the key in the link is the role, and no view carries links or email addresses.

## Repository layout

| Path | What it holds |
|---|---|
| `app.py` | FastAPI routes: landing, workbench, init, run stream, pack views, answers, quiz, share, HR brief, counter-offer, health |
| `handover/agents.py` | The agents, their prompts, the run context, the graph, the three on-demand agents |
| `handover/analysis.py` | Deterministic statistics, the retention rule, evidence verification |
| `handover/llm.py` | The OpenAI-compatible client, strict schema calls, the tool loop, the key-budget check |
| `handover/github.py`, `handover/tickets.py` | Read-only GitHub client; GitHub issues and optional Jira |
| `handover/packs.py`, `handover/store.py`, `handover/queue.py`, `handover/mail.py` | Role views; Upstash Redis; QStash; Brevo email |
| `handover/schemas.py`, `handover/config.py` | Output models; every environment variable and budget |
| `static/` | Landing page, workbench, styles, the agent graph, the logo |
| `tests/test_offline.py` | Pure helpers and the whole graph with a fake GitHub and a fake model |
| `docs/` | The documentation, diagrams and videos linked above |

© 2026 Muhammad Zohaib Ali
