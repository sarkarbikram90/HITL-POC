"""
AI-L1 Auto-Remediation — FastAPI Backend
=========================================
Endpoints:
  POST /ticket          — ingest ticket, run LLM analysis, return plan
  GET  /ticket/{id}     — fetch a stored incident
  GET  /tickets         — list recent incidents
  POST /decide/{id}     — human HITL decision (approve/reject)
  POST /execute/{id}    — run approved commands
  GET  /feedback/stats  — feedback loop stats
  GET  /health          — liveness check
"""
import hmac
import logging
import os
import sys
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# Local modules
import db_logger
from models import (
    TicketPayload,
    RemediationPlan,
    AnalyzeResponse,
    HumanDecision,
)
from preprocessor import normalize
from llm_client  import analyze_ticket
from sop_mapper  import map_to_playbook
from validator   import validate_commands
from executor    import execute_commands

# ── Logging setup ─────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("logs/app.log"),
    ],
)
logger = logging.getLogger(__name__)


# ── App lifecycle ─────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    import pathlib
    pathlib.Path("logs").mkdir(exist_ok=True)
    db_logger.init_db()
    logger.info("AI-L1 Remediation API started")
    yield
    logger.info("API shutting down")


app = FastAPI(
    title="AI-L1 Auto-Remediation API",
    version="1.0.0",
    description="Automated incident triage, LLM analysis, and HITL execution",
    lifespan=lifespan,
)

_allowed_origins = [
    o.strip()
    for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:8501,http://127.0.0.1:8501").split(",")
    if o.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key"],
)


def verify_api_key(
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
    authorization: Optional[str] = Header(default=None, alias="Authorization"),
) -> None:
    """Require HITL_API_KEY when configured (or fail closed in production)."""
    expected = os.getenv("HITL_API_KEY", "").strip()
    env = os.getenv("HITL_ENV", "development").strip().lower()
    if not expected:
        if env in ("production", "prod", "staging"):
            raise HTTPException(status_code=503, detail="HITL_API_KEY must be configured in production")
        return

    provided = x_api_key
    if not provided and authorization and authorization.startswith("Bearer "):
        provided = authorization[len("Bearer "):].strip()

    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


# ── Request/Response models ───────────────────────────────────────────────────
class DecisionRequest(BaseModel):
    decision: HumanDecision
    operator_notes: Optional[str] = None


# ── Endpoints ─────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return {"status": "ok", "service": "ai-l1-remediation"}


@app.post("/ticket", response_model=AnalyzeResponse, status_code=201, dependencies=[Depends(verify_api_key)])
def ingest_ticket(payload: TicketPayload):
    """
    Full pipeline:
      Raw ticket → Normalize → LLM analysis → SOP mapping → Validate commands → Persist
    """
    logger.info("Received ticket: %s", payload.ticket_id)

    # 1. Pre-process
    normalized = normalize(payload)
    logger.info("Normalized: issue_type=%s severity=%s", normalized.issue_type, normalized.severity)

    # 2. LLM analysis
    llm_analysis = analyze_ticket(normalized)
    logger.info(
        "LLM analysis: issue=%s confidence=%.2f sop_key=%s",
        llm_analysis.issue, llm_analysis.confidence, llm_analysis.sop_key,
    )

    # 3. SOP mapping + command merge
    sop_commands, merged_commands, playbook_name = map_to_playbook(normalized, llm_analysis)

    # 4. Validate commands
    final_commands, warnings = validate_commands(merged_commands)

    # 5. Build remediation plan
    plan = RemediationPlan(
        ticket             = normalized,
        llm_analysis       = llm_analysis,
        sop_commands       = sop_commands,
        final_commands     = final_commands,
        playbook_name      = playbook_name,
        validation_warnings= warnings,
    )

    # 6. Persist
    db_logger.save_incident(
        ticket_id        = payload.ticket_id,
        ticket_payload   = payload.model_dump(),
        normalized_ticket= normalized.model_dump(),
        llm_analysis     = llm_analysis.model_dump(),
        remediation_plan = plan.model_dump(),
    )

    logger.info(
        "Ticket %s processed — %d commands ready, %d warnings",
        payload.ticket_id, len(final_commands), len(warnings),
    )

    return AnalyzeResponse(
        ticket_id         = payload.ticket_id,
        normalized_ticket = normalized,
        remediation_plan  = plan,
        status            = "pending_approval",
    )


