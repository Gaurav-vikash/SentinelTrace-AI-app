from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


class TransactionInput(BaseModel):
    """Single flagged transaction payload (master prompt §2)."""

    transaction_id: str = Field(..., min_length=1)
    user_id: str = Field(..., min_length=1)
    merchant_id: str = Field(..., min_length=1)
    amount: float = Field(..., gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    timestamp: str  # ISO8601
    ip_address: str = Field(..., min_length=1)
    device_id: str = Field(..., min_length=1)
    merchant_country: Optional[str] = None
    channel: str = Field(default="web")

    @field_validator("timestamp")
    @classmethod
    def _ts(cls, v: str) -> str:
        datetime.fromisoformat(v.replace("Z", "+00:00"))
        return v


Verdict = Literal["APPROVE", "BLOCK", "STEP_UP_AUTH"]
RiskTier = Literal["FAST_PATH", "STANDARD_INVESTIGATION", "DEEP_AUDIT"]
DataStatus = Literal["OK", "PARTIAL", "MISSING", "WARN"]
StepStatus = Literal["OK", "MISSING", "ERROR", "SKIPPED", "WARN"]


class EvidenceItem(BaseModel):
    fact: str
    value: object
    source: str            # e.g. "db.transactions", "computed.velocity"
    source_id: Optional[str] = None
    data_status: DataStatus = "OK"
    note: Optional[str] = None


class PolicyEvidence(BaseModel):
    policy_id: str
    title: str
    authority: Literal["GOVERNMENT", "COMPANY"]
    category: str
    citation: str          # file + section, e.g. "data/policies.md#GOV-SANCTION-001"
    matched: bool
    rationale: Optional[str] = None


class AuditStep(BaseModel):
    step: str
    tool: Optional[str] = None
    status: StepStatus
    detail: dict = Field(default_factory=dict)
    latency_ms: float = 0.0


class InvestigationReport(BaseModel):
    transaction_id: str
    verdict: Verdict
    confidence_score: int = Field(ge=0, le=100)
    risk_tier: RiskTier
    data_status: DataStatus = "OK"
    missing_data_flags: list[str] = Field(default_factory=list)
    facts_evidence: list[EvidenceItem] = Field(default_factory=list)
    policy_evidence: list[PolicyEvidence] = Field(default_factory=list)
    conflict_resolution: list[str] = Field(default_factory=list)
    audit_trace: list[AuditStep] = Field(default_factory=list)
    policy_override_applied: bool = False
    recommended_next_action: str = ""
    dispute_eligibility_note: str = ""
    narrative: str = ""
    checks_completed_at_step: list[str] = Field(default_factory=list)
    total_latency_ms: float = 0.0
    llm_mode: str = "deterministic"   # deterministic | anthropic | openai
