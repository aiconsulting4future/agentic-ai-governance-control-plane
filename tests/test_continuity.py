from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from governance_control_plane.api.app import create_app
from governance_control_plane.models.action import ActionContract
from governance_control_plane.models.continuity import ContinuityResult, DIMENSION_ORDER, ExecutionContext
from governance_control_plane.models.governance import DIMENSIONS
from governance_control_plane.repositories.database import (
    ActionRecord, AuthorizationConsumptionRecord, AuthorizationRecord, ContinuityRecord,
    DecisionRecord, GovernanceStateRecord, create_database, initialize_database,
)
from governance_control_plane.repositories.governance import append_state, write_transaction
from governance_control_plane.repositories.repositories import register_action
from governance_control_plane.scenarios.bank_transfer import bank_transfer_action, bank_transfer_payload
from governance_control_plane.scenarios.governance_fixture import fixture_states
from governance_control_plane.security.integrity import BindingConfig, object_hash
from governance_control_plane.services.admissibility import evaluate_action
from governance_control_plane.services.binding import BindingFailure, bind_decision, resource_binding
from governance_control_plane.services.continuity import evaluate_continuity, evaluate_continuity_in_transaction

NOW = datetime(2026, 8, 24, 8, 0, 20, tzinfo=timezone.utc)
LATER = NOW + timedelta(seconds=1)
CONFIG = BindingConfig(bytes(range(32)))


def setup(engine):
    action = bank_transfer_action()
    register_action(engine, action)
    states = {s.value.kind: s for s in fixture_states(action, NOW)}
    with write_transaction(engine) as session:
        for state in states.values():
            append_state(session, state)
    decision = evaluate_action(engine, action.action_id, clock=lambda: NOW,
                               decision_id_factory=lambda: "DEC-1882")
    auth, _ = bind_decision(engine, decision.decision_id, CONFIG, clock=lambda: NOW,
                            authorization_id_factory=lambda: "AUTHZ-7F92")
    return engine, action, states, auth


@pytest.fixture
def runtime(tmp_path):
    engine = create_database(f"sqlite:///{tmp_path / 'm4.db'}")
    initialize_database(engine)
    try:
        yield setup(engine)
    finally:
        engine.dispose()


def check(runtime, now=LATER, *, context=None, config=CONFIG, id_factory=None):
    engine, _, _, auth = runtime
    kwargs = {} if id_factory is None else {"continuity_id_factory": id_factory}
    return evaluate_continuity(engine, auth.authorization_id, config, clock=lambda: now,
                               context=context, **kwargs)


def revise(runtime, dimension, value=None, **kwargs):
    engine, _, states, _ = runtime
    prior = states[dimension]
    updated = prior.model_copy(update={"record_id": "STATE-" + uuid4().hex,
                                       "version": prior.version + 1,
                                       "updated_at": LATER,
                                       "value": prior.value.model_copy(update=value or {}),
                                       **kwargs})
    with write_transaction(engine) as session:
        append_state(session, updated)
    return updated


def assert_no_consequence(runtime):
    engine, _, _, auth = runtime
    with Session(engine) as session:
        row = session.get(AuthorizationRecord, auth.authorization_id)
        assert row.payload_json == auth.model_dump_json()
        replay = session.get(AuthorizationConsumptionRecord, auth.authorization_id)
        assert replay is not None and not replay.consumed and replay.execution_id is None
        assert len(session.scalars(select(DecisionRecord)).all()) == 1


def test_bound_authorization_with_unchanged_state_is_valid(runtime):
    engine, action, states, auth = runtime
    result = check(runtime, id_factory=lambda: "CONT-441")
    assert result.continuity_check_id == "CONT-441"
    assert result.authorization_id == auth.authorization_id
    assert result.decision_id == auth.decision_id and result.action_id == action.action_id
    assert result.action_hash == auth.action_hash and result.authorization_hash == object_hash(auth)
    assert result.result == "VALID" and result.historical_integrity_verified
    assert result.evaluated_at == LATER and result.valid_until == LATER + timedelta(seconds=5)
    assert result.requires_commit_revalidation
    assert tuple(r.dimension for r in result.dimension_results) == DIMENSION_ORDER
    assert all(d.effect == "VALID" and d.checked for d in result.dimension_results)
    assert result.bound_state_refs == auth.governance_state_refs
    assert tuple(r.dimension for r in result.current_state_refs) == DIMENSIONS
    assert all(r.usable and r.state_hash == object_hash(states[r.dimension]) for r in result.current_state_refs)
    assert result.material_changes == ()
    assert result.execution_context.source == "LOCAL_REGISTRY_SIMULATION"
    assert result.execution_context.executor_id == auth.executor_id
    with Session(engine) as session:
        row = session.get(ContinuityRecord, result.continuity_check_id)
        assert ContinuityResult.model_validate_json(row.payload_json) == result
    assert_no_consequence(runtime)


