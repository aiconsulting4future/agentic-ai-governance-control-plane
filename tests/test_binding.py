from concurrent.futures import ThreadPoolExecutor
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
from governance_control_plane.models.authorization import ExecutionAuthorization
from governance_control_plane.models.governance import DIMENSIONS, GovernanceState
from governance_control_plane.repositories.database import (
    ActionRecord, AuthorizationConsumptionRecord, AuthorizationRecord, DecisionRecord,
    GovernanceStateRecord, create_database, initialize_database,
)
from governance_control_plane.repositories.governance import append_state, write_transaction
from governance_control_plane.repositories.repositories import register_action
from governance_control_plane.scenarios.bank_transfer import bank_transfer_action, bank_transfer_payload
from governance_control_plane.scenarios.governance_fixture import fixture_states
from governance_control_plane.security.integrity import (
    BindingConfig, IntegrityConfigurationError, object_hash, verify_integrity,
)
from governance_control_plane.services.admissibility import evaluate_action
from governance_control_plane.services.binding import (
    BindingFailure, bind_decision, resource_binding, verify_bound_authorization,
)

NOW = datetime(2026, 8, 24, 8, 0, 20, tzinfo=timezone.utc)
# Deterministic test-only key, never a default runtime key.
CONFIG = BindingConfig(bytes(range(32)))


@pytest.fixture
def runtime(tmp_path):
    engine = create_database(f"sqlite:///{tmp_path / 'm3.db'}")
    initialize_database(engine)
    action = bank_transfer_action()
    register_action(engine, action)
    states = {s.value.kind: s for s in fixture_states(action, NOW)}
    try:
        yield engine, action, states
    finally:
        engine.dispose()


def publish(engine, states, *, omit=()):
    with write_transaction(engine) as session:
        for dimension, record in states.items():
            if dimension not in omit:
                append_state(session, record)


def revised(record, **changes):
    value = record.value.model_copy(update=changes.pop("value", {}))
    return record.model_copy(update={"record_id": "STATE-" + uuid4().hex,
                                     "version": record.version + 1,
                                     "value": value, **changes})


def evaluate(runtime, now=NOW):
    engine, action, _ = runtime
    return evaluate_action(engine, action.action_id, clock=lambda: now,
                           decision_id_factory=lambda: "DEC-1882")


def ready(runtime):
    engine, _, states = runtime
    publish(engine, states)
    return evaluate(runtime)


def issue(runtime, *, now=NOW, config=CONFIG):
    decision = ready(runtime)
    return bind_decision(runtime[0], decision.decision_id, config, clock=lambda: now,
                         authorization_id_factory=lambda: "AUTHZ-7F92")[0]


def check(runtime, auth, *, now=NOW, action=None, resource=None, executor_id=None, config=CONFIG):
    engine, registered, _ = runtime
    with Session(engine) as session:
        return verify_bound_authorization(
            session, auth.authorization_id, action=action or registered,
            resource=resource or resource_binding(registered),
            executor_id=executor_id or auth.executor_id, now=now, config=config)


def assert_failure(code, fn):
    with pytest.raises(BindingFailure) as error:
        fn()
    assert error.value.code == code


def test_allow_can_produce_bound_authorization(runtime):
    engine, action, states = runtime
    decision = ready(runtime)
    auth, created = bind_decision(engine, decision.decision_id, CONFIG, clock=lambda: NOW,
                                  authorization_id_factory=lambda: "AUTHZ-7F92")
    assert created and auth.authorization_id == "AUTHZ-7F92"
    assert auth.decision_id == "DEC-1882" and auth.decision_hash == object_hash(decision)
    assert auth.action_id == action.action_id and auth.action_hash == decision.action_hash
    assert auth.actor_id == "Treasury-Agent-01"
    assert auth.authority_principal_id == "Treasury-Manager-17"
    assert auth.authority_basis_id == "TREASURY-MANDATE-01"
    assert auth.authorization_issuer_id == "Governance-Binding-Service-Prod"
    assert auth.executor_id == "Payments-Service-Prod"
    assert auth.resource == resource_binding(action)
    assert auth.policy_id == "TREASURY-PAYMENTS" and auth.policy_version == 17
    assert auth.risk_classification == "HIGH"
    assert auth.approval.approval_id == "APR-118" and auth.approval.approved_action_hash == auth.action_hash
    assert auth.approval.approver_id == auth.authority_principal_id
    assert tuple(r.dimension for r in auth.governance_state_refs) == DIMENSIONS
    assert all(r.state_hash == object_hash(states[r.dimension]) for r in auth.governance_state_refs)
    assert auth.usage.mode == "single_use" and len(auth.usage.nonce) == 64
    assert auth.issued_at == NOW and auth.expires_at == NOW + timedelta(seconds=120)
    assert verify_integrity(auth, CONFIG)
    with Session(engine) as session:
        persisted = session.get(AuthorizationRecord, auth.authorization_id)
        assert ExecutionAuthorization.model_validate_json(persisted.payload_json) == auth
        consumption = session.get(AuthorizationConsumptionRecord, auth.authorization_id)
        assert not consumption.consumed and consumption.execution_id is None
        assert len(session.scalars(select(DecisionRecord)).all()) == 1
    assert check(runtime, auth) == auth


