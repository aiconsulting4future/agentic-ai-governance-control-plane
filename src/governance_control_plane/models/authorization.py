"""Bound authorization contract, native treasury profile (no execution semantics)."""
from datetime import datetime, timedelta
from typing import Annotated, Literal

from pydantic import StringConstraints, field_validator, model_validator

from governance_control_plane.models.action import Identifier, StrictModel
from governance_control_plane.models.governance import Digest, DIMENSIONS, PositiveInt, StateRef, utc_time

Hex256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class ResourceBinding(StrictModel):
    resource_type: Literal["bank_account"]
    resource_id: Identifier
    tenant: Identifier
    environment: Identifier


class BoundStateRef(StateRef):
    """Content digest in addition to the immutable local registry reference."""
    state_hash: Digest

    @field_validator("updated_at", "expires_at")
    @classmethod
    def normalize(cls, value: datetime) -> datetime:
        return utc_time(value)


class ApprovalBinding(StrictModel):
    approval_id: Identifier
    approver_id: Identifier
    approved_action_hash: Digest
    authority_basis_id: Identifier
    policy_id: Identifier
    policy_version: PositiveInt
    approved_at: datetime
    expires_at: datetime

    @field_validator("approved_at", "expires_at")
    @classmethod
    def normalize(cls, value: datetime) -> datetime:
        return utc_time(value)

    @model_validator(mode="after")
    def valid_window(self):
        if self.approved_at >= self.expires_at:
            raise ValueError("invalid approval window")
        return self


class Usage(StrictModel):
    mode: Literal["single_use"]
    nonce: Hex256


class AuthorizationPayload(StrictModel):
    schema_version: Literal["0.1"]
    authorization_id: Identifier
    decision_id: Identifier
    decision_hash: Digest
    action_id: Identifier
    actor_id: Identifier
    authority_principal_id: Identifier
    authority_basis_id: Identifier
    authorization_issuer_id: Identifier
    executor_id: Identifier
    action_type: Literal["transfer_funds"]
    action_hash: Digest
    resource: ResourceBinding
    governance_state_refs: tuple[BoundStateRef, ...]
    policy_id: Identifier
    policy_version: PositiveInt
    risk_classification: Literal["HIGH"]
    approval: ApprovalBinding
    issued_at: datetime
    expires_at: datetime
    usage: Usage

    @field_validator("issued_at", "expires_at")
    @classmethod
    def normalize(cls, value: datetime) -> datetime:
        return utc_time(value)

    @model_validator(mode="after")
    def validate_binding(self):
        if not timedelta(0) < self.expires_at - self.issued_at <= timedelta(seconds=300):
            raise ValueError("invalid authorization window")
        if tuple(r.dimension for r in self.governance_state_refs) != DIMENSIONS:
            raise ValueError("all ordered governance state dimensions required")
        if len({r.record_id for r in self.governance_state_refs}) != len(DIMENSIONS):
            raise ValueError("duplicate governance record")
        if not all(r.authoritative and utc_time(r.updated_at) <= self.issued_at
                   and self.expires_at <= utc_time(r.expires_at)
                   for r in self.governance_state_refs):
            raise ValueError("invalid bound state references")
        a = self.approval
        if (a.approved_action_hash != self.action_hash or a.approver_id != self.authority_principal_id
                or a.authority_basis_id != self.authority_basis_id
                or (a.policy_id, a.policy_version) != (self.policy_id, self.policy_version)
                or not a.approved_at <= self.issued_at < self.expires_at <= a.expires_at):
            raise ValueError("approval does not bind to authorization")
        return self


class Integrity(StrictModel):
    algorithm: Literal["HMAC-SHA256"]
    key_id: Identifier
    signature: Hex256


class ExecutionAuthorization(AuthorizationPayload):
    integrity: Integrity
