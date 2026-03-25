"""
LLM Client — calls Anthropic Claude API (or falls back to mock).

Set LLM_PROVIDER=anthropic in .env with ANTHROPIC_API_KEY.
Set LLM_PROVIDER=mock to run fully offline (demo mode).
"""
import os
import json
import logging
from models import NormalizedTicket, LLMAnalysis

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are an expert Site Reliability Engineer (SRE) AI assistant.
Your job is to analyze IT incident tickets and produce a structured remediation plan.

You MUST respond with ONLY valid JSON — no markdown, no extra text.
The JSON must follow this exact schema:
{
  "issue": "<concise issue classification>",
  "confidence": <float between 0.0 and 1.0>,
  "recommended_action": "<one-sentence human-readable action>",
  "commands": ["<shell command 1>", "<shell command 2>"],
  "reasoning": "<2-3 sentence explanation of your diagnosis>",
  "sop_key": "<one of: disk_full | cpu_spike | service_down | memory_high | network_unreachable | unknown>"
}

Rules:
- confidence reflects how certain you are this diagnosis is correct
- commands must be real, safe Linux shell commands
- sop_key must exactly match one of the provided values
- Never include destructive commands like rm -rf / or shutdown
"""


def build_user_prompt(ticket: NormalizedTicket) -> str:
    return f"""Analyze this IT incident ticket and provide a remediation plan.

Ticket ID: {ticket.ticket_id}
Service: {ticket.service}
Affected Host: {ticket.affected_host}
Priority: {ticket.priority} ({ticket.severity})
Issue Type (pre-classified): {ticket.issue_type.value}
Extracted Signals: {json.dumps(ticket.extracted_signals)}

Short Description:
{ticket.short_description}

Full Description:
{ticket.description}

