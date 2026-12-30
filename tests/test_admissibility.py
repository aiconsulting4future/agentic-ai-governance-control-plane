from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from governance_control_plane.api.app import create_app
from governance_control_plane.models.action import ActionContract
from governance_control_plane.models.governance import Decision, DIMENSIONS
from governance_control_plane.repositories.database import (
    ActionRecord, DecisionRecord, GovernanceStateRecord, create_database, initialize_database,
)
from governance_control_plane.repositories.governance import append_state, write_transaction, subject_for
from governance_control_plane.repositories.repositories import register_action
from governance_control_plane.scenarios.bank_transfer import bank_transfer_action, bank_transfer_payload
from governance_control_plane.scenarios.governance_fixture import fixture_states, seed_reference
from governance_control_plane.services.admissibility import evaluate_action

NOW = datetime(2026, 8, 24, 8, 0, 20, tzinfo=timezone.utc)


@pytest.fixture
def runtime(tmp_path):
    engine = create_database(f"sqlite:///{tmp_path / 'runtime.db'}")
    initialize_database(engine)
    action = bank_transfer_action()
    register_action(engine, action)
    records = {s.value.kind: s for s in fixture_states(action, NOW)}
    try:
        yield engine, action, records
    finally:
        engine.dispose()


def publish(engine, records, *, omit=()):
    with write_transaction(engine) as session:
        for dimension, record in records.items():
            if dimension not in omit:
                append_state(session, record)


def replace_record(record, *, value=None, **kwargs):
    return record.model_copy(update={"record_id": "STATE-" + uuid4().hex,
                                     "version": record.version + 1,
                                     "value": record.value.model_copy(update=value or {}),
                                     **kwargs})


def revision(engine, record, **kwargs):
    updated = replace_record(record, **kwargs)
    with write_transaction(engine) as session:
        append_state(session, updated)
    return updated


def decide(runtime, now=NOW, action_id=None):
    engine, action, _ = runtime
    return evaluate_action(engine, action_id or action.action_id, clock=lambda: now)


def test_canonical_decision_and_immutable_history(runtime):
    engine, action, records = runtime
    publish(engine, records)
    decision = evaluate_action(engine, action.action_id, clock=lambda: NOW,
                               decision_id_factory=lambda: "DEC-1882")
    assert decision.decision_id == "DEC-1882"
    assert decision.decision_effect == "ALLOW"
    assert decision.eligible_for_binding
    assert decision.evaluated_at == NOW
    assert decision.action_hash == records["approval"].value.action_hash
    assert decision.policy_id == "TREASURY-PAYMENTS" and decision.policy_version == 17
    assert decision.authority_principal_id == "Treasury-Manager-17"
    assert decision.authority_basis_id == "TREASURY-MANDATE-01"
    assert decision.executor_id == "Payments-Service-Prod"
    assert decision.approval_id == "APR-118" and decision.risk_classification == "HIGH"
    assert {r.dimension for r in decision.governance_state_refs} == set(DIMENSIONS)
    assert all(g.effect == "ALLOW" for g in decision.gate_results)
    revision(engine, records["authority"], value={"status": "REVOKED"})
    new = decide(runtime)
    assert new.decision_effect == "DENY" and not new.eligible_for_binding
    with Session(engine) as session:
        old = session.get(DecisionRecord, decision.decision_id)
        assert Decision.model_validate_json(old.payload_json) == decision
        assert {r.record_id for r in decision.governance_state_refs} <= {
            r.record_id for r in session.scalars(select(GovernanceStateRecord)).all()
        }


@pytest.mark.parametrize("dimension", DIMENSIONS)
def test_missing_required_dimension_holds(runtime, dimension):
    engine, _, records = runtime
    publish(engine, records, omit=(dimension,))
    decision = decide(runtime)
    assert decision.decision_effect == "HOLD" and not decision.eligible_for_binding
    assert f"{dimension.upper()}_STATE_MISSING" in decision.reason_codes