@pytest.mark.parametrize("dimension,status,expected", [
    ("authority", "REVOKED", "DENY"),
    ("authority", "UNCERTAIN", "HOLD"),
    ("approval", "PENDING", "ESCALATE"),
])
def test_non_allow_cannot_produce_authorization(runtime, dimension, status, expected):
    engine, _, states = runtime
    states[dimension] = states[dimension].model_copy(update={
        "value": states[dimension].value.model_copy(update={"status": status})})
    publish(engine, states)
    decision = evaluate(runtime)
    assert decision.decision_effect == expected
    assert_failure("DECISION_NOT_ALLOW", lambda: bind_decision(engine, decision.decision_id, CONFIG, clock=lambda: NOW))


def test_missing_decision(runtime):
    assert_failure("DECISION_NOT_FOUND", lambda: bind_decision(runtime[0], "MISSING", CONFIG, clock=lambda: NOW))


def test_stale_decision_rejected_at_authority_boundary(runtime):
    decision = ready(runtime)
    assert_failure("DECISION_NO_LONGER_ADMISSIBLE", lambda: bind_decision(
        runtime[0], decision.decision_id, CONFIG, clock=lambda: NOW + timedelta(seconds=60)))


def test_clock_rollback_before_decision_rejected(runtime):
    decision = ready(runtime)
    assert_failure("DECISION_FROM_FUTURE", lambda: bind_decision(
        runtime[0], decision.decision_id, CONFIG, clock=lambda: NOW - timedelta(microseconds=1)))


@pytest.mark.parametrize("dimension,status", [
    ("authority", "REVOKED"), ("authority_basis", "REVOKED"), ("approval", "REVOKED"),
    ("evidence", "STALE"), ("executor", "SUSPENDED"), ("resource", "FROZEN"),
])
def test_state_change_before_binding_rejected(runtime, dimension, status):
    engine, _, states = runtime
    decision = ready(runtime)
    with write_transaction(engine) as session:
        append_state(session, revised(states[dimension], value={"status": status}))
    assert_failure("DECISION_NO_LONGER_ADMISSIBLE", lambda: bind_decision(
        engine, decision.decision_id, CONFIG, clock=lambda: NOW))


def test_new_coherent_state_requires_new_decision(runtime):
    engine, _, states = runtime
    decision = ready(runtime)
    new = revised(states["authority"])
    assumptions = tuple(sorted(new.record_id if d == "authority" else r.record_id
                               for d, r in states.items() if d != "approval"))
    with write_transaction(engine) as session:
        append_state(session, new)
        append_state(session, revised(states["approval"], value={"assumptions": assumptions}))
    # Governance is still ALLOW but on different records.
    assert_failure("DECISION_STATE_CHANGED", lambda: bind_decision(
        engine, decision.decision_id, CONFIG, clock=lambda: NOW))
    current = evaluate_action(engine, decision.action_id, clock=lambda: NOW)
    assert current.decision_effect == "ALLOW"
    assert bind_decision(engine, current.decision_id, CONFIG, clock=lambda: NOW)[1]


def test_changed_action_row_rejected(runtime):
    engine, action, _ = runtime
    decision = ready(runtime)
    data = bank_transfer_payload()
    data["parameters"]["amount_minor"] += 1
    with engine.begin() as conn:
        conn.execute(text("UPDATE actions SET payload_json=:payload WHERE action_id=:id"),
                     {"payload": json.dumps(data), "id": action.action_id})
    assert_failure("ACTION_MISMATCH", lambda: bind_decision(engine, decision.decision_id, CONFIG, clock=lambda: NOW))