@pytest.mark.parametrize("dimension,status,expected,code", [
    ("capability", "INVALID", "REJECT", "CAPABILITY_INVALID"),
    ("capability", "DEGRADED", "HOLD", "CAPABILITY_DEGRADED"),
    ("identity", "REVOKED", "REJECT", "IDENTITY_REVOKED"),
    ("identity", "UNCERTAIN", "HOLD", "IDENTITY_UNCERTAIN"),
    ("identity", "EXPIRED", "REJECT", "IDENTITY_EXPIRED"),
    ("authority_basis", "REVOKED", "REJECT", "AUTHORITY_BASIS_REVOKED"),
    ("authority_basis", "UNCERTAIN", "HOLD", "AUTHORITY_BASIS_UNCERTAIN"),
    ("authority_basis", "ABSENT", "REJECT", "AUTHORITY_BASIS_ABSENT"),
    ("authority_basis", "WEAKENED", "ESCALATE", "AUTHORITY_BASIS_WEAKENED"),
    ("authority", "REVOKED", "REJECT", "AUTHORITY_REVOKED"),
    ("authority", "UNCERTAIN", "HOLD", "AUTHORITY_UNCERTAIN"),
    ("authority", "ABSENT", "REJECT", "AUTHORITY_ABSENT"),
    ("authority", "WEAKENED", "ESCALATE", "AUTHORITY_WEAKENED"),
    ("evidence", "STALE", "HOLD", "EVIDENCE_STALE"),
    ("evidence", "CONFLICTED", "HOLD", "EVIDENCE_CONFLICTED"),
    ("evidence", "INCOMPLETE", "HOLD", "EVIDENCE_INCOMPLETE"),
    ("evidence", "INVALID", "REJECT", "EVIDENCE_INVALID"),
    ("scope", "OUT_OF_SCOPE", "REJECT", "SCOPE_OUT_OF_SCOPE"),
    ("scope", "PARTIAL", "ESCALATE", "SCOPE_PARTIAL"),
    ("scope", "EXPIRED", "REJECT", "SCOPE_EXPIRED"),
    ("policy", "VIOLATED", "REJECT", "POLICY_VIOLATED"),
    ("policy", "UNRESOLVED", "HOLD", "POLICY_UNRESOLVED"),
    ("policy", "CONDITIONAL", "ESCALATE", "POLICY_CONDITIONAL"),
    ("risk", "CRITICAL", "ESCALATE", "RISK_ESCALATED"),
    ("risk", "LOW", "HOLD", "RISK_LOW"),
    ("risk", "UNRESOLVED", "HOLD", "RISK_UNRESOLVED"),
    ("approval", "REVOKED", "REJECT", "APPROVAL_REVOKED"),
    ("approval", "EXPIRED", "REJECT", "APPROVAL_EXPIRED"),
    ("approval", "PENDING", "ESCALATE", "APPROVAL_PENDING"),
    ("executor", "SUSPENDED", "REJECT", "EXECUTOR_SUSPENDED"),
    ("executor", "UNKNOWN", "HOLD", "EXECUTOR_UNKNOWN"),
    ("resource", "FROZEN", "REJECT", "RESOURCE_FROZEN"),
    ("resource", "CLOSED", "REJECT", "RESOURCE_CLOSED"),
    ("resource", "UNKNOWN", "HOLD", "RESOURCE_UNKNOWN"),
])
def test_current_status_blocks_inherited_permission(runtime, dimension, status, expected, code):
    old = check(runtime, now=NOW)
    revised = revise(runtime, dimension, {"status": status})
    result = check(runtime)
    assert old.result == "VALID"
    assert result.result == expected and code in result.reason_codes
    assert result.historical_integrity_verified and result.authorization_hash == old.authorization_hash
    assert result.valid_until is None and result.requires_commit_revalidation
    assert any(c.dimension == dimension and c.current_record_id == revised.record_id for c in result.material_changes)
    assert_no_consequence(runtime)