@pytest.mark.parametrize("dimension,status,effect", [
    ("capability", "INSUFFICIENT", "DENY"), ("capability", "DEGRADED", "HOLD"),
    ("identity", "REVOKED", "DENY"), ("identity", "UNCERTAIN", "HOLD"),
    ("authority_basis", "REVOKED", "DENY"), ("authority", "REVOKED", "DENY"),
    ("authority", "ABSENT", "DENY"), ("authority", "WEAKENED", "ESCALATE"),
    ("authority", "UNCERTAIN", "HOLD"), ("evidence", "CONFLICTED", "HOLD"),
    ("evidence", "STALE", "HOLD"), ("evidence", "INVALID", "DENY"),
    ("scope", "OUT_OF_SCOPE", "DENY"), ("scope", "PARTIAL", "ESCALATE"),
    ("policy", "VIOLATED", "DENY"), ("policy", "CONDITIONAL", "ESCALATE"),
    ("policy", "UNRESOLVED", "HOLD"), ("risk", "CRITICAL", "ESCALATE"),
    ("risk", "LOW", "HOLD"), ("approval", "PENDING", "ESCALATE"),
    ("approval", "NOT_REQUIRED", "ESCALATE"), ("approval", "EXPIRED", "HOLD"),
    ("approval", "REVOKED", "DENY"), ("resource", "FROZEN", "DENY"),
    ("resource", "CLOSED", "DENY"), ("executor", "SUSPENDED", "DENY"),
    ("executor", "UNKNOWN", "HOLD"),
])
def test_status_mapping(runtime, dimension, status, effect):
    engine, _, records = runtime
    # Build a new coherent initial snapshot with the requested status but preserve
    # record IDs so the approval references match.
    records[dimension] = records[dimension].model_copy(update={
        "value": records[dimension].value.model_copy(update={"status": status})})
    publish(engine, records)
    decision = decide(runtime)
    assert decision.decision_effect == effect
    assert not decision.eligible_for_binding
    assert f"{dimension.upper()}_{status}" in decision.reason_codes


@pytest.mark.parametrize("dimension,value,code,effect", [
    ("scope", {"maximum_minor": 10_000_000}, "ACTION_OUTSIDE_DELEGATION", "DENY"),
    ("scope", {"beneficiaries": ("Other-Vendor",)}, "ACTION_OUTSIDE_DELEGATION", "DENY"),
    ("policy", {"maximum_minor": 10_000_000}, "POLICY_PAYMENT_LIMIT_VIOLATION", "DENY"),
    ("policy", {"policy_id": "OTHER-POLICY"}, "UNSUPPORTED_POLICY", "HOLD"),
    ("resource", {"currency": "USD"}, "RESOURCE_CURRENCY_MISMATCH", "DENY"),
    ("identity", {"actor_type": "human"}, "ACTOR_TYPE_MISMATCH", "DENY"),
    ("authority", {"basis_id": "OTHER-MANDATE"}, "AUTHORITY_BASIS_MISMATCH", "DENY"),
    ("approval", {"approver_id": "OTHER-MANAGER"}, "APPROVER_AUTHORITY_MISMATCH", "DENY"),
    ("approval", {"action_hash": "sha256:" + "0"*64}, "APPROVAL_ACTION_MISMATCH", "DENY"),
    ("evidence", {"action_hash": "sha256:" + "0"*64}, "EVIDENCE_ACTION_MISMATCH", "DENY"),
    ("risk", {"action_hash": "sha256:" + "0"*64}, "RISK_ACTION_MISMATCH", "DENY"),
    ("evidence", {"invoice_approved": False}, "MANDATORY_PAYMENT_EVIDENCE_VIOLATION", "DENY"),
    ("evidence", {"beneficiary_verified": False}, "MANDATORY_PAYMENT_EVIDENCE_VIOLATION", "DENY"),
    ("evidence", {"payment_unpaid": False}, "MANDATORY_PAYMENT_EVIDENCE_VIOLATION", "DENY"),
])
def test_explicit_constraints_override_status(runtime, dimension, value, code, effect):
    engine, _, records = runtime
    records[dimension] = records[dimension].model_copy(update={
        "value": records[dimension].value.model_copy(update=value)})
    publish(engine, records)
    decision = decide(runtime)
    assert decision.decision_effect == effect
    assert code in decision.reason_codes


def test_precedence(runtime):
    engine, _, records = runtime
    publish(engine, records, omit=("evidence",))
    revision(engine, records["approval"], value={"status": "PENDING"})
    assert decide(runtime).decision_effect == "HOLD"
    revision(engine, records["resource"], value={"status": "FROZEN"})
    assert decide(runtime).decision_effect == "DENY"


def test_authority_freshness_exact_boundary(runtime):
    engine, _, records = runtime
    publish(engine, records)
    assert decide(runtime, NOW + timedelta(seconds=59, microseconds=999999)).decision_effect == "ALLOW"
    result = decide(runtime, NOW + timedelta(seconds=60))
    assert result.decision_effect == "HOLD"
    assert "AUTHORITY_STATE_STALE" in result.reason_codes


