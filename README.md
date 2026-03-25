# 🛡️ AI-L1 Auto-Remediation System

> **POC** — Automated incident analysis, LLM-powered decision-making, and human-in-the-loop approval execution.

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         AI-L1 AUTO-REMEDIATION FLOW                         │
└─────────────────────────────────────────────────────────────────────────────┘

  ITSM / Test Script
       │
       ▼
  ┌──────────────┐
  │  POST /ticket│  ← Raw JSON ticket (ServiceNow-like payload)
  │  FastAPI API │
  └──────┬───────┘
         │
         ▼
  ┌──────────────────┐
  │   Pre-Processor  │  ← Normalize fields, extract signals
  │   preprocessor.py│    (issue_type, severity, disk%, CPU%, port, host)
  └──────┬───────────┘
         │
         ▼
  ┌──────────────────┐
  │  LLM Reasoning   │  ← Claude / Bedrock / Mock
  │  llm_client.py   │    → issue, confidence, recommended_action, commands
  └──────┬───────────┘
         │
         ▼
  ┌──────────────────┐
  │   SOP Mapper     │  ← Match sop_key → playbooks.json
  │   sop_mapper.py  │    Merge LLM commands + SOP commands (deduplicated)
  └──────┬───────────┘
         │
         ▼
  ┌──────────────────┐
  │  Command Validator│ ← Blocklist (rm -rf /, dd, mkfs…)
  │  validator.py    │    Whitelist (df, ps, systemctl status/restart…)
  └──────┬───────────┘
         │
         ▼  (saved to SQLite — status: pending_approval)
  ┌──────────────────────────────────────────────┐
  │               STREAMLIT HITL UI               │
  │  ┌──────────────────────────────────────────┐ │
  │  │ Ticket details  │ LLM finding            │ │
  │  │ Confidence bar  │ Recommended action     │ │
  │  │ Terminal view of commands                │ │
  │  │                                          │ │
  │  │  [ ✅ APPROVE ]    [ ❌ REJECT ]          │ │
  │  └──────────────────────────────────────────┘ │
  └──────┬───────────────────────────────────────┘
         │ POST /decide/{id}  POST /execute/{id}
         ▼
  ┌──────────────────┐
  │  Execution Layer │  ← AWS SSM Run Command  |  local subprocess  |  mock
  │  executor.py     │    Returns stdout/stderr per command
  └──────┬───────────┘
         │
         ▼
  ┌──────────────────┐
  │  SQLite Logger   │  ← incidents table + feedback table
  │  db_logger.py    │    Full audit trail + approval stats
  └──────────────────┘
```

---

## Folder Structure

```
HITL-POC/
│
├── backend/
│   ├── main.py          # FastAPI app — all HTTP endpoints
│   ├── models.py        # Pydantic data models
│   ├── preprocessor.py  # Signal extraction + normalization
│   ├── llm_client.py    # LLM routing (Anthropic / Bedrock / Mock)
│   ├── sop_mapper.py    # Playbook mapping + command merging
│   ├── validator.py     # Blocklist / whitelist guardrails
│   ├── executor.py      # SSM / local / mock execution engine
│   └── db_logger.py     # SQLite audit trail + feedback loop
│
├── ui/
│   └── app.py           # Streamlit operator console
│
├── data/
│   ├── playbooks.json   # 5 predefined SOP playbooks
│   └── sample_tickets.json  # 4 test tickets
│
├── logs/                # Auto-created at runtime
│   ├── incidents.db     # SQLite database
│   └── app.log          # Application log
│
├── test_e2e.py          # CLI end-to-end test script
├── .env.example         # Environment variable template
├── requirements.txt
└── README.md
```

---

## Quick Start (5 minutes)

### 1. Install dependencies

```bash
cd ai-l1-remediation
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env if needed — defaults work for demo (mock LLM + mock executor)
```

### 3. Start the API

```bash
cd backend
uvicorn main:app --reload --port 8000
```

Open `http://localhost:8000/docs` to see the interactive Swagger UI.

### 4. Start the Streamlit UI

```bash
# In a new terminal
cd ui
streamlit run app.py --server.port 8501
```

Open `http://localhost:8501`

### 5. Run the end-to-end test

```bash
# In a new terminal (from project root)
python test_e2e.py           # interactive — prompts for approval
python test_e2e.py --approve # auto-approve all
python test_e2e.py --ticket 2 --approve  # use 3rd sample ticket
```

---

## Demo Flow (Step by Step)

1. Open the Streamlit UI at `http://localhost:8501`
2. In the **Submit Ticket** page, select a sample from the dropdown (e.g., the disk full P1)
3. Click **🚀 Analyze Ticket**
4. Observe the LLM analysis panel:
   - Issue classification
   - Confidence score (color-coded bar)
   - Reasoning paragraph
   - Commands rendered in a terminal view
5. Click **✅ Approve** — the commands execute immediately (mock by default)
6. View the command output in the terminal panel
7. Switch to **Review Incidents** to see the full audit trail
8. Switch to **Feedback Stats** to see approval rate metrics

