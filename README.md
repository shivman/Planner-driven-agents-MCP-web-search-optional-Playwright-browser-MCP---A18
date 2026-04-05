# Cortex-R — Agentic Query Assistant

**Suggested GitHub repository name:** `cortex-r` or `cortex-r-agent`  
**Short description (GitHub “About” field):**  
*Multi-agent assistant with planner-driven DAG execution, OpenAI-compatible LLM failover (Cerebras / OpenRouter / Longcat), MCP tool integration (web search, optional browser automation), document distillation, and AWS-ready deployment.*

---

Cortex-R is a **terminal-first reasoning system** that plans work as a directed graph of specialized agents (planner, retriever, thinker, formatter, distiller), executes tool calls through the **Model Context Protocol (MCP)**, and persists session artifacts for analysis. It is designed for **research-style queries**, **grounded web answers**, **PDF ingestion**, and **structured outputs** (JSON, markdown reports).

There is **no bundled web chat UI**; interaction is through `main.py`. A **static frontend** can be served separately for public URLs (e.g. Canvas / EC2 demo).

## Capabilities

| Area | What it does |
|------|----------------|
| **Planning** | Planner proposes a DAG; robust fallbacks when planner JSON is unusable (web, PDF, JSON-only, structured explain). |
| **LLM routing** | Primary + failover across approved OpenAI-compatible providers (`config/profiles.yaml`, `agentLoop/model_manager.py`). |
| **Web** | `search_web_with_text_content` — search + text extraction, citation-oriented prompts for bullet + URL answers. |
| **Browser (optional)** | Playwright-based MCP over **SSE** on `127.0.0.1:8100` when enabled in `mcp_server_config.yaml`. |
| **Documents** | Distiller ingests uploads; Thinker synthesizes from extracted content. |
| **Memory** | Dated session summaries under `memory/` for replay and grading artifacts. |
| **Cloud** | EC2-oriented scripts and deployment notes for a public static URL + optional headless agent on the instance. |

## Repository layout

| Path | Role |
|------|------|
| `reference/S18 Class/` | **Application root** — `main.py`, `agentLoop/`, `mcp_servers/`, `config/`, `browserMCP/`, `pyproject.toml` |
| `reference/S18 Class/README.md` | Quick start and runbook for the app directory |
| `docs/DEPLOYMENT.md` | AWS EC2, sync, nginx/static site, optional browser MCP |
| `frontend/index.html` | Minimal static page template for a public demo URL |
| `prompts/assignment18_stress_prompts.txt` | Copy-paste test prompts (inside `reference/S18 Class/` when using that tree) |

## Quick start (local)

```bash
cd "reference/S18 Class"
cp ENV.example .env   # if present; else create .env from your template
# Set at least one of: CEREBRAS_API_KEY, OPENROUTER_API_KEY, LONGCAT_API_KEY

uv sync
uv run python main.py
```

Optional **browser MCP** (second terminal, after uncommenting SSE server in `config/mcp_server_config.yaml`):

```bash
uv run python browserMCP/browser_mcp_sse.py   # Terminal 1
uv run python main.py                            # Terminal 2
```

## Configuration highlights

- **`config/profiles.yaml`** — Agent persona, LLM provider selection, memory flags.  
- **`config/mcp_server_config.yaml`** — Which MCP servers load (stdio web search vs SSE browser).  
- **`config/models.json`** — Model IDs per provider.  

## Testing

```bash
cd "reference/S18 Class"
uv run python scripts/run_rag_query_test.py           # RAG + bullet checks
uv run python scripts/run_rag_query_test.py --local   # No API: sanitizer + URL filter
```

Stress prompts live in `reference/S18 Class/prompts/assignment18_stress_prompts.txt`.

## Security

- Never commit `.env`, API keys, or `.pem` keys.  
- Keep MCP browser SSE on **localhost**; do not expose port `8100` publicly without hardening.  

## Publishing to GitHub (this assignment only)

**Remote:** [Planner-driven-agents-MCP-web-search-optional-Playwright-browser-MCP---A18](https://github.com/shivman/Planner-driven-agents-MCP-web-search-optional-Playwright-browser-MCP---A18)

- Push **only** the `assignment18/` tree (or the subset your class allows), not other courses or `asi5` siblings.
- **Do not commit** `.env`, `aws.env`, or `*.pem`. Copy `reference/S18 Class/ENV.example` → `.env` on each machine. `.gitignore` is set up to help; run `git status` before every commit.
- Clone URL: `https://github.com/shivman/Planner-driven-agents-MCP-web-search-optional-Playwright-browser-MCP---A18.git`  
  SSH: `git@github.com:shivman/Planner-driven-agents-MCP-web-search-optional-Playwright-browser-MCP---A18.git`

## License / course materials

Course zip and Canvas content remain property of the respective instructors. This README describes an open portfolio presentation of the implementation you built on top of that base.

---

### Academic context — EAG Assignment 18

This project was developed and packaged for **The School of AI — EAG V1, Session / Assignment 18** (*Migrating to AWS*). It satisfies the spirit of the assignment: runnable agent stack, optional cloud deployment, public URL via static frontend, and operational EC2 start/stop/sync scripts as documented in **`docs/DEPLOYMENT.md`** and the Canvas Session 18 materials.

**Course references (Canvas login required):**  
[Session 18 — Migrating to AWS](https://canvas.instructure.com/courses/11514125/pages/session-18-migrating-to-aws) · [Session 18 — Assignment QnA](https://canvas.instructure.com/courses/11514125/quizzes/22681487)

Use this section for your own transcripts, portfolio footers, or README badges (e.g. “Built for EAG — Assignment 18”).
