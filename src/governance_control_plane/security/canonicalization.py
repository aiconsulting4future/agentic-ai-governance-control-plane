"""Deterministic serialization for the restricted native action schema."""
import hashlib
import json

from governance_control_plane.models.action import ActionContract


def canonical_json(value: object) -> str:
    # Exact strings; no lossy case folding or Unicode normalization. All
    # execution identifiers in this profile are restricted to ASCII.
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def action_payload(action: ActionContract) -> dict:
    payload = action.model_dump(mode="json", by_alias=True)
    payload["requested_at"] = action.requested_at.isoformat(timespec="microseconds").replace("+00:00", "Z")
    return payload


def canonical_action(action: ActionContract) -> str:
    # Conservatively bind all validated fields except presentation metadata.
    payload = action_payload(action)
    payload.pop("display_label")
    return canonical_json(payload)


def action_hash(action: ActionContract) -> str:
    return "sha256:" + hashlib.sha256(canonical_action(action).encode("utf-8")).hexdigest()