def test_decision_payload_substitution_rejected(runtime):
    engine, _, _ = runtime
    decision = ready(runtime)
    with engine.begin() as conn:
        conn.execute(text("UPDATE decisions SET payload_json=:payload WHERE decision_id=:id"),
                     {"payload": decision.model_copy(update={"executor_id": "Wrong-Service"}).model_dump_json(),
                      "id": decision.decision_id})
    assert_failure("DECISION_STATE_CHANGED", lambda: bind_decision(engine, decision.decision_id, CONFIG, clock=lambda: NOW))


def test_same_decision_rebinding_is_idempotent(runtime):
    auth = issue(runtime)
    again, created = bind_decision(runtime[0], auth.decision_id, CONFIG, clock=lambda: NOW + timedelta(seconds=1))
    assert not created and again == auth
    with Session(runtime[0]) as session:
        assert len(session.scalars(select(AuthorizationRecord)).all()) == 1
        assert len(session.scalars(select(AuthorizationConsumptionRecord)).all()) == 1


def test_second_decision_for_same_action_cannot_mint_another_auth(runtime):
    auth = issue(runtime)
    next_decision = evaluate_action(runtime[0], auth.action_id, clock=lambda: NOW)
    assert_failure("ACTION_ALREADY_BOUND", lambda: bind_decision(runtime[0], next_decision.decision_id, CONFIG,
                                                                  clock=lambda: NOW))


def test_concurrent_duplicate_binding_single_artifact(runtime):
    decision = ready(runtime)
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: bind_decision(runtime[0], decision.decision_id, CONFIG,
                                                            clock=lambda: NOW), range(2)))
    assert sorted(created for _, created in results) == [False, True]
    assert results[0][0] == results[1][0]


def test_expired_authorization_rejected(runtime):
    auth = issue(runtime, config=BindingConfig(CONFIG.secret, 10))
    assert check(runtime, auth, now=NOW + timedelta(seconds=9, microseconds=999999)) == auth
    assert_failure("AUTHORIZATION_EXPIRED", lambda: check(runtime, auth, now=auth.expires_at))
    assert_failure("AUTHORIZATION_NOT_YET_VALID", lambda: check(runtime, auth, now=NOW - timedelta(microseconds=1)))


def test_approval_window_caps_authorization(runtime):
    auth = issue(runtime, now=NOW + timedelta(seconds=15))
    assert auth.expires_at == NOW + timedelta(seconds=120)
    assert auth.expires_at == auth.approval.expires_at


@pytest.mark.parametrize("field,value", [
    ("amount_minor", 35_000_000), ("beneficiary_id", "Vendor-XYZ"),
    ("payment_reference", "INV-OTHER"), ("currency", "USD"),
])
def test_modified_action_rejected(runtime, field, value):
    auth = issue(runtime)
    data = bank_transfer_payload()
    data["parameters"][field] = value
    changed = ActionContract.model_validate(data)
    assert_failure("ACTION_MISMATCH", lambda: check(runtime, auth, action=changed))


@pytest.mark.parametrize("field,value", [
    ("resource_id", "Corporate-Account-02"), ("tenant", "Enterprise-B"), ("environment", "staging"),
])
def test_wrong_resource_rejected(runtime, field, value):
    auth = issue(runtime)
    resource = auth.resource.model_copy(update={field: value})
    assert_failure("RESOURCE_MISMATCH", lambda: check(runtime, auth, resource=resource))


def test_wrong_executor_rejected(runtime):
    auth = issue(runtime)
    assert_failure("EXECUTOR_MISMATCH", lambda: check(runtime, auth, executor_id="Legacy-Payments-Service"))


@pytest.mark.parametrize("field,value", [
    ("authorization_id", "OTHER-AUTHZ"), ("decision_id", "OTHER-DEC"),
    ("actor_id", "Other-Agent"), ("executor_id", "Other-Executor"),
    ("decision_hash", "sha256:" + "0"*64),
])
def test_tampered_authorization_rejected(runtime, field, value):
    auth = issue(runtime)
    assert not verify_integrity(auth.model_copy(update={field: value}), CONFIG)
    assert not verify_integrity(auth, BindingConfig(bytes(reversed(range(32)))))


def test_signed_nonce_and_resource_cannot_be_modified(runtime):
    auth = issue(runtime)
    assert not verify_integrity(auth.model_copy(update={
        "usage": auth.usage.model_copy(update={"nonce": "0"*64})}), CONFIG)
    assert not verify_integrity(auth.model_copy(update={
        "resource": auth.resource.model_copy(update={"resource_id": "Other-Account"})}), CONFIG)


