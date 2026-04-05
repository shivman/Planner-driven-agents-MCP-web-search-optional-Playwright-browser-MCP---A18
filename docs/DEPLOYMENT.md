# Assignment 18 — Deploy `S18 Class` on AWS EC2

This guide assumes an **Ubuntu** EC2 with a **public IP**, security group allowing **SSH (22)** and **HTTP (80)** / **HTTPS (443)** as needed.

## 1. One-time: AWS setup

1. Create (or pick) an EC2 instance; note **`INSTANCE_ID`** and region.
2. Download **`.pem`** key; `chmod 400 your-key.pem`.
3. Install **AWS CLI** locally and run `aws configure` (or set `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION`).

## 2. Configure scripts (in `reference/S18 Class/`)

```bash
cd "reference/S18 Class"
cp aws.env.example aws.env
# Edit aws.env: INSTANCE_ID, AWS_DEFAULT_REGION, KEY_FILE, REMOTE_APP_DIR
```

Scripts **`start-ec2.sh`** and **`stop-ec2.sh`** source `aws.env` if present.

## 3. Sync code to the server

```bash
cd "reference/S18 Class"
./sync-to-ec2.sh
```

**First run:** create the remote directory once:

```bash
# Replace KEY_FILE and IP after instance is running
ssh -i "$KEY_FILE" ubuntu@YOUR_PUBLIC_IP "mkdir -p ~/my-app"
```

(`sync-to-ec2.sh` uses `REMOTE_APP_DIR`; default matches `~/my-app` when `REMOTE_APP_DIR=/home/ubuntu/my-app`.)

## 4. On the EC2 instance

SSH in and install runtime (adjust Python version to match `.python-version`):

```bash
sudo apt update && sudo apt install -y python3-venv python3-pip git
cd ~/my-app
# Install uv (recommended) or use pip
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
uv sync
cp ENV.example .env
nano .env   # at minimum OPENROUTER_API_KEY (or CEREBRAS_API_KEY / LONGCAT_API_KEY per config/models.json)
```

### Browser MCP (only if you enable SSE in `config/mcp_server_config.yaml`)

In one SSH session:

```bash
cd ~/my-app && uv run python browserMCP/browser_mcp_sse.py
```

In another:

```bash
cd ~/my-app && uv run python main.py
```

For **Canvas “simple frontend” only**, you can skip the full agent and serve static files (see §6).

## 5. Process supervision (keep alive 3–4 days)

Use **`systemd`** units or **`tmux`** so processes survive logout. Example `tmux`:

```bash
tmux new -s agent
# run browser MCP + main.py in panes, or use two tmux sessions
```

## 6. “Simple frontend” public URL

**Option A — Static site:** Put an `index.html` (e.g. under `public/` or `frontend/`) and configure **nginx** to serve it on port 80.

**Option B — Reverse proxy** to a Python HTTP server (not recommended for production; OK for a short demo).

**Security group:** allow **inbound TCP 80** (and **443** if using TLS).

Your **Canvas quiz** answer is the public URL, e.g. `http://ec2-xx-xx-xx-xx.ap-south-1.compute.amazonaws.com/` or your domain.

## 7. After grading

Use **`./stop-ec2.sh`** to stop the instance and reduce cost (you still pay for EBS).

## Checklist

- [ ] `aws.env` filled; `start-ec2.sh` / `stop-ec2.sh` tested
- [ ] `sync-to-ec2.sh` works; `.syncignore` no longer strips all `.html/.js/.css` (fixed in repo)
- [ ] `.env` on server with valid LLM keys
- [ ] Public URL loads in a browser
- [ ] URL submitted on Canvas + email sent to instructors
