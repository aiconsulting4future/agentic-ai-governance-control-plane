"""Native continuity artifacts; a VALID observation is never commit permission."""
from datetime import datetime
from typing import Literal

from pydantic import field_validator, model_validator

from governance_control_plane.models.action import ActionContract, Identifier, StrictModel
from governance_control_plane.models.authorization import BoundStateRef, ResourceBinding
from governance_control_plane.models.governance import DIMENSIONS, Digest, StateRef, utc_time

ContinuityOutcome = Literal["VALID", "REVALIDATE", "HOLD", "ESCALATE", "REJECT"]
ContinuityDimension = Literal[
    "historical_proof", "action", "execution_context", "capability", "identity",
    "authority_basis", "authority", "evidence", "scope", "policy", "risk", "approval",
    "executor", "resource", "temporal_validity", "replay_state",
]
DIMENSION_ORDER = ("historical_proof", "action", "execution_context", *DIMENSIONS,
                   "temporal_validity", "replay_state")
PRECEDENCE = {"VALID": 0, "ESCALATE": 1, "HOLD": 2, "REVALIDATE": 3, "REJECT": 4}


class ExecutionContext(StrictModel):
    """Internal trusted adapter input, never an HTTP caller-supplied proof."""
    action: ActionContract
    resource: ResourceBinding
    executor_id: Identifier


class ContextRef(StrictModel):
    source: Literal["LOCAL_REGISTRY_SIMULATION", "TRUSTED_INTERNAL_ADAPTER"]
    action_id: Identifier
    action_hash: Digest
    resource: ResourceBinding
    executor_id: Identifier | None


class ObservedStateRef(StateRef):
    """Observed heads may be unusable (stale/future); never promote them to proof."""
    usable: bool
    state_hash: Digest | None


class DimensionResult(StrictModel):
    dimension: ContinuityDimension
    effect: ContinuityOutcome
    checked: bool
    reason_codes: tuple[str, ...]


class MaterialChange(StrictModel):
    dimension: ContinuityDimension
    code: str
    bound_record_id: Identifier | None = None
    current_record_id: Identifier | None = None


class ContinuityResult(StrictModel):
    schema_version: Literal["0.1"]
    continuity_check_id: Identifier
    authorization_id: Identifier
    decision_id: Identifier
    action_id: Identifier
    action_hash: Digest | None
    authorization_hash: Digest | None
    result: ContinuityOutcome
    evaluated_at: datetime
    continuity_policy: Literal["NATIVE-TREASURY-CONTINUITY-v1"]
    historical_integrity_verified: bool
    execution_context: ContextRef | None
    bound_state_refs: tuple[BoundStateRef, ...]
    current_state_refs: tuple[ObservedStateRef, ...]
    dimension_results: tuple[DimensionResult, ...]
    material_changes: tuple[MaterialChange, ...]
    reason_codes: tuple[str, ...]
    requires_commit_revalidation: Literal[True] = True
    valid_until: datetime | None

    @field_validator("evaluated_at", "valid_until")
    @classmethod
    def normalize(cls, value):
        return utc_time(value) if value is not None else None

    @model_validator(mode="after")
    def consistent(self):
        if tuple(d.dimension for d in self.dimension_results) != DIMENSION_ORDER:
            raise ValueError("complete ordered dimension vector required")
        if self.result != max((d.effect for d in self.dimension_results), key=PRECEDENCE.get):
            raise ValueError("continuity result disagrees with dimension precedence")
        if self.result == "VALID":
            if (not self.historical_integrity_verified or self.execution_context is None
                    or self.action_hash is None or self.authorization_hash is None
                    or self.execution_context.executor_id is None
                    or self.valid_until is None or self.valid_until <= self.evaluated_at
                    or self.material_changes
                    or any(not d.checked for d in self.dimension_results)
                    or tuple(r.dimension for r in self.bound_state_refs) != DIMENSIONS
                    or tuple(r.dimension for r in self.current_state_refs) != DIMENSIONS
                    or not all(r.usable and r.state_hash is not None for r in self.current_state_refs)):
                raise ValueError("VALID requires complete current proof")
        elif self.valid_until is not None:
            raise ValueError("non-VALID result cannot have a validity horizon")
        return self