def test_persisted_signature_tampering_rejected(runtime):
    auth = issue(runtime)
    modified = auth.model_copy(update={"executor_id": "Wrong-Service"})
    with runtime[0].begin() as conn:
        conn.execute(text("UPDATE authorizations SET payload_json=:payload WHERE authorization_id=:id"),
                     {"payload": modified.model_dump_json(), "id": auth.authorization_id})
    assert_failure("INTEGRITY_INVALID", lambda: check(runtime, auth))


def test_decision_integrity_link_required(runtime):
    auth = issue(runtime)
    with runtime[0].begin() as conn:
        row = conn.execute(text("SELECT payload_json FROM decisions WHERE decision_id=:id"), {"id": auth.decision_id}).scalar_one()
        data = json.loads(row)
        data["reason_codes"].append("TAMPERED")
        conn.execute(text("UPDATE decisions SET payload_json=:payload WHERE decision_id=:id"),
                     {"payload": json.dumps(data), "id": auth.decision_id})
    assert_failure("DECISION_LINK_INVALID", lambda: check(runtime, auth))


def test_historical_state_content_digest_checked(runtime):
    auth = issue(runtime)
    record = runtime[2]["authority"]
    modified = record.model_copy(update={"value": record.value.model_copy(update={"status": "REVOKED"})})
    with runtime[0].begin() as conn:
        conn.execute(text("UPDATE governance_state SET payload_json=:payload WHERE record_id=:id"),
                     {"payload": modified.model_dump_json(), "id": record.record_id})
    assert_failure("GOVERNANCE_REFERENCE_INVALID", lambda: check(runtime, auth))


def test_consumed_authorization_not_reusable_static_check(runtime):
    auth = issue(runtime)
    # Simulates the future commit's persisted consumed state. No consumption
    # endpoint or actual protected consequence is implemented in M3.
    with runtime[0].begin() as conn:
        conn.execute(text("UPDATE authorization_consumption SET consumed=1 WHERE authorization_id=:id"),
                     {"id": auth.authorization_id})
    assert_failure("AUTHORIZATION_CONSUMED", lambda: check(runtime, auth))
    assert_failure("AUTHORIZATION_CONSUMED", lambda: bind_decision(runtime[0], auth.decision_id, CONFIG,
                                                                    clock=lambda: NOW))


def test_missing_replay_state_fails_closed(runtime):
    auth = issue(runtime)
    with runtime[0].begin() as conn:
        conn.execute(text("DELETE FROM authorization_consumption WHERE authorization_id=:id"),
                     {"id": auth.authorization_id})
    assert_failure("REPLAY_STATE_UNRESOLVED", lambda: check(runtime, auth))


def test_static_proof_is_not_current_legitimacy(runtime):
    auth = issue(runtime)
    # Authorization remains intact; authority is no longer fresh.
    later = NOW + timedelta(seconds=61)
    assert check(runtime, auth, now=later) == auth
    result = evaluate_action(runtime[0], auth.action_id, clock=lambda: later)
    assert result.decision_effect == "HOLD"
    assert "AUTHORITY_STATE_STALE" in result.reason_codes


def test_failed_replay_row_creation_rolls_back_authorization(runtime):
    decision = ready(runtime)
    with runtime[0].begin() as conn:
        conn.execute(text("""CREATE TRIGGER reject_consumption BEFORE INSERT ON authorization_consumption
                          BEGIN SELECT RAISE(ABORT, 'test rollback'); END;"""))
    with pytest.raises(IntegrityError):
        bind_decision(runtime[0], decision.decision_id, CONFIG, clock=lambda: NOW)
    with Session(runtime[0]) as session:
        assert session.scalars(select(AuthorizationRecord)).all() == []
        assert session.scalars(select(AuthorizationConsumptionRecord)).all() == []


@pytest.mark.parametrize("key,ttl", [(b"", 120), (b"x"*31, 120), (b"x"*32, 0), (b"x"*32, 301),
                                    (b"x"*32, True)])
def test_invalid_signing_configuration(key, ttl):
    with pytest.raises(IntegrityConfigurationError):
        BindingConfig(key, ttl)


def test_http_binding_and_no_execution(runtime):
    decision = ready(runtime)
    with TestClient(create_app(str(runtime[0].url), clock=lambda: NOW, binding_config=CONFIG)) as client:
        path = f"/decisions/{decision.decision_id}/bind"
        assert client.post(path, json={"executor_id": "Injected"}).status_code == 422
        assert client.post("/decisions/nope/bind").status_code == 404
        response = client.post(path)
        assert response.status_code == 201
        auth = ExecutionAuthorization.model_validate_json(response.content)
        assert verify_integrity(auth, CONFIG)
        second = client.post(path)
        assert second.status_code == 200 and second.json() == response.json()
        assert client.post(f"/authorizations/{auth.authorization_id}/continuity").json()["result"] == "VALID"
        assert client.post(f"/authorizations/{auth.authorization_id}/execute").status_code == 404


