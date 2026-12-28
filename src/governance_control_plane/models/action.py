"""Action Contract v0.1, restricted to the first treasury profile.

Structural validation is not identity verification, admissibility or authority.
"""
from datetime import datetime, timezone
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

Identifier = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=128,
                                               pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")]
Text = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=256)]

# Schema-owned materiality, from Action Contract section 21.
BANK_MATERIAL_FIELDS = (
    "actor.actor_id", "actor.tenant", "actor.environment", "action_type",
    "resource.resource_type", "resource.resource_id", "parameters.beneficiary_id",
    "parameters.amount_minor", "parameters.currency", "parameters.payment_reference",
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Actor(StrictModel):
    actor_id: Identifier
    actor_type: Literal["ai_agent", "human", "service", "workflow", "multi_agent_system", "delegated_executor"]
    tenant: Identifier
    environment: Literal["development", "test", "staging", "production"]


class Resource(StrictModel):
    resource_type: Literal["bank_account"]
    resource_id: Identifier


class TransferParameters(StrictModel):
    beneficiary_id: Identifier
    amount_minor: Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
    currency: Annotated[str, StringConstraints(strict=True, pattern=r"^[A-Z]{3}$")]
    payment_reference: Identifier


class Consequence(StrictModel):
    class_: Literal["financial"] = Field(alias="class")
    impact: Literal["low", "medium", "high"] | None = None
    reversibility: Literal["low", "medium", "high"]
    persistence: Literal["low", "medium", "high"]


class ActionContract(StrictModel):
    schema_version: Literal["0.1"]
    action_id: Identifier
    actor: Actor
    domain: Literal["treasury"] = "treasury"
    action_type: Literal["transfer_funds"]
    resource: Resource
    parameters: TransferParameters
    consequence: Consequence
    requested_at: datetime
    material_fields: tuple[str, ...]
    display_label: Text | None = None

    @field_validator("requested_at", mode="before")
    @classmethod
    def normalize_time(cls, value: object) -> datetime:
        if isinstance(value, str):
            # Reject date-only, numeric, and timezone-naive representations.
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])", value):
                raise ValueError("requested_at requires an ISO 8601 timestamp")
            try:
                value = datetime.fromisoformat(value)
            except ValueError as exc:
                raise ValueError("invalid requested_at timestamp") from exc
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise ValueError("requested_at must include a timezone")
        try:
            return value.astimezone(timezone.utc)
        except (OverflowError, ValueError) as exc:
            raise ValueError("requested_at is outside the supported UTC range") from exc

    @field_validator("material_fields", mode="before")
    @classmethod
    def validate_materiality(cls, value: object) -> tuple[str, ...]:
        if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) for v in value):
            raise ValueError("material_fields must be a list of field names")
        if len(value) != len(BANK_MATERIAL_FIELDS) or set(value) != set(BANK_MATERIAL_FIELDS):
            raise ValueError("material_fields must match the treasury profile schema")
        return BANK_MATERIAL_FIELDS
