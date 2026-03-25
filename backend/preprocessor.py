"""
Pre-processor: Normalizes ticket data and extracts actionable signals.
"""
import re
from datetime import datetime
from models import TicketPayload, NormalizedTicket, IssueType


# Keyword-to-issue-type mapping (order matters — more specific first)
ISSUE_KEYWORDS: list[tuple[IssueType, list[str]]] = [
    (IssueType.DISK_FULL,          ["disk", "space", "storage", "partition", "no space", "inode", "filesystem full", "df -h"]),
    (IssueType.CPU_SPIKE,          ["cpu", "processor", "high load", "load average", "100%", "cpu usage", "cpu spike"]),
    (IssueType.SERVICE_DOWN,       ["service down", "service is down", "not responding", "unresponsive", "connection refused",
                                    "health check fail", "down", "unavailable", "crashed", "restart"]),
    (IssueType.MEMORY_HIGH,        ["memory", "ram", "oom", "out of memory", "swap", "mem usage", "heap"]),
    (IssueType.NETWORK_UNREACHABLE,["network", "unreachable", "connectivity", "ping", "dns", "route", "interface", "packet loss"]),
]

PRIORITY_SEVERITY_MAP = {
    "P1": "critical",
    "P2": "high",
    "P3": "medium",
    "P4": "low",
}


def detect_issue_type(text: str) -> IssueType:
    """Scan concatenated ticket text for known issue keywords."""
    lower = text.lower()
    for issue_type, keywords in ISSUE_KEYWORDS:
        if any(kw in lower for kw in keywords):
            return issue_type
    return IssueType.UNKNOWN


def extract_signals(ticket: TicketPayload) -> dict:
    """Pull structured signals out of free-text fields."""
    combined = f"{ticket.short_description} {ticket.description}"
    lower = combined.lower()

    signals: dict = {}

    # Disk percentage
    disk_match = re.search(r"(\d{1,3})\s*%\s*(?:full|used|usage|disk)", lower)
    if disk_match:
        signals["disk_usage_pct"] = int(disk_match.group(1))

    # CPU percentage
    cpu_match = re.search(r"(\d{1,3})\s*%\s*cpu", lower)
    if cpu_match:
        signals["cpu_usage_pct"] = int(cpu_match.group(1))

    # Memory percentage
    mem_match = re.search(r"(\d{1,3})\s*%\s*mem", lower)
    if mem_match:
        signals["mem_usage_pct"] = int(mem_match.group(1))

    # Port numbers
    port_match = re.search(r"port\s+(\d{2,5})", lower)
    if port_match:
        signals["port"] = int(port_match.group(1))

    # Hostname extraction (simple heuristic)
    host_match = re.search(r"\b([a-z][a-z0-9\-]*(?:prod|dev|stg)[a-z0-9\-]*)\b", lower)
    if host_match and not ticket.affected_host:
        signals["inferred_host"] = host_match.group(1)

    return signals


def normalize(raw: TicketPayload) -> NormalizedTicket:
    """Return a clean, enriched ticket ready for LLM + SOP processing."""
    combined_text = f"{raw.short_description} {raw.description}"

    issue_type  = detect_issue_type(combined_text)
    severity    = PRIORITY_SEVERITY_MAP.get(raw.priority.upper(), "medium")
    signals     = extract_signals(raw)
    host        = raw.affected_host or signals.get("inferred_host", "unknown-host")
    timestamp   = raw.timestamp or datetime.utcnow().isoformat()

    return NormalizedTicket(
        ticket_id          = raw.ticket_id,
        short_description  = raw.short_description.strip(),
        description        = raw.description.strip(),
        priority           = raw.priority.upper(),
        service            = raw.service,
        affected_host      = host,
        timestamp          = timestamp,
        issue_type         = issue_type,
        severity           = severity,
        extracted_signals  = signals,
    )