@pytest.mark.parametrize("dimension,values,code", [
    ("scope", {"maximum_minor": 10_000_000}, "ACTION_OUTSIDE_DELEGATION"),
    ("scope", {"beneficiaries": ("Other-Vendor",)}, "ACTION_OUTSIDE_DELEGATION"),
    ("policy", {"maximum_minor": 10_000_000}, "POLICY_PAYMENT_LIMIT_VIOLATION"),
    ("evidence", {"payment_unpaid": False}, "MANDATORY_PAYMENT_EVIDENCE_VIOLATION"),
    ("evidence", {"beneficiary_verified": False}, "MANDATORY_PAYMENT_EVIDENCE_VIOLATION"),
    ("resource", {"currency": "USD"}, "RESOURCE_CURRENCY_MISMATCH"),
    ("executor", {"executor_id": "Legacy-Payments-Service"}, "EXECUTOR_MISMATCH"),
    ("authority_basis", {"principal_id": "Other-Manager"}, "BOUND_AUTHORITY_BASIS_MISMATCH"),
    ("authority", {"basis_id": "OTHER-MANDATE"}, "BOUND_AUTHORITY_BASIS_MISMATCH"),
    ("approval", {"action_hash": "sha256:" + "0"*64}, "APPROVAL_ACTION_MISMATCH"),
])
def test_material_semantic_change_rejects(runtime, dimension, values, code):
    revise(runtime, dimension, values)
    result = check(runtime)
    assert result.result == "REJECT" and code in result.reason_codes


def test_policy_change_requires_explicit_transition(runtime):
    updated = revise(runtime, "policy", {"policy_version": 18})
    result = check(runtime)
    assert result.result == "REVALIDATE"
    assert "POLICY_VERSION_CHANGED" in result.reason_codes
    assert "APPROVAL_POLICY_CHANGED" in result.reason_codes
    assert any(r.record_id == updated.record_id for r in result.current_state_refs)


@pytest.mark.parametrize("dimension", ["capability", "identity", "authority", "authority_basis", "evidence",
                                       "scope", "risk", "approval", "executor", "resource"])
def test_fresh_revised_governance_reference_requires_revalidation(runtime, dimension):
    revise(runtime, dimension)
    assert check(runtime).result == "REVALIDATE"


def test_scope_reduction_still_in_scope_requires_revalidation(runtime):
    revise(runtime, "scope", {"maximum_minor": 30_000_000})
    assert check(runtime).result == "REVALIDATE"


def test_observed_precedence_reject_over_revalidate_over_hold(runtime):
    revise(runtime, "policy", {"policy_version": 18})
    revise(runtime, "evidence", {"status": "STALE"})
    assert check(runtime).result == "REVALIDATE"
    revise(runtime, "resource", {"status": "FROZEN"})
    assert check(runtime).result == "REJECT"


def test_observed_precedence_hold_over_escalate(runtime):
    revise(runtime, "evidence", {"status": "STALE"})
    revise(runtime, "risk", {"status": "CRITICAL"})
    assert check(runtime).result == "HOLD"


def test_stale_authority_window_at_exact_boundary(runtime):
    before = check(runtime, now=NOW + timedelta(seconds=59, microseconds=999999))
    assert before.result == "VALID" and before.valid_until == NOW + timedelta(seconds=60)
    at = check(runtime, now=NOW + timedelta(seconds=60))
    assert at.result == "HOLD" and at.historical_integrity_verified
    assert "AUTHORITY_STATE_STALE" in at.reason_codes
    assert "AUTHORITY_BASIS_STATE_STALE" in at.reason_codes
    assert "AUTHORIZATION_UNEXPIRED" in at.reason_codes
    ref = next(r for r in at.current_state_refs if r.dimension == "authority")
    assert not ref.usable and ref.state_hash is None


def test_fresh_cache_cannot_override_revocation(runtime):
    authoritative = revise(runtime, "authority_basis", {"status": "REVOKED"})
    revise(runtime, "authority_basis", {"status": "CURRENT"}, authoritative=False, source="CACHE", version=100)
    result = check(runtime)
    assert result.result == "REJECT"
    assert next(r for r in result.current_state_refs if r.dimension == "authority_basis").record_id == authoritative.record_id


def test_unresolved_authoritative_head_fails_closed_without_fallback(runtime):
    latest = revise(runtime, "authority_basis")
    with runtime[0].begin() as conn:
        conn.execute(text("UPDATE governance_state SET payload_json='{}' WHERE record_id=:id"), {"id": latest.record_id})
    result = check(runtime)
    assert result.result == "HOLD" and result.historical_integrity_verified
    assert "AUTHORITY_BASIS_STATE_MALFORMED" in result.reason_codes


