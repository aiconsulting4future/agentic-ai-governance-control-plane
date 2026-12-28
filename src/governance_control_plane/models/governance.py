"""Typed native treasury governance state and historical decision artifacts."""
from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator, model_validator

from governance_control_plane.models.action import Identifier, StrictModel

PositiveInt = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
Digest = Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
Dimension = Literal["capability", "identity", "authority_basis", "authority", "evidence",
                    "scope", "policy", "risk", "approval", "executor", "resource"]
Effect = Literal["ALLOW", "HOLD", "ESCALATE", "DENY"]
DIMENSIONS: tuple[Dimension, ...] = ("capability", "identity", "authority_basis", "authority",
                                    "evidence", "scope", "policy", "risk", "approval",
                                    "executor", "resource")


def utc_time(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("timezone-aware datetime required")
    return value.astimezone(timezone.utc)


class Capability(StrictModel):
    kind: Literal["capability"] = "capability"
    status: Literal["VALID", "INSUFFICIENT", "DEGRADED", "INVALID"]


class Identity(StrictModel):
    kind: Literal["identity"] = "identity"
    status: Literal["CURRENT", "UNCERTAIN", "EXPIRED", "REVOKED"]
    actor_type: Literal["ai_agent", "human", "service", "workflow", "multi_agent_system", "delegated_executor"]


class AuthorityBasis(StrictModel):
    kind: Literal["authority_basis"] = "authority_basis"
    status: Literal["CURRENT", "WEAKENED", "UNCERTAIN", "ABSENT", "REVOKED"]
    principal_id: Identifier
    basis_id: Identifier


class Authority(StrictModel):
    kind: Literal["authority"] = "authority"
    status: Literal["CURRENT", "WEAKENED", "UNCERTAIN", "ABSENT", "REVOKED"]
    principal_id: Identifier
    basis_id: Identifier


class Evidence(StrictModel):
    kind: Literal["evidence"] = "evidence"
    status: Literal["SUFFICIENT", "STALE", "CONFLICTED", "INCOMPLETE", "INVALID"]
    action_hash: Digest
    invoice_approved: bool
    beneficiary_verified: bool
    payment_unpaid: bool


class Scope(StrictModel):
    kind: Literal["scope"] = "scope"
    status: Literal["IN_SCOPE", "PARTIAL", "OUT_OF_SCOPE", "EXPIRED"]
    principal_id: Identifier
    basis_id: Identifier
    maximum_minor: PositiveInt
    currency: Currency
    beneficiaries: tuple[Identifier, ...]


class Policy(StrictModel):
    kind: Literal["policy"] = "policy"
    status: Literal["SATISFIED", "CONDITIONAL", "VIOLATED", "UNRESOLVED"]
    policy_id: Identifier
    policy_version: PositiveInt
    maximum_minor: PositiveInt
    currency: Currency


class Risk(StrictModel):
    kind: Literal["risk"] = "risk"
    status: Literal["LOW", "MODERATE", "HIGH", "CRITICAL", "UNRESOLVED"]
    action_hash: Digest


class Approval(StrictModel):
    kind: Literal["approval"] = "approval"
    status: Literal["NOT_REQUIRED", "PRESENT", "PENDING", "EXPIRED", "REVOKED"]
    approval_id: Identifier
    action_hash: Digest
    approver_id: Identifier
    basis_id: Identifier
    policy_id: Identifier
    policy_version: PositiveInt
    # The exact observed records supporting the approval, excluding approval itself.
    assumptions: tuple[Identifier, ...]


class Executor(StrictModel):
    kind: Literal["executor"] = "executor"
    status: Literal["ACTIVE", "SUSPENDED", "UNKNOWN"]
    executor_id: Identifier


class ProtectedResource(StrictModel):
    kind: Literal["resource"] = "resource"
    status: Literal["ACTIVE", "FROZEN", "CLOSED", "UNKNOWN"]
    currency: Currency


StateValue = Annotated[Capability | Identity | AuthorityBasis | Authority | Evidence | Scope |
                       Policy | Risk | Approval | Executor | ProtectedResource,
                       Field(discriminator="kind")]


class Subject(StrictModel):
    """A bounded registry lookup key, never a proof of authenticated actor identity."""
    tenant: Identifier
    environment: Identifier
    actor_id: Identifier
    action_type: Identifier
    resource_type: Identifier
    resource_id: Identifier
    action_hash: Digest | None = None


class GovernanceState(StrictModel):
    record_id: Identifier
    snapshot_id: Identifier
    subject: Subject
    value: StateValue
    version: PositiveInt
    effective_at: datetime
    updated_at: datetime
    expires_at: datetime
    source: Identifier
    authoritative: bool

    @field_validator("effective_at", "updated_at", "expires_at")
    @classmethod
    def normalize(cls, value: datetime) -> datetime:
        return utc_time(value)

    @model_validator(mode="after")
    def temporal_order(self):
        if not self.effective_at <= self.updated_at < self.expires_at:
            raise ValueError("effective_at <= updated_at < expires_at required")
        return self


class StateRef(StrictModel):
    dimension: Dimension
    record_id: Identifier
    snapshot_id: Identifier
    version: PositiveInt
    source: Identifier
    authoritative: bool
    updated_at: datetime
    expires_at: datetime


class GateResult(StrictModel):
    dimension: Dimension
    effect: Effect
    reason_codes: tuple[str, ...]


class Decision(StrictModel):
    decision_id: Identifier
    action_id: Identifier
    action_hash: Digest
    decision_effect: Effect
    evaluated_at: datetime
    governance_state_refs: tuple[StateRef, ...]
    policy_id: Identifier | None
    policy_version: PositiveInt | None
    authority_principal_id: Identifier | None
    authority_basis_id: Identifier | None
    executor_id: Identifier | None
    risk_classification: Literal["LOW", "MODERATE", "HIGH", "CRITICAL", "UNRESOLVED"] | None
    approval_id: Identifier | None
    gate_results: tuple[GateResult, ...]
    reason_codes: tuple[str, ...]
    eligible_for_binding: bool
