# DeepAgent — Always-On AI Ops Coworker

An autonomous AI operations coworker built on **Rasa CALM** with voice interaction,
agentic sub-agents, and a real-time command center dashboard.

```
              ears                  brain                 voice
  user  --> Speechmatics ASR --> Rasa CALM (agent) --> Rime TTS --> user
                                      |
                                      +-- Nebius Token Factory (LLM inference)
                                      +-- MCP tools (runbook search, ops APIs)
```

## What It Does

- **Support ticket management** — create, look up, list, and update tickets through natural conversation
- **Incident triage** — walk through severity assessment, impact analysis, and runbook-guided response
- **Runbook search** — a ReAct sub-agent searches internal runbooks via MCP tools to answer ops questions
- **Voice interaction** — Speechmatics ASR for listening, Rime TTS (lyra voice) for speaking
- **Cross-session memory** — conversations, tickets, and agent plans persist across restarts via SQLite
- **Real-time dashboard** — command center UI with live service monitoring, kanban board, and chat interface

## Architecture

| Layer | Technology | Role |
|-------|-----------|------|
| **Brain** | Rasa CALM + CompactLLMCommandGenerator | Deterministic flow execution with LLM-powered command generation |
| **LLM** | Nebius Token Factory (Qwen3 / MiniMax) | Command generation + agentic reasoning |
| **Voice** | Speechmatics ASR + Rime TTS | Real-time speech-to-text and text-to-speech |
| **Agentic** | Native Rasa ReAct sub-agent + MCP | Tool-calling agent for runbook search |
| **Storage** | SQLite (WAL mode) | Tickets, tracker state, agent plans, session memory |
| **Dashboard** | Node.js + Express + Socket.io | Real-time service management and chat UI |

## Prerequisites

- Python **3.10 or 3.11**
- [`uv`](https://github.com/astral-sh/uv) (package manager)
- `ffmpeg` (optional, for audio playback in CLI mode)
- API keys: Rasa Pro license, Nebius, Speechmatics, Rime (see `.env.example`)

## Quick Setup

```bash
git clone <repo-url> && cd rasa-deepagents
cp .env.example .env          # paste your API keys
make install                   # create .venv and install dependencies
make verify                    # pre-flight check: python, keys, deps, services
make train-agentic             # train with all flows + sub-agents
```

## Running

> **Important:** You must run `make train-agentic` before starting the dashboard.
> The dashboard starts Rasa automatically, but Rasa needs a trained model to load.

### Option 1: Dashboard (recommended)

```bash
node dashboard/server.js
```

Open **http://localhost:3000** — the dashboard starts all services automatically and provides:
- Live service terminals with restart/kill controls
- Kanban board showing tickets, active runbooks, and completed items
- Chat interface with Rime voice (lyra)
- **Fresh Start** button to wipe DB and restart everything
- **Kill All** button to stop all services and free ports

### Option 2: Manual (3+ terminals)

```bash
make run-mcp              # tab 0 — MCP tool server (:8000)
make run-actions          # tab 1 — action server (:5055)
make run-rasa-agentic     # tab 2 — Rasa server (:5005)
make demo-text            # tab 3 — CLI chat (or `make demo` for voice)
```

## What You Can Say

| Intent | Example | What Happens |
|--------|---------|-------------|
| **Log a ticket** | "I need to open a support ticket" | Guided flow: summary, category, priority, email |
| **Check status** | "What's the status of TCK-1001?" | Looks up ticket in DB |
| **List tickets** | "Show me all open tickets" | Lists with optional status filter |
| **Update ticket** | "Mark TCK-1001 as resolved" | Updates status in DB |
| **Triage incident** | "We have a production outage on payments" | Severity assessment + runbook steps |
| **Search runbooks** | "How do I investigate wrong invoice totals?" | Sub-agent searches MCP runbook tools |
| **Greeting** | "Hey!", "How are you?" | Friendly, natural response |
| **Capabilities** | "What can you help me with?" | Lists all available features |

## Project Structure

```
config.yml                    Rasa CALM pipeline configuration
endpoints.yml                 LLM models, tracker store, MCP servers
credentials.yml               Channel configuration
custom_command_prompt.jinja2   LLM command prompt with agent personality
domain/                       Slots, responses, and domain definitions
data/flows/                   Conversational flows (support, triage, greeting, etc.)
actions/                      Custom actions + persistent stores
  actions.py                  All action implementations
  work_items.py               SQLite work-item store (tickets, incidents)
  scratchpad.py               Agent planning and progress tracking
  tickets.py                  Ticket utilities and session memory
voice/                        Voice client (Speechmatics + Rime + CLI)
agentic/                      ReAct sub-agent + MCP tool server
  sub_agents/                 ops_assistant agent config
  flows/                      Agent-delegating flows
  servers/                    MCP runbook search server
dashboard/                    Web dashboard (Express + Socket.io)
  server.js                   Backend: service management, TTS proxy, DB poller
  public/index.html           Command center frontend
scripts/                      Utilities (verify_setup.py, heartbeat.py)
tests/e2e/                    End-to-end tests
```

## Key Design Decisions

- **Deterministic flows** — Rasa CALM flows own conversation logic; the LLM only generates commands, never free-form responses
- **NLG rephrasing disabled** — all responses are template-grounded, no hallucination risk
- **Agent scratchpad** — internal planning state injected into the LLM prompt keeps the agent on-track during multi-step flows
- **SQLite WAL mode** — thread-safe concurrent access from action server, heartbeat, and dashboard
- **Rime TTS server-side** — API key stays on the server, audio streamed to browser

## Configuration

### LLM Models (endpoints.yml)

Two model groups are configured on Nebius Token Factory:

- **nebius_command_llm** — Qwen3-235B for command generation (high precision, low temperature)
- **nebius_agent_llm** — MiniMax-M2.5 for agentic tool-calling (moderate temperature)

Update model IDs and regions in `endpoints.yml` if they change on the Nebius console.

### Voice

The default voice is **Rime lyra** (calm, professional). Change the speaker in:
- `voice/rime_service.py` — `DEFAULT_SPEAKER` for CLI demo
- `dashboard/public/index.html` — `speaker: 'lyra'` in the `speakText()` function

Browse available voices at [rime.ai](https://rime.ai).

## Author

**Amar Nagargoje** — [nagargoje.a@northeastern.edu](mailto:nagargoje.a@northeastern.edu)