@app.get("/ticket/{ticket_id}")
def get_ticket(ticket_id: str):
    """Fetch a stored incident record."""
    record = db_logger.get_incident(ticket_id)
    if not record:
        raise HTTPException(status_code=404, detail=f"Ticket {ticket_id} not found")
    return record


@app.get("/tickets")
def list_tickets(limit: int = 20):
    """List recent incidents (summary view)."""
    return db_logger.list_incidents(limit=limit)


@app.post("/decide/{ticket_id}", dependencies=[Depends(verify_api_key)])
def record_decision(ticket_id: str, body: DecisionRequest):
    """Record human HITL approval or rejection."""
    record = db_logger.get_incident(ticket_id)
    if not record:
        raise HTTPException(status_code=404, detail=f"Ticket {ticket_id} not found")

    if record["status"] not in ("pending_approval",):
        raise HTTPException(
            status_code=409,
            detail=f"Ticket already in state '{record['status']}'; cannot re-decide",
        )

    db_logger.update_decision(ticket_id, body.decision.value)

    # Store feedback for learning loop
    plan = record["remediation_plan"]
    db_logger.save_feedback(
        ticket_id         = ticket_id,
        issue_type        = record["normalized_ticket"]["issue_type"],
        service           = record["normalized_ticket"]["service"],
        llm_confidence    = record["llm_analysis"]["confidence"],
        decision          = body.decision.value,
        commands_executed = plan.get("final_commands", []),
        execution_success = None,  # not yet executed
    )

    logger.info("Decision recorded: %s → %s", ticket_id, body.decision.value)
    return {
        "ticket_id": ticket_id,
        "decision":  body.decision.value,
        "message":   f"Decision '{body.decision.value}' recorded. "
                     + ("Use POST /execute/{id} to run commands." if body.decision == HumanDecision.APPROVED else "Incident closed."),
    }


@app.post("/execute/{ticket_id}", dependencies=[Depends(verify_api_key)])
def execute_ticket(ticket_id: str):
    """Execute approved commands on the target host."""
    record = db_logger.get_incident(ticket_id)
    if not record:
        raise HTTPException(status_code=404, detail=f"Ticket {ticket_id} not found")

    if record["human_decision"] != "approved":
        raise HTTPException(
            status_code=403,
            detail=f"Cannot execute — ticket is not approved (status: {record['status']})",
        )

    plan          = record["remediation_plan"]
    commands      = plan.get("final_commands", [])
    affected_host = record["normalized_ticket"]["affected_host"]

    if not commands:
        raise HTTPException(status_code=400, detail="No commands to execute")

    logger.info("Executing %d commands on %s for ticket %s", len(commands), affected_host, ticket_id)
    result = execute_commands(commands, affected_host)

    # Persist execution result
    db_logger.update_execution(ticket_id, result.model_dump())

    # Update feedback with execution outcome
    db_logger.save_feedback(
        ticket_id         = ticket_id,
        issue_type        = record["normalized_ticket"]["issue_type"],
        service           = record["normalized_ticket"]["service"],
        llm_confidence    = record["llm_analysis"]["confidence"],
        decision          = "executed",
        commands_executed = result.executed_commands,
        execution_success = result.success,
    )

    logger.info(
        "Execution complete: ticket=%s success=%s commands=%d",
        ticket_id, result.success, len(result.executed_commands),
    )
    return result


@app.get("/feedback/stats")
def feedback_stats():
    """Aggregate feedback statistics for model improvement tracking."""
    return db_logger.get_feedback_stats()