def test_missing_key_prevents_binding(runtime, monkeypatch):
    decision = ready(runtime)
    monkeypatch.delenv("GCP_INTEGRITY_SECRET", raising=False)
    with TestClient(create_app(str(runtime[0].url), clock=lambda: NOW)) as client:
        result = client.post(f"/decisions/{decision.decision_id}/bind")
        assert result.status_code == 503 and result.json()["detail"] == "INTEGRITY_SETUP_FAILURE"
    with Session(runtime[0]) as session:
        assert not session.scalars(select(AuthorizationRecord)).all()


def test_persisted_auth_survives_database_reopen(runtime):
    auth = issue(runtime)
    reopened = create_database(str(runtime[0].url))
    try:
        assert check((reopened, runtime[1], runtime[2]), auth) == auth
    finally:
        reopened.dispose()


def test_post_binding_authority_revocation_does_not_change_historical_proof(runtime):
    auth = issue(runtime)
    with write_transaction(runtime[0]) as session:
        append_state(session, revised(runtime[2]["authority"], value={"status": "REVOKED"}))
    assert check(runtime, auth) == auth
    denied = evaluate_action(runtime[0], auth.action_id, clock=lambda: NOW)
    assert denied.decision_effect == "DENY"
    assert_failure("DECISION_NO_LONGER_ADMISSIBLE", lambda: bind_decision(runtime[0], auth.decision_id, CONFIG,
                                                                           clock=lambda: NOW))


def test_m2_database_upgrades_without_rewriting_decisions(tmp_path):
    engine = create_database(f"sqlite:///{tmp_path / 'm2.db'}")
    try:
        for model in (ActionRecord, GovernanceStateRecord, DecisionRecord):
            model.__table__.create(engine)
        action = bank_transfer_action()
        register_action(engine, action)
        states = {s.value.kind: s for s in fixture_states(action, NOW)}
        publish(engine, states)
        decision = evaluate_action(engine, action.action_id, clock=lambda: NOW)
        initialize_database(engine)
        auth, created = bind_decision(engine, decision.decision_id, CONFIG, clock=lambda: NOW)
        assert created and auth.decision_hash == object_hash(decision)
        assert check((engine, action, states), auth) == auth
    finally:
        engine.dispose()


def test_http_nonallow_and_stale_decision_fail_closed(runtime):
    engine, action, states = runtime
    current_time = [NOW]
    with TestClient(create_app(str(engine.url), clock=lambda: current_time[0], binding_config=CONFIG)) as client:
        hold = client.post(f"/actions/{action.action_id}/admissibility").json()
        result = client.post(f"/decisions/{hold['decision_id']}/bind")
        assert result.status_code == 409 and result.json()["detail"]["code"] == "DECISION_NOT_ALLOW"
        publish(engine, states)
        allowed = client.post(f"/actions/{action.action_id}/admissibility").json()
        current_time[0] += timedelta(seconds=60)
        result = client.post(f"/decisions/{allowed['decision_id']}/bind")
        assert result.status_code == 409
        assert result.json()["detail"]["code"] == "DECISION_NO_LONGER_ADMISSIBLE"
    with Session(engine) as session:
        assert not session.scalars(select(AuthorizationRecord)).all()


def test_environment_configuration_is_explicit(monkeypatch):
    monkeypatch.setenv("GCP_INTEGRITY_SECRET", CONFIG.secret.hex())
    monkeypatch.setenv("GCP_AUTHORIZATION_TTL_SECONDS", "25")
    assert BindingConfig.from_environment() == BindingConfig(CONFIG.secret, 25)
    monkeypatch.setenv("GCP_INTEGRITY_SECRET", "not-a-key")
    with pytest.raises(IntegrityConfigurationError):
        BindingConfig.from_environment()


@pytest.mark.parametrize("field_path", [("schema_version",), ("usage", "mode"), ("integrity", "algorithm")])
def test_required_contract_semantics_cannot_be_omitted(runtime, field_path):
    from pydantic import ValidationError
    auth = issue(runtime)
    data = auth.model_dump(mode="json")
    target = data
    for part in field_path[:-1]:
        target = target[part]
    del target[field_path[-1]]
    with pytest.raises(ValidationError):
        ExecutionAuthorization.model_validate_json(json.dumps(data))