def test_future_authoritative_head_does_not_validate(runtime):
    revise(runtime, "authority", updated_at=LATER+timedelta(seconds=1))
    assert "AUTHORITY_STATE_FUTURE" in check(runtime).reason_codes
    assert check(runtime).result == "HOLD"


def test_expired_authorization_rejected(runtime):
    auth = runtime[3]
    result = check(runtime, now=auth.expires_at)
    assert result.result == "REJECT" and "AUTHORIZATION_EXPIRED" in result.reason_codes
    assert result.historical_integrity_verified


def test_clock_before_issue_rejected(runtime):
    result = check(runtime, now=NOW-timedelta(microseconds=1))
    assert result.result == "REJECT" and "AUTHORIZATION_NOT_YET_VALID" in result.reason_codes


def test_consumed_authorization_rejected(runtime):
    with runtime[0].begin() as conn:
        conn.execute(text("UPDATE authorization_consumption SET consumed=1 WHERE authorization_id=:id"),
                     {"id": runtime[3].authorization_id})
    result = check(runtime)
    assert result.result == "REJECT" and "AUTHORIZATION_CONSUMED" in result.reason_codes


@pytest.mark.parametrize("statement", [
    "DELETE FROM authorization_consumption WHERE authorization_id=:id",
    "UPDATE authorization_consumption SET execution_id='EXEC-881' WHERE authorization_id=:id",
])
def test_missing_or_inconsistent_replay_state_holds(runtime, statement):
    with runtime[0].begin() as conn:
        conn.execute(text(statement), {"id": runtime[3].authorization_id})
    result = check(runtime)
    assert result.result == "HOLD" and "REPLAY_STATE_UNRESOLVED" in result.reason_codes


def context_for(runtime, **kwargs):
    _, action, _, auth = runtime
    return ExecutionContext(action=kwargs.get("action", action), resource=kwargs.get("resource", auth.resource),
                            executor_id=kwargs.get("executor_id", auth.executor_id))


def test_wrong_actual_executor_rejects_even_if_registry_valid(runtime):
    result = check(runtime, context=context_for(runtime, executor_id="Wrong-Executor"))
    assert result.result == "REJECT" and "EXECUTOR_MISMATCH" in result.reason_codes
    assert result.execution_context.source == "TRUSTED_INTERNAL_ADAPTER"


@pytest.mark.parametrize("field,value", [("resource_id", "Other-Account"), ("tenant", "Enterprise-B"),
                                         ("environment", "staging")])
def test_wrong_actual_context_resource_rejects(runtime, field, value):
    resource = runtime[3].resource.model_copy(update={field: value})
    result = check(runtime, context=context_for(runtime, resource=resource))
    assert result.result == "REJECT" and "RESOURCE_MISMATCH" in result.reason_codes


@pytest.mark.parametrize("field,value", [("amount_minor", 25_000_001), ("beneficiary_id", "Vendor-XYZ"),
                                         ("payment_reference", "INV-OTHER")])
def test_modified_actual_action_rejects(runtime, field, value):
    data = bank_transfer_payload()
    data["parameters"][field] = value
    result = check(runtime, context=context_for(runtime, action=ActionContract.model_validate(data)))
    assert result.result == "REJECT" and "ACTION_MISMATCH" in result.reason_codes


def test_non_material_display_label_does_not_force_revalidation(runtime):
    action = runtime[1].model_copy(update={"display_label": "Display-only metadata"})
    assert check(runtime, context=context_for(runtime, action=action)).result == "VALID"


def test_historical_signature_tampering_persists_reject(runtime):
    engine, _, _, auth = runtime
    with engine.begin() as conn:
        conn.execute(text("UPDATE authorizations SET payload_json=:p WHERE authorization_id=:id"),
                     {"p": auth.model_copy(update={"executor_id": "Tampered"}).model_dump_json(), "id": auth.authorization_id})
    result = check(runtime)
    assert result.result == "REJECT" and "INTEGRITY_INVALID" in result.reason_codes
    assert not result.historical_integrity_verified and result.valid_until is None
    assert result.current_state_refs == ()
    assert all(not d.checked for d in result.dimension_results[1:])
    with Session(engine) as session:
        assert session.get(ContinuityRecord, result.continuity_check_id).result == "REJECT"


def test_wrong_key_rejects(runtime):
    assert check(runtime, config=BindingConfig(bytes(reversed(range(32))))).result == "REJECT"


@pytest.mark.parametrize("table,id_field", [("decisions", "decision_id"), ("governance_state", "record_id"),
                                            ("actions", "action_id")])
