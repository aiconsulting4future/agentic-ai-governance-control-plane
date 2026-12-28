"""Canonical illustrative ACT-2041 proposal from Action Contract section 21."""
from governance_control_plane.models.action import ActionContract, BANK_MATERIAL_FIELDS


def bank_transfer_payload() -> dict:
    return {
        "schema_version": "0.1",
        "action_id": "ACT-2041",
        "actor": {"actor_id": "Treasury-Agent-01", "actor_type": "ai_agent",
                  "tenant": "Enterprise-A", "environment": "production"},
        "domain": "treasury",
        "action_type": "transfer_funds",
        "resource": {"resource_type": "bank_account", "resource_id": "Corporate-Account-01"},
        "parameters": {"beneficiary_id": "Vendor-ABC", "amount_minor": 25000000,
                       "currency": "INR", "payment_reference": "INV-8842"},
        "consequence": {"class": "financial", "impact": "high", "reversibility": "low", "persistence": "high"},
        "requested_at": "2026-08-24T08:00:00Z",
        "material_fields": list(BANK_MATERIAL_FIELDS),
    }


def bank_transfer_action() -> ActionContract:
    return ActionContract.model_validate(bank_transfer_payload())


if __name__ == "__main__":
    import json
    print(json.dumps(bank_transfer_payload(), indent=2))
