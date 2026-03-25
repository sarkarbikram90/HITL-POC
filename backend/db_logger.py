"""
Logger + Feedback Store — SQLite-backed audit trail and feedback loop.

Tables:
  incidents  — full lifecycle record per ticket
  feedback   — approved/rejected decisions for ML training
"""
import sqlite3
import json
import logging
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

DB_PATH = Path(__file__).parent.parent / "logs" / "incidents.db"


def _get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Create tables if they don't exist."""
    with _get_conn() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS incidents (
                ticket_id         TEXT PRIMARY KEY,
                ticket_payload    TEXT NOT NULL,
                normalized_ticket TEXT NOT NULL,
                llm_analysis      TEXT NOT NULL,
                remediation_plan  TEXT NOT NULL,
                human_decision    TEXT,
                execution_result  TEXT,
                status            TEXT DEFAULT 'pending_approval',
                created_at        TEXT NOT NULL,
                updated_at        TEXT
            );

            CREATE TABLE IF NOT EXISTS feedback (
                id                INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_id         TEXT NOT NULL,
                issue_type        TEXT,
                service           TEXT,
                llm_confidence    REAL,
                decision          TEXT NOT NULL,
                commands_executed TEXT,
                execution_success INTEGER,
                created_at        TEXT NOT NULL
            );
        """)
    logger.info("Database initialized at %s", DB_PATH)


def save_incident(
    ticket_id: str,
    ticket_payload: dict,
    normalized_ticket: dict,
    llm_analysis: dict,
    remediation_plan: dict,
) -> None:
    now = datetime.utcnow().isoformat()
    with _get_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO incidents
                (ticket_id, ticket_payload, normalized_ticket, llm_analysis,
                 remediation_plan, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'pending_approval', ?, ?)
            """,
            (
                ticket_id,
                json.dumps(ticket_payload),
                json.dumps(normalized_ticket),
                json.dumps(llm_analysis),
                json.dumps(remediation_plan),
                now, now,
            ),
        )
    logger.info("Incident saved: %s", ticket_id)


def update_decision(ticket_id: str, decision: str) -> None:
    now = datetime.utcnow().isoformat()
    with _get_conn() as conn:
        conn.execute(
            "UPDATE incidents SET human_decision=?, status=?, updated_at=? WHERE ticket_id=?",
            (decision, decision, now, ticket_id),
        )
    logger.info("Decision recorded: %s → %s", ticket_id, decision)


def update_execution(ticket_id: str, execution_result: dict) -> None:
    now = datetime.utcnow().isoformat()
    status = "executed" if execution_result.get("success") else "execution_failed"
    with _get_conn() as conn:
        conn.execute(
            "UPDATE incidents SET execution_result=?, status=?, updated_at=? WHERE ticket_id=?",
            (json.dumps(execution_result), status, now, ticket_id),
        )
    logger.info("Execution result saved: %s (success=%s)", ticket_id, execution_result.get("success"))


def save_feedback(
    ticket_id: str,
    issue_type: str,
    service: str,
    llm_confidence: float,
    decision: str,
    commands_executed: list,
    execution_success: bool | None,
) -> None:
    now = datetime.utcnow().isoformat()
    with _get_conn() as conn:
        conn.execute(
            """
            INSERT INTO feedback
                (ticket_id, issue_type, service, llm_confidence, decision,
                 commands_executed, execution_success, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ticket_id, issue_type, service, llm_confidence, decision,
                json.dumps(commands_executed),
                1 if execution_success else 0 if execution_success is False else None,
                now,
            ),
        )
    logger.info("Feedback stored: %s decision=%s", ticket_id, decision)


def get_incident(ticket_id: str) -> dict | None:
    with _get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM incidents WHERE ticket_id=?", (ticket_id,)
        ).fetchone()
    if not row:
        return None
    return {
        "ticket_id":         row["ticket_id"],
        "ticket_payload":    json.loads(row["ticket_payload"]),
        "normalized_ticket": json.loads(row["normalized_ticket"]),
        "llm_analysis":      json.loads(row["llm_analysis"]),
        "remediation_plan":  json.loads(row["remediation_plan"]),
        "human_decision":    row["human_decision"],
        "execution_result":  json.loads(row["execution_result"]) if row["execution_result"] else None,
        "status":            row["status"],
        "created_at":        row["created_at"],
        "updated_at":        row["updated_at"],
    }


def list_incidents(limit: int = 50) -> list[dict]:
    with _get_conn() as conn:
        rows = conn.execute(
            """SELECT ticket_id, status, created_at, updated_at,
                      json_extract(ticket_payload, '$.priority') as priority,
                      json_extract(ticket_payload, '$.service') as service,
                      json_extract(ticket_payload, '$.short_description') as short_description,
                      json_extract(llm_analysis, '$.confidence') as confidence
               FROM incidents ORDER BY created_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_feedback_stats() -> dict:
    with _get_conn() as conn:
        total      = conn.execute("SELECT COUNT(*) FROM feedback").fetchone()[0]
        approved   = conn.execute("SELECT COUNT(*) FROM feedback WHERE decision='approved'").fetchone()[0]
        rejected   = conn.execute("SELECT COUNT(*) FROM feedback WHERE decision='rejected'").fetchone()[0]
        avg_conf   = conn.execute("SELECT AVG(llm_confidence) FROM feedback WHERE decision='approved'").fetchone()[0]
        by_type    = conn.execute(
            "SELECT issue_type, COUNT(*) as cnt, AVG(llm_confidence) as avg_conf FROM feedback GROUP BY issue_type"
        ).fetchall()
    return {
        "total": total,
        "approved": approved,
        "rejected": rejected,
        "approval_rate": round(approved / total, 2) if total else 0,
        "avg_confidence_on_approved": round(avg_conf or 0, 3),
        "by_issue_type": [dict(r) for r in by_type],
    }