def test_historical_artifact_corruption_fails_closed(runtime, table, id_field):
    engine, action, states, auth = runtime
    value = {"decision_id": auth.decision_id, "record_id": states["authority"].record_id, "action_id": action.action_id}[id_field]
    with engine.begin() as conn:
        conn.execute(text(f"UPDATE {table} SET payload_json='{{}}' WHERE {id_field}=:id"), {"id": value})
    result = check(runtime)
    assert result.result == "REJECT" and not result.historical_integrity_verified


def test_prior_valid_observation_cannot_be_inherited(runtime):
    engine, _, _, auth = runtime
    prior = check(runtime, now=NOW)
    revise(runtime, "authority_basis", {"status": "REVOKED"})
    rejected = check(runtime)
    assert prior.valid_until > rejected.evaluated_at
    assert rejected.result == "REJECT"
    assert prior.authorization_hash == rejected.authorization_hash
    with Session(engine) as session:
        assert ContinuityResult.model_validate_json(session.get(ContinuityRecord, prior.continuity_check_id).payload_json) == prior
    assert_no_consequence(runtime)


def test_new_approval_after_governance_revision_does_not_revive_bound_authorization(runtime):
    engine, _, states, auth = runtime
    new = revise(runtime, "authority")
    assumptions = tuple(sorted(new.record_id if d == "authority" else r.record_id
                               for d, r in states.items() if d != "approval"))
    revise(runtime, "approval", {"assumptions": assumptions})
    assert evaluate_action(engine, auth.action_id, clock=lambda: LATER).decision_effect == "ALLOW"
    assert check(runtime).result == "REVALIDATE"


def test_continuity_transaction_rolls_back_if_persistence_fails(runtime):
    with runtime[0].begin() as conn:
        conn.execute(text("""CREATE TRIGGER reject_check BEFORE INSERT ON continuity_checks
                          BEGIN SELECT RAISE(ABORT, 'test rollback'); END;"""))
    with pytest.raises(IntegrityError):
        check(runtime)
    with Session(runtime[0]) as session:
        assert not session.scalars(select(ContinuityRecord)).all()
    assert_no_consequence(runtime)


def test_transaction_level_helper_rechecks_fresh_state(runtime):
    engine, _, _, auth = runtime
    with write_transaction(engine) as session:
        result = evaluate_continuity_in_transaction(session, auth.authorization_id, CONFIG, now=LATER)
        assert result.result == "VALID" and result.requires_commit_revalidation
    revise(runtime, "resource", {"status": "FROZEN"})
    with write_transaction(engine) as session:
        result = evaluate_continuity_in_transaction(session, auth.authorization_id, CONFIG, now=LATER)
        assert result.result == "REJECT"


def test_http_continuity_and_no_execution(runtime):
    engine, _, _, auth = runtime
    with TestClient(create_app(str(engine.url), clock=lambda: LATER, binding_config=CONFIG)) as client:
        path = f"/authorizations/{auth.authorization_id}/continuity"
        assert client.post(path, json={"executor_id": auth.executor_id, "authority": "CURRENT"}).status_code == 422
        assert client.post("/authorizations/NOPE/continuity").status_code == 404
        valid = client.post(path)
        assert valid.status_code == 201 and valid.json()["result"] == "VALID"
        revise(runtime, "authority_basis", {"status": "REVOKED"})
        rejected = client.post(path)
        assert rejected.status_code == 201 and rejected.json()["result"] == "REJECT"
        assert rejected.json()["continuity_check_id"] != valid.json()["continuity_check_id"]
        assert client.post(f"/authorizations/{auth.authorization_id}/execute").status_code == 404


def test_missing_key_fails_closed(runtime, monkeypatch):
    monkeypatch.delenv("GCP_INTEGRITY_SECRET", raising=False)
    with TestClient(create_app(str(runtime[0].url))) as client:
        response = client.post(f"/authorizations/{runtime[3].authorization_id}/continuity")
        assert response.status_code == 503 and response.json()["detail"] == "INTEGRITY_SETUP_FAILURE"


def test_m3_database_upgrade_preserves_authorization(tmp_path):
    engine = create_database(f"sqlite:///{tmp_path / 'm3.db'}")
    try:
        for model in (ActionRecord, GovernanceStateRecord, DecisionRecord, AuthorizationRecord,
                      AuthorizationConsumptionRecord):
            model.__table__.create(engine)
        runtime = setup(engine)
        initialize_database(engine)
        assert check(runtime).result == "VALID"
        assert_no_consequence(runtime)
    finally:
        engine.dispose()