---

## API Endpoints

| Method | Path                  | Description                             |
|--------|-----------------------|-----------------------------------------|
| GET    | `/health`             | Liveness check                          |
| POST   | `/ticket`             | Ingest + fully analyze a ticket         |
| GET    | `/ticket/{id}`        | Fetch full incident record              |
| GET    | `/tickets`            | List recent incidents (summary)         |
| POST   | `/decide/{id}`        | Record human decision (approve/reject)  |
| POST   | `/execute/{id}`       | Execute approved commands               |
| GET    | `/feedback/stats`     | Aggregate approval/confidence stats     |

### Example: Submit a ticket

```bash
curl -X POST http://localhost:8000/ticket \
  -H "Content-Type: application/json" \
  -d '{
    "ticket_id": "INC0099001",
    "short_description": "Disk space critically low on prod-web-01",
    "description": "Server prod-web-01 is at 96% disk usage on /var. Nginx cannot write logs.",
    "priority": "P1",
    "service": "web-frontend",
    "affected_host": "prod-web-01"
  }'
```

### Example: Approve and execute

```bash
curl -X POST http://localhost:8000/decide/INC0099001 \
  -H "Content-Type: application/json" \
  -d '{"decision": "approved"}'

curl -X POST http://localhost:8000/execute/INC0099001
```

---

## Switching to Live LLM (Anthropic)

```bash
# In .env:
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=sk-ant-YOUR_KEY_HERE
```

Restart the backend. Every ticket submission will now call `claude-sonnet-4-20250514`.

---

## Switching to AWS Bedrock

```bash
# In .env:
LLM_PROVIDER=bedrock
AWS_REGION=us-east-1
# Ensure AWS credentials are configured (aws configure or IAM role)
```

Required IAM permissions: `bedrock:InvokeModel`

---

## Switching to Real Execution (AWS SSM)

```bash
# In .env:
EXECUTOR=ssm
AWS_REGION=us-east-1
```

Required IAM permissions: `ssm:SendCommand`, `ssm:GetCommandInvocation`, `ec2:DescribeInstances`

The EC2 instances must have the **SSM Agent** installed and an IAM role with `AmazonSSMManagedInstanceCore`.

The `affected_host` field in the ticket should be either:
- An EC2 instance ID: `i-0abc123def456789`
- An EC2 Name tag value: `prod-web-01`

---

## Predefined Playbooks

| Key                   | Risk   | Description                              |
|-----------------------|--------|------------------------------------------|
| `disk_full`           | Low    | Clean /tmp, remove compressed logs, verify |
| `cpu_spike`           | Low    | Capture top/ps diagnostics               |
| `service_down`        | Medium | Check status, review logs, restart       |
| `memory_high`         | Medium | Identify consumers, drop OS caches       |
| `network_unreachable` | Low    | Check interfaces, routing, DNS, ping     |

Edit `data/playbooks.json` to add more playbooks — no code changes required.

---

## Command Validator Rules

**Always blocked (regardless of playbook or LLM):**
- `rm -rf /` and similar destructive recursive deletes
- `dd if=...` (disk imaging/overwriting)
- `mkfs`, `fdisk`, `parted` (filesystem operations)
- `shutdown`, `reboot`, `halt`, `poweroff`
- `curl ... | bash` or `wget ... | sh` (remote code execution)
- Overwrites to `/etc/*` files

**Allowed (whitelist):**
- Read commands: `df`, `du`, `free`, `top`, `ps`, `uptime`, `ip`, `netstat`
- Service ops: `systemctl status/restart/start/stop`
- Scoped cleanup: `find /tmp ...`, `find /var/log ...`
- Network diagnostics: `ping`, `traceroute`, `dig`, `nslookup`

---

## Feedback Loop

Every human decision (approve/reject) and execution result is stored in the `feedback` table. The `/feedback/stats` endpoint aggregates:

- Total decisions, approval rate
- Average LLM confidence on approved actions
- Per-issue-type breakdown

This data is the foundation for future fine-tuning — e.g., auto-approving high-confidence, low-risk actions.

---

## Extending the System

| What                         | Where                              |
|------------------------------|------------------------------------|
| Add a new playbook           | `data/playbooks.json`              |
| Add a new issue type         | `models.py` + `preprocessor.py`   |
| Adjust the LLM prompt        | `backend/llm_client.py`            |
| Add a blocked command pattern| `backend/validator.py`             |
| Add a UI page                | `ui/app.py`                        |
| Add a new executor backend   | `backend/executor.py`              |

---

## Design Decisions

- **Mock-first**: Every external dependency (LLM, SSM) has a mock fallback so the POC runs fully offline for demos.
- **Pydantic everywhere**: All data shapes are typed from edge to edge — easy to catch bugs early.
- **SOP + LLM merge**: SOP commands take precedence; LLM adds context. Neither alone is enough.
- **Validator as a hard gate**: No command can reach the executor without passing the validator, regardless of LLM confidence.
- **SQLite for simplicity**: Single file, zero infra, but the schema is production-ready for migration to Postgres.
