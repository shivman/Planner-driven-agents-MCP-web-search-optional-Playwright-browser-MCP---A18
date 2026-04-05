# S18 Class Code (from Canvas)

**Source zip (on this machine):**  
`/Users/mydream/Downloads/S18 Class.zip`

**Extracted copy for this workspace:**  
`reference/S18 Class/` (unzipped from the download above)

## What’s inside (high level)

| Area | Contents |
|------|-----------|
| **App entry** | `main.py`, `HOWTORUN.md`, `README.md`, `pyproject.toml`, `uv.lock` |
| **Agent loop** | `agentLoop/` (agents, flow, planner stack — distinct from the A12 `agent/` name) |
| **Browser MCP** | `browserMCP/` (SSE/stdio, Playwright DOM, tools) |
| **MCP servers** | `mcp_servers/` (math, docs, web tools, multiMCP) |
| **Config** | `config/` (`profiles.yaml`, `models.json`, `mcp_server_config.yaml`, …) |
| **AWS scripts** (root of `S18 Class/`) | `start-ec2.sh`, `stop-ec2.sh`, `sync-to-ec2.sh` |
| **Media / demos** | `media/generated/` — HTML/JS/CSS examples you can point nginx at as a “simple frontend” |

**282 files** in the archive (includes bundled `__pycache__` and session/memory samples from the instructor tree).

## Before you run the EC2 scripts

The bundled scripts contain **the instructor’s example** EC2 id and a **Windows** path to a `.pem` file:

- **`start-ec2.sh` / `stop-ec2.sh`:** replace `INSTANCE_ID` with **your** instance.
- **`sync-to-ec2.sh`:** replace `INSTANCE_ID`, `KEY_FILE` (use your Mac path, e.g. `~/keys/myapp.pem`), and fix remote paths (`~/my-app` etc.) to match how you set up the server.

Never commit private keys or real instance IDs if the folder is pushed to a public repo.