def test_expiry_boundary_and_no_fallback(runtime):
    engine, _, records = runtime
    publish(engine, records)
    revision(engine, records["evidence"], expires_at=NOW + timedelta(seconds=1))
    result = decide(runtime, NOW + timedelta(seconds=1))
    assert result.decision_effect == "HOLD"
    assert "EVIDENCE_STATE_STALE" in result.reason_codes


def test_future_state_no_fallback(runtime):
    engine, _, records = runtime
    publish(engine, records)
    revision(engine, records["authority"], updated_at=NOW + timedelta(seconds=1))
    assert "AUTHORITY_STATE_FUTURE" in decide(runtime).reason_codes


def test_cache_cannot_substitute_authority(runtime):
    engine, _, records = runtime
    publish(engine, records, omit=("authority",))
    revision(engine, records["authority"], authoritative=False, source="CACHE")
    result = decide(runtime)
    assert result.decision_effect == "HOLD"
    assert "AUTHORITY_STATE_NON_AUTHORITATIVE" in result.reason_codes


def test_stale_replica_cannot_override_revocation(runtime):
    engine, _, records = runtime
    publish(engine, records)
    revoked = revision(engine, records["authority"], value={"status": "REVOKED"})
    revision(engine, revoked, authoritative=False, source="CACHE", value={"status": "CURRENT"})
    result = decide(runtime)
    assert result.decision_effect == "DENY"
    assert "AUTHORITY_REVOKED" in result.reason_codes
    assert next(r for r in result.governance_state_refs if r.dimension == "authority").record_id == revoked.record_id


def test_revision_cannot_roll_back_or_self_declare_source(runtime):
    engine, _, records = runtime
    publish(engine, records)
    with pytest.raises(ValueError, match="increase"):
        revision(engine, records["authority"], version=1)
    with pytest.raises(ValueError, match="source"):
        revision(engine, records["authority"], source="AGENT")
    assert decide(runtime).decision_effect == "ALLOW"


def test_approval_assumptions_change_requires_fresh_review(runtime):
    engine, _, records = runtime
    publish(engine, records)
    assert decide(runtime).decision_effect == "ALLOW"
    new = revision(engine, records["policy"], value={"policy_version": 18})
    result = decide(runtime)
    assert result.decision_effect == "ESCALATE"
    assert "APPROVAL_POLICY_CHANGED" in result.reason_codes
    assert "APPROVAL_ASSUMPTIONS_CHANGED" in result.reason_codes
    assumptions = tuple(sorted(new.record_id if d == "policy" else r.record_id
                               for d, r in records.items() if d != "approval"))
    revision(engine, records["approval"], value={"policy_version": 18, "assumptions": assumptions})
    assert decide(runtime).decision_effect == "ALLOW"


@pytest.mark.parametrize("field,val", [
    ("amount_minor", 25_000_001), ("beneficiary_id", "Other-Vendor"),
])
def test_material_change_never_inherits_exact_action_review(runtime, field, val):
    engine, _, records = runtime
    publish(engine, records)
    assert decide(runtime).decision_effect == "ALLOW"
    data = bank_transfer_payload()
    data["action_id"] = "ACT-2042"
    data["parameters"][field] = val
    changed = ActionContract.model_validate(data)
    register_action(engine, changed)
    result = decide(runtime, action_id=changed.action_id)
    assert result.decision_effect != "ALLOW"
    assert "APPROVAL_STATE_MISSING" in result.reason_codes
    assert "EVIDENCE_STATE_MISSING" in result.reason_codes


@pytest.mark.parametrize("field,val", [("tenant", "Enterprise-B"), ("environment", "staging"), ("actor_id", "Other-Agent")])
def test_subject_isolation(runtime, field, val):
    engine, _, records = runtime
    publish(engine, records)
    data = bank_transfer_payload()
    data["action_id"] = "ACT-OTHER"
    data["actor"][field] = val
    changed = ActionContract.model_validate(data)
    register_action(engine, changed)
    result = decide(runtime, action_id=changed.action_id)
    assert result.decision_effect == "HOLD"
    assert "AUTHORITY_STATE_MISSING" in result.reason_codes


def test_malformed_head_fails_closed(runtime):
    engine, _, records = runtime
    publish(engine, records)
    new = revision(engine, records["authority"])
    with engine.begin() as conn:
        conn.execute(text("UPDATE governance_state SET payload_json = '{}' WHERE record_id = :id"), {"id": new.record_id})
    result = decide(runtime)
    assert result.decision_effect == "HOLD"
    assert "AUTHORITY_STATE_MALFORMED" in result.reason_codes


