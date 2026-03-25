from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime
from enum import Enum


class Priority(str, Enum):
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"
    P4 = "P4"


class IssueType(str, Enum):
    DISK_FULL = "disk_full"
    CPU_SPIKE = "cpu_spike"
    SERVICE_DOWN = "service_down"
    MEMORY_HIGH = "memory_high"
    NETWORK_UNREACHABLE = "network_unreachable"
    UNKNOWN = "unknown"


class TicketPayload(BaseModel):
    ticket_id: str
    short_description: str
    description: str
    priority: str = "P3"
    service: str = "unknown"
    affected_host: Optional[str] = None
    timestamp: Optional[str] = None


class NormalizedTicket(BaseModel):
    ticket_id: str
    short_description: str
    description: str
    priority: str
    service: str
    affected_host: str
    timestamp: str
    issue_type: IssueType
    severity: str  # "critical", "high", "medium", "low"
    extracted_signals: dict


class LLMAnalysis(BaseModel):
    issue: str
    confidence: float = Field(ge=0.0, le=1.0)
    recommended_action: str
    commands: List[str]
    reasoning: Optional[str] = None
    sop_key: Optional[str] = None


class RemediationPlan(BaseModel):
    ticket: NormalizedTicket
    llm_analysis: LLMAnalysis
    sop_commands: List[str]
    final_commands: List[str]  # merged + validated
    playbook_name: Optional[str] = None
    validation_warnings: List[str] = []


class HumanDecision(str, Enum):
    APPROVED = "approved"
    REJECTED = "rejected"


class ExecutionResult(BaseModel):
    success: bool
    output: str
    error: Optional[str] = None
    executed_commands: List[str] = []
    timestamp: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


class IncidentRecord(BaseModel):
    ticket_id: str
    ticket: dict
    llm_analysis: dict
    remediation_plan: dict
    human_decision: Optional[str] = None
    execution_result: Optional[dict] = None
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())
    updated_at: Optional[str] = None


class AnalyzeResponse(BaseModel):
    ticket_id: str
    normalized_ticket: NormalizedTicket
    remediation_plan: RemediationPlan
    status: str = "pending_approval"
