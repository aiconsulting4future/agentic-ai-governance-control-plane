import json

import pytest
from pydantic import ValidationError

from governance_control_plane.models.action import ActionContract
from governance_control_plane.scenarios.bank_transfer import bank_transfer_action, bank_transfer_payload
from governance_control_plane.security.canonicalization import action_hash, canonical_action


def test_reference_action_validates():
    action = bank_transfer_action()
    assert action.action_id == "ACT-2041"
    assert action.parameters.amount_minor == 25_000_000
    assert action.parameters.currency == "INR"
    assert action.parameters.payment_reference == "INV-8842"


def test_canonical_hash_is_stable():
    data = bank_transfer_payload()
    data["material_fields"].reverse()
    data["requested_at"] = "2026-08-24T13:30:00+05:30"
    reordered = json.loads(json.dumps(data, sort_keys=True))
    assert canonical_action(ActionContract.model_validate(reordered)) == canonical_action(bank_transfer_action())
    assert action_hash(ActionContract.model_validate(reordered)) == action_hash(bank_transfer_action())


@pytest.mark.parametrize("field,value", [
    ("amount_minor", 25_000_001), ("beneficiary_id", "Vendor-XYZ"),
    ("payment_reference", "INV-8843"), ("currency", "USD"),
])
def test_material_parameter_change_changes_hash(field, value):
    data = bank_transfer_payload()
    data["parameters"][field] = value
    assert action_hash(ActionContract.model_validate(data)) != action_hash(bank_transfer_action())


@pytest.mark.parametrize("field,value", [
    ("actor_id", "Treasury-Agent-02"), ("tenant", "Enterprise-B"),
    ("environment", "staging"), ("actor_type", "human"),
])
def test_actor_change_changes_hash(field, value):
    data = bank_transfer_payload()
    data["actor"][field] = value
    assert action_hash(ActionContract.model_validate(data)) != action_hash(bank_transfer_action())


@pytest.mark.parametrize("value", [True, 25000000.0, "25000000", 0, -1, 2**63])
def test_amount_must_be_positive_bounded_integer(value):
    data = bank_transfer_payload()
    data["parameters"]["amount_minor"] = value
    with pytest.raises(ValidationError):
        ActionContract.model_validate(data)


@pytest.mark.parametrize("field", ["resource", "schema_version", "actor", "material_fields"])
def test_required_field_missing(field):
    data = bank_transfer_payload()
    del data[field]
    with pytest.raises(ValidationError):
        ActionContract.model_validate(data)


def test_agent_cannot_remove_material_field():
    data = bank_transfer_payload()
    data["material_fields"].remove("parameters.payment_reference")
    with pytest.raises(ValidationError):
        ActionContract.model_validate(data)


def test_agent_cannot_duplicate_material_fields():
    data = bank_transfer_payload()
    data["material_fields"][-1] = data["material_fields"][0]
    with pytest.raises(ValidationError):
        ActionContract.model_validate(data)


@pytest.mark.parametrize("value", ["2026-08-24T08:00:00", "2026-08-24", 1234,
                                 "2026-08-24T08:00:00.1234567Z"])
def test_ambiguous_time_rejected(value):
    data = bank_transfer_payload()
    data["requested_at"] = value
    with pytest.raises(ValidationError):
        ActionContract.model_validate(data)


@pytest.mark.parametrize("field,value", [("schema_version", "0.2"), ("action_type", "execute")])
def test_unknown_schema_or_action_rejected(field, value):
    data = bank_transfer_payload()
    data[field] = value
    with pytest.raises(ValidationError):
        ActionContract.model_validate(data)


def test_parameter_smuggling_rejected():
    data = bank_transfer_payload()
    data["parameters"]["override_approval"] = True
    with pytest.raises(ValidationError):
        ActionContract.model_validate(data)


def test_display_label_is_not_material():
    data = bank_transfer_payload()
    data["display_label"] = "Illustrative payment"
    assert action_hash(ActionContract.model_validate(data)) == action_hash(bank_transfer_action())


def test_nested_model_is_frozen():
    with pytest.raises(ValidationError):
        bank_transfer_action().parameters.amount_minor = 1


def test_risk_metadata_change_changes_hash():
    data = bank_transfer_payload()
    data["consequence"]["impact"] = "low"
    assert action_hash(ActionContract.model_validate(data)) != action_hash(bank_transfer_action())


def test_canonical_reference_digest_regression():
    assert action_hash(bank_transfer_action()) == "sha256:5fd4689c4e3fc839c693074e826d5a6b29dd7eff040d4377de79647be1ddcf4c"


@pytest.mark.parametrize("value", ["0001-01-01T00:00:00+01:00", "2026-08-24T08:00:00+05:99"])
def test_unrepresentable_or_invalid_utc_time_rejected(value):
    data = bank_transfer_payload()
    data["requested_at"] = value
    with pytest.raises(ValidationError):
        ActionContract.model_validate(data)
