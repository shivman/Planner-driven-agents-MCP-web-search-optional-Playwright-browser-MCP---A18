# Cortex-R — application package

This directory is the **runnable project**: agent loop, MCP servers, models, and CLI entrypoint.

## One-line pitch

Planner-orchestrated agents + MCP (web search, optional browser) + document distillation — run from the terminal with `uv run python main.py`.

## Requirements

- Python 3.11+ (see `.python-version` if present)
- [uv](https://github.com/astral-sh/uv) recommended
- API keys in `.env` (OpenAI-compatible providers only): `CEREBRAS_API_KEY`, `OPENROUTER_API_KEY`, and/or `LONGCAT_API_KEY`

## Run

```bash
cd "/path/to/S18 Class"
uv sync
uv run python main.py
```

Follow prompts: optional file paths (one per line, blank line to finish), then your question. Type `exit` or `quit` to leave.

## Optional: browser MCP (SSE)

1. Uncomment the `webbrowsing` block in `config/mcp_server_config.yaml` (URL must match `http://127.0.0.1:8100/sse` or `localhost`).
2. Terminal A: `uv run python browserMCP/browser_mcp_sse.py`
3. Terminal B: `uv run python main.py`

If you only need **search + page text extraction**, keep browser commented; `mcp_server_3.py` (stdio) is enough.

## Docs in-tree

| File | Purpose |
|------|---------|
| `HOWTORUN.md` | Legacy class notes + example browser-heavy queries |
| `config/profiles.yaml` | Persona **Cortex-R**, primary LLM, memory |
| `config/mcp_server_config.yaml` | Active MCP servers |
| `prompts/assignment18_stress_prompts.txt` | Regression / demo prompts |

## Parent documentation

For **GitHub-facing** overview, AWS deployment, and Canvas checklist, see the repo root **`README.md`** one level up under `assignment18/` (if you cloned the full assignment tree).

---

*Implements the agentic stack for **EAG Assignment 18** (Session 18 — AWS migration track).*