Respond with JSON only."""


def _call_anthropic(prompt: str) -> LLMAnalysis:
    """Call Anthropic Claude API directly."""
    import anthropic

    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise ValueError("ANTHROPIC_API_KEY not set")

    client = anthropic.Anthropic(api_key=api_key)
    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=1024,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt}],
    )

    raw = response.content[0].text.strip()
    logger.debug("Raw LLM response: %s", raw)

    # Strip markdown fences if present
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]

    data = json.loads(raw)
    return LLMAnalysis(**data)


def _call_bedrock(prompt: str) -> LLMAnalysis:
    """Call AWS Bedrock (Claude on Bedrock)."""
    import boto3

    bedrock = boto3.client(
        service_name="bedrock-runtime",
        region_name=os.getenv("AWS_REGION", "us-east-1"),
    )

    body = json.dumps({
        "anthropic_version": "bedrock-2023-05-31",
        "max_tokens": 1024,
        "system": SYSTEM_PROMPT,
        "messages": [{"role": "user", "content": prompt}],
    })

    response = bedrock.invoke_model(
        body=body,
        modelId="anthropic.claude-3-sonnet-20240229-v1:0",
        contentType="application/json",
        accept="application/json",
    )

    result    = json.loads(response["body"].read())
    raw       = result["content"][0]["text"].strip()
    logger.debug("Raw Bedrock response: %s", raw)
    data      = json.loads(raw)
    return LLMAnalysis(**data)


# ── Mock responses keyed by issue_type ──────────────────────────────────────
MOCK_RESPONSES: dict[str, dict] = {
    "disk_full": {
        "issue": "Critical disk space exhaustion on /var partition",
        "confidence": 0.94,
        "recommended_action": "Remove stale temp files and compressed logs, then verify disk headroom",
        "commands": ["df -h", "du -sh /tmp/*", "find /tmp -type f -mtime +7 -delete", "find /var/log -name '*.gz' -delete", "df -h"],
        "reasoning": "The ticket explicitly states 96% disk usage on /var with nginx failing to write logs. Temp and rotated log files are the safest first candidates for cleanup.",
        "sop_key": "disk_full",
    },
    "cpu_spike": {
        "issue": "Sustained CPU saturation by runaway worker process",
        "confidence": 0.88,
        "recommended_action": "Identify the top CPU-consuming process and capture diagnostics before considering restart",
        "commands": ["top -b -n 1 | head -20", "ps aux --sort=-%cpu | head -10", "uptime"],
        "reasoning": "Ticket reports a Python worker consuming 87% CPU for 20+ minutes causing API timeouts. Diagnostics must be captured first to determine root cause before any process kill.",
        "sop_key": "cpu_spike",
    },
    "service_down": {
        "issue": "Auth service process crash — port not accepting connections",
        "confidence": 0.91,
        "recommended_action": "Review recent logs and restart the auth service via systemctl",
        "commands": ["systemctl status auth-service", "journalctl -u auth-service -n 50 --no-pager", "systemctl restart auth-service", "systemctl status auth-service"],
        "reasoning": "Connection refused on port 8080 after a recent deployment indicates a failed service start. Rolling back did not resolve it, suggesting a config/dependency issue. Restart with log review is the correct first action.",
        "sop_key": "service_down",
    },
    "memory_high": {
        "issue": "Memory pressure from bloated database buffer pool",
        "confidence": 0.82,
        "recommended_action": "Identify top memory consumers and flush OS page cache to relieve pressure",
        "commands": ["free -h", "ps aux --sort=-%mem | head -10", "sync && echo 3 > /proc/sys/vm/drop_caches", "free -h"],
        "reasoning": "92% memory on a DB replica points to an oversized buffer pool or unclaimed cache. Dropping OS caches is safe and often immediately effective without restarting the DB process.",
        "sop_key": "memory_high",
    },
    "network_unreachable": {
        "issue": "Host network connectivity failure",
        "confidence": 0.78,
        "recommended_action": "Diagnose interface, routing table, and DNS resolution on the affected host",
        "commands": ["ip addr show", "ip route show", "ping -c 4 8.8.8.8", "netstat -rn", "cat /etc/resolv.conf"],
        "reasoning": "Network unreachability warrants a systematic check of interface state, routes, and DNS before assuming a hardware or upstream issue.",
        "sop_key": "network_unreachable",
    },
    "unknown": {
        "issue": "Unclassified infrastructure incident",
        "confidence": 0.45,
        "recommended_action": "Gather general system health diagnostics for manual triage",
        "commands": ["uptime", "free -h", "df -h", "top -b -n 1 | head -15"],
        "reasoning": "Insufficient signals to classify with confidence. Broad diagnostics will give the on-call engineer the context needed to proceed.",
        "sop_key": "unknown",
    },
}


def _call_mock(ticket: NormalizedTicket) -> LLMAnalysis:
    """Return a deterministic mock response for demo/offline mode."""
    data = MOCK_RESPONSES.get(ticket.issue_type.value, MOCK_RESPONSES["unknown"])
    # Substitute {service} placeholder for service_down commands
    commands = [cmd.replace("{service}", ticket.service) for cmd in data["commands"]]
    return LLMAnalysis(
        issue=data["issue"],
        confidence=data["confidence"],
        recommended_action=data["recommended_action"],
        commands=commands,
        reasoning=data["reasoning"],
        sop_key=data["sop_key"],
    )


# ── Public entry point ───────────────────────────────────────────────────────

def analyze_ticket(ticket: NormalizedTicket) -> LLMAnalysis:
    """Route to the configured LLM provider and return structured analysis."""
    provider = os.getenv("LLM_PROVIDER", "mock").lower()
    prompt   = build_user_prompt(ticket)

    logger.info("LLM provider: %s | ticket: %s", provider, ticket.ticket_id)

    if provider == "anthropic":
        return _call_anthropic(prompt)
    elif provider == "bedrock":
        return _call_bedrock(prompt)
    else:
        logger.info("Using mock LLM response (set LLM_PROVIDER=anthropic for live calls)")
        return _call_mock(ticket)
