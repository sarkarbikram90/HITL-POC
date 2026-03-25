#!/usr/bin/env python3
"""
End-to-end test script for the AI-L1 Remediation API.
Walks through the full flow: ingest → analyze → decide → execute.

Usage:
    python test_e2e.py
    python test_e2e.py --ticket 1    # run ticket at index 1 in sample_tickets.json
    python test_e2e.py --approve     # auto-approve (default: ask)
"""
import json
import sys
import argparse
import requests
from pathlib import Path

API_BASE = "http://localhost:8008"
SAMPLES  = Path("data/sample_tickets.json")
SEP      = "─" * 60


def req(method, path, **kwargs):
    resp = getattr(requests, method)(f"{API_BASE}{path}", **kwargs)
    resp.raise_for_status()
    return resp.json()


def print_section(title: str, data):
    print(f"\n{SEP}\n{title}\n{SEP}")
    if isinstance(data, dict):
        print(json.dumps(data, indent=2, default=str))
    else:
        print(data)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ticket",  type=int, default=0, help="Sample ticket index (0-based)")
    parser.add_argument("--approve", action="store_true", help="Auto-approve without prompting")
    args = parser.parse_args()

    # ── Health check ────────────────────────────────────────────────────────
    print("\n🔍 Checking API health…")
    try:
        health = req("get", "/health")
        print(f"✅ {health}")
    except Exception as e:
        print(f"❌ API not reachable: {e}")
        print("   Start the backend first: cd backend && uvicorn main:app --reload")
        sys.exit(1)

    # ── Load sample ticket ────────────────────────────────────────────────────
    with open(SAMPLES) as f:
        tickets = json.load(f)

    ticket = tickets[args.ticket % len(tickets)]
    print_section(f"📋 Test Ticket: {ticket['ticket_id']}", ticket)

    # ── Step 1: Ingest + Analyze ──────────────────────────────────────────────
    print("\n🤖 Step 1: Submitting ticket for LLM analysis…")
    analysis = req("post", "/ticket", json=ticket)

    plan  = analysis["remediation_plan"]
    llm   = plan["llm_analysis"]
    tick  = plan["ticket"]

    print(f"\n  Issue Type    : {tick['issue_type']}")
    print(f"  Severity      : {tick['severity']}")
    print(f"  LLM Finding   : {llm['issue']}")
    print(f"  Confidence    : {llm['confidence'] * 100:.0f}%")
    print(f"  Action        : {llm['recommended_action']}")
    print(f"  Playbook      : {plan.get('playbook_name','—')}")
    print(f"\n  Commands ({len(plan['final_commands'])}):")
    for cmd in plan["final_commands"]:
        print(f"    $ {cmd}")

    if plan.get("validation_warnings"):
        print(f"\n  ⚠️  Validation warnings:")
        for w in plan["validation_warnings"]:
            print(f"    {w}")

    # ── Step 2: HITL Decision ─────────────────────────────────────────────────
    ticket_id = analysis["ticket_id"]
    if args.approve:
        decision = "approved"
    else:
        print(f"\n{'─'*60}")
        answer = input("  Human decision — approve? [Y/n]: ").strip().lower()
        decision = "approved" if answer in ("", "y", "yes") else "rejected"

    print(f"\n✍️  Step 2: Recording decision → {decision.upper()}")
    decide_resp = req("post", f"/decide/{ticket_id}", json={"decision": decision})
    print(f"  {decide_resp['message']}")

    if decision == "rejected":
        print("\n🚫 Ticket rejected. No commands executed. Done.")
        sys.exit(0)

    # ── Step 3: Execute ────────────────────────────────────────────────────────
    print(f"\n⚙️  Step 3: Executing approved commands…")
    exec_result = req("post", f"/execute/{ticket_id}")

    status = "✅ Success" if exec_result["success"] else "❌ Failed"
    print(f"\n  Execution status: {status}")
    print(f"\n  Output:\n{'─'*40}")
    print(exec_result["output"])
    if exec_result.get("error"):
        print(f"\n  Error: {exec_result['error']}")

    # ── Step 4: Verify record ──────────────────────────────────────────────────
    print(f"\n📦 Step 4: Final incident record")
    record = req("get", f"/ticket/{ticket_id}")
    print(f"  Status     : {record['status']}")
    print(f"  Decision   : {record['human_decision']}")
    print(f"  Updated at : {record['updated_at']}")

    # ── Feedback stats ─────────────────────────────────────────────────────────
    print(f"\n📊 Feedback Loop Stats:")
    stats = req("get", "/feedback/stats")
    print(f"  Total: {stats['total']}  |  Approved: {stats['approved']}  |  Rejected: {stats['rejected']}")
    print(f"  Approval Rate: {stats['approval_rate']*100:.0f}%")

    print(f"\n{'═'*60}")
    print("✅ End-to-end test complete!")
    print(f"{'═'*60}\n")


if __name__ == "__main__":
    main()