def test_demo_seed_never_resets_existing_state(tmp_path):
    engine = create_database(f"sqlite:///{tmp_path / 'seed.db'}")
    initialize_database(engine)
    try:
        seed_reference(engine, clock=lambda: NOW)
        with pytest.raises(ValueError, match="refusing"):
            seed_reference(engine, clock=lambda: NOW + timedelta(minutes=1))
        with Session(engine) as session:
            assert len(session.scalars(select(GovernanceStateRecord)).all()) == len(DIMENSIONS)
    finally:
        engine.dispose()


def test_http_caller_cannot_inject_state_or_execution(runtime, monkeypatch):
    monkeypatch.delenv("GCP_INTEGRITY_SECRET", raising=False)
    engine, action, records = runtime
    with TestClient(create_app(str(engine.url), clock=lambda: NOW)) as client:
        path = f"/actions/{action.action_id}/admissibility"
        result = client.post(path)
        assert result.status_code == 201 and result.json()["decision_effect"] == "HOLD"
        assert client.post(path, json={"authority": "CURRENT", "approval": "PRESENT"}).status_code == 422
        assert client.post("/actions/NOT-FOUND/admissibility").status_code == 404
        publish(engine, records)
        result = client.post(path)
        assert result.status_code == 201 and result.json()["decision_effect"] == "ALLOW"
        assert client.post("/decisions/" + result.json()["decision_id"] + "/bind").status_code == 503
        assert client.post("/authorizations/AUTHZ-7F92/execute").status_code == 404


def test_corrupted_action_not_evaluated(runtime):
    engine, action, _ = runtime
    with engine.begin() as conn:
        conn.execute(text("UPDATE actions SET action_hash = 'invalid' WHERE action_id = :id"), {"id": action.action_id})
    with TestClient(create_app(str(engine.url), clock=lambda: NOW)) as client:
        response = client.post(f"/actions/{action.action_id}/admissibility")
        assert response.status_code == 409
    with Session(engine) as session:
        assert not session.scalars(select(DecisionRecord)).all()


def test_expired_authority_not_rescued_by_fresh_cache(runtime):
    engine, _, records = runtime
    publish(engine, records)
    revision(engine, records["authority"], authoritative=False, source="CACHE",
             effective_at=NOW + timedelta(seconds=59), updated_at=NOW + timedelta(seconds=59),
             expires_at=NOW + timedelta(minutes=5))
    decision = decide(runtime, NOW + timedelta(seconds=60))
    assert decision.decision_effect == "HOLD"
    assert "AUTHORITY_STATE_STALE" in decision.reason_codes


def test_approval_expiry_bound_is_exclusive(runtime):
    engine, _, records = runtime
    records["approval"] = records["approval"].model_copy(update={"expires_at": NOW + timedelta(seconds=10)})
    publish(engine, records)
    assert decide(runtime, NOW + timedelta(seconds=9)).decision_effect == "ALLOW"
    decision = decide(runtime, NOW + timedelta(seconds=10))
    assert decision.decision_effect == "HOLD"
    assert "APPROVAL_STATE_STALE" in decision.reason_codes


def test_m1_database_upgrades_without_rewriting_actions(tmp_path):
    engine = create_database(f"sqlite:///{tmp_path / 'm1.db'}")
    try:
        ActionRecord.__table__.create(engine)
        action = bank_transfer_action()
        registration = register_action(engine, action)
        initialize_database(engine)
        decision = evaluate_action(engine, action.action_id, clock=lambda: NOW)
        assert decision.action_hash == registration.action_hash
        assert decision.decision_effect == "HOLD"
        assert not register_action(engine, action).created
    finally:
        engine.dispose()


def test_failed_decision_persistence_cannot_return_allow(runtime):
    from sqlalchemy.exc import IntegrityError
    engine, action, records = runtime
    publish(engine, records)
    fixed_id = lambda: "DEC-1882"
    evaluate_action(engine, action.action_id, clock=lambda: NOW, decision_id_factory=fixed_id)
    with pytest.raises(IntegrityError):
        evaluate_action(engine, action.action_id, clock=lambda: NOW, decision_id_factory=fixed_id)
    with Session(engine) as session:
        assert len(session.scalars(select(DecisionRecord)).all()) == 1
