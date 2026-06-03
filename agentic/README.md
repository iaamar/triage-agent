# Agentic Layer — ReAct Sub-Agent + MCP

A native Rasa ReAct sub-agent (**ops_assistant**) that answers open-ended
"how do I..." questions by calling MCP tools in a reason-act-observe loop.
100% native Rasa — no LangGraph.

## Components

- `sub_agents/ops_assistant/config.yml` — ReAct sub-agent config (uses `nebius_agent_llm`)
- `flows/ops_help.yml` — flow that delegates to the sub-agent
- `servers/ops_mcp_server/` — MCP server with runbook search tools

## Usage

The agentic layer is included when training with:

```bash
make train-agentic
```

And runs alongside the other services:

```bash
make run-mcp              # MCP tool server on :8000
make run-actions          # action server
make run-rasa-agentic     # Rasa with sub-agent loaded
```

Then ask: *"How do I investigate wrong invoice totals?"* — the sub-agent searches
the runbooks, pulls the relevant one, and answers from it.

Swap the mock MCP tools in `servers/ops_mcp_server/` for your real APIs
(Jira, Notion, PagerDuty, internal search) to make the agent genuinely useful.
