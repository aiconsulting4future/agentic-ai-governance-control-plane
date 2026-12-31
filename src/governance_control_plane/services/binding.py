"""Issue and verify a bounded candidate. Never execute or consume it here."""
from datetime import datetime, timedelta
import secrets
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from governance_control_plane.models.action import ActionContract
from governance_control_plane.models.authorization import (
    ApprovalBinding, AuthorizationPayload, BoundStateRef, ExecutionAuthorization,
    ResourceBinding, Usage,
)
from governance_control_plane.models.governance import (
    DIMENSIONS, Decision, GovernanceState, StateRef, utc_time,
)
from governance_control_plane.repositories.database import (
    AuthorizationConsumptionRecord, AuthorizationRecord, DecisionRecord, GovernanceStateRecord,
)
from governance_control_plane.repositories.governance import (
    MAX_AGE_SECONDS, reference, subject_for, subject_key, write_transaction,
)
from governance_control_plane.security.canonicalization import action_hash
from governance_control_plane.security.integrity import (
    ISSUER, BindingConfig, object_hash, sign_authorization, verify_integrity,
)
from governance_control_plane.services.admissibility import (
    ActionNotFound, StoredActionInvalid, evaluate_snapshot, load_action,
)
from governance_control_plane.services.clock import Clock, utc_now


class BindingFailure(Exception):
    def __init__(self, code: str, *, status: int = 409, reason_codes: tuple[str, ...] = ()):
        super().__init__(code)
        self.code, self.status, self.reason_codes = code, status, reason_codes


def resource_binding(action: ActionContract) -> ResourceBinding:
    return ResourceBinding(resource_type=action.resource.resource_type,
                           resource_id=action.resource.resource_id,
                           tenant=action.actor.tenant, environment=action.actor.environment)


def load_decision(session: Session, decision_id: str) -> Decision:
    row = session.get(DecisionRecord, decision_id)
    if row is None:
        raise BindingFailure("DECISION_NOT_FOUND", status=404)
    try:
        decision = Decision.model_validate_json(row.payload_json)
        utc_time(decision.evaluated_at)
    except (ValueError, ValidationError) as exc:
        raise BindingFailure("DECISION_LINK_INVALID") from exc
    if (decision.decision_id != row.decision_id or decision.action_id != row.action_id
            or decision.action_hash != row.action_hash):
        raise BindingFailure("DECISION_LINK_INVALID")
    return decision


def _require_allow(decision: Decision) -> None:
    if decision.decision_effect != "ALLOW" or not decision.eligible_for_binding:
        raise BindingFailure("DECISION_NOT_ALLOW", reason_codes=decision.reason_codes)
    if (tuple(g.dimension for g in decision.gate_results) != DIMENSIONS
            or any(g.effect != "ALLOW" for g in decision.gate_results)
            or tuple(r.dimension for r in decision.governance_state_refs) != DIMENSIONS):
        raise BindingFailure("DECISION_LINK_INVALID")


def _require_unused(session: Session, authorization_id: str) -> None:
    state = session.get(AuthorizationConsumptionRecord, authorization_id)
    if state is None:
        raise BindingFailure("REPLAY_STATE_UNRESOLVED")
    if state.consumed:
        raise BindingFailure("AUTHORIZATION_CONSUMED")
    if state.consumed_at is not None or state.execution_id is not None:
        raise BindingFailure("REPLAY_STATE_UNRESOLVED")


def _bound_ref(state: GovernanceState) -> BoundStateRef:
    return BoundStateRef(**reference(state).model_dump(), state_hash=object_hash(state))


def _approval_binding(state: GovernanceState) -> ApprovalBinding:
    a = state.value
    return ApprovalBinding(approval_id=a.approval_id, approver_id=a.approver_id,
                           approved_action_hash=a.action_hash, authority_basis_id=a.basis_id,
                           policy_id=a.policy_id, policy_version=a.policy_version,
                           approved_at=state.updated_at,
                           expires_at=min(state.expires_at, state.updated_at + timedelta(
                               seconds=MAX_AGE_SECONDS["approval"])))


def _historical_state(session: Session, action: ActionContract, ref: BoundStateRef) -> GovernanceState:
    row = session.get(GovernanceStateRecord, ref.record_id)
    if row is None:
        raise BindingFailure("GOVERNANCE_REFERENCE_INVALID")
    try:
        state = GovernanceState.model_validate_json(row.payload_json)
        expected = subject_for(action, ref.dimension)
        valid = (state.subject == expected and row.subject_key == subject_key(expected)
                 and row.dimension == ref.dimension and row.version == ref.version
                 and row.authoritative and _bound_ref(state) == ref)
    except (ValueError, ValidationError) as exc:
        raise BindingFailure("GOVERNANCE_REFERENCE_INVALID") from exc
    if not valid:
        raise BindingFailure("GOVERNANCE_REFERENCE_INVALID")
    return state


def load_integrity_authorization(session: Session, authorization_id: str,
                                 config: BindingConfig) -> ExecutionAuthorization:
    """Verify stored artifact shape, HMAC, issuer/key and row linkage only."""
    row = session.get(AuthorizationRecord, authorization_id)
    if row is None:
        raise BindingFailure("AUTHORIZATION_NOT_FOUND", status=404)
    try:
        auth = ExecutionAuthorization.model_validate_json(row.payload_json)
    except (ValueError, ValidationError) as exc:
        raise BindingFailure("AUTHORIZATION_INVALID") from exc
    if not verify_integrity(auth, config):
        raise BindingFailure("INTEGRITY_INVALID")
    if (auth.authorization_id != row.authorization_id or auth.decision_id != row.decision_id
            or auth.action_id != row.action_id or auth.usage.nonce != row.nonce):
        raise BindingFailure("AUTHORIZATION_LINK_INVALID")
    return auth


def verify_historical_link(session: Session, auth: ExecutionAuthorization,
                           action: ActionContract) -> dict[str, GovernanceState]:
    """Verify the signed historical decision, registered action and all bound records."""
    try:
        stored_action = load_action(session, auth.action_id)
        decision = load_decision(session, auth.decision_id)
        _require_allow(decision)
    except (ActionNotFound, StoredActionInvalid, BindingFailure) as exc:
        raise BindingFailure("DECISION_LINK_INVALID") from exc
    if (action_hash(stored_action) != auth.action_hash
            or object_hash(decision) != auth.decision_hash
            or decision.action_id != auth.action_id or decision.action_hash != auth.action_hash
            or utc_time(decision.evaluated_at) > auth.issued_at
            or decision.executor_id != auth.executor_id
            or decision.authority_principal_id != auth.authority_principal_id
            or decision.authority_basis_id != auth.authority_basis_id
            or (decision.policy_id, decision.policy_version) != (auth.policy_id, auth.policy_version)
            or decision.risk_classification != auth.risk_classification
            or decision.approval_id != auth.approval.approval_id
            or decision.governance_state_refs != tuple(
                StateRef.model_validate(r.model_dump(exclude={"state_hash"})) for r in auth.governance_state_refs)):
        raise BindingFailure("DECISION_LINK_INVALID")
    historical = {ref.dimension: _historical_state(session, action, ref) for ref in auth.governance_state_refs}
    if _approval_binding(historical["approval"]) != auth.approval:
        raise BindingFailure("APPROVAL_BINDING_INVALID")
    return historical



def verify_bound_authorization(session: Session, authorization_id: str, *, action: ActionContract,
                               resource: ResourceBinding, executor_id: str, now: datetime,
                               config: BindingConfig) -> ExecutionAuthorization:
    """Internal static proof checks only; current governance/commit checks are separate.

    The future trusted execution context must supply executor and resource.
    A successful return is NOT a continuity result or permission to mutate.
    """
    auth = load_integrity_authorization(session, authorization_id, config)
    try:
        action = ActionContract.model_validate_json(action.model_dump_json(by_alias=True))
        resource = ResourceBinding.model_validate_json(resource.model_dump_json())
        now = utc_time(now)
    except (ValueError, ValidationError) as exc:
        raise BindingFailure("AUTHORIZATION_INVALID") from exc
    if auth.action_id != action.action_id or auth.action_hash != action_hash(action):
        raise BindingFailure("ACTION_MISMATCH")
    if auth.resource != resource or auth.resource != resource_binding(action):
        raise BindingFailure("RESOURCE_MISMATCH")
    if auth.executor_id != executor_id:
        raise BindingFailure("EXECUTOR_MISMATCH")
    if auth.actor_id != action.actor.actor_id or auth.action_type != action.action_type:
        raise BindingFailure("ACTION_MISMATCH")
    if now < auth.issued_at:
        raise BindingFailure("AUTHORIZATION_NOT_YET_VALID")
    if now >= auth.expires_at:
        raise BindingFailure("AUTHORIZATION_EXPIRED")
    _require_unused(session, authorization_id)
    verify_historical_link(session, auth, action)
    return auth


def bind_decision(engine: Engine, decision_id: str, config: BindingConfig, *,
                  clock: Clock = utc_now, authorization_id_factory=lambda: "AUTHZ-" + uuid4().hex):
    """Bind only an exact, still-eligible ALLOW under the same authoritative heads.

    Returns (authorization, created). Repeat bind of the same decision is
    idempotent while the old artifact is still valid and the state unchanged.
    """
    with write_transaction(engine) as session:
        decision = load_decision(session, decision_id)
        _require_allow(decision)
        try:
            action = load_action(session, decision.action_id)
        except (ActionNotFound, StoredActionInvalid) as exc:
            raise BindingFailure("ACTION_MISMATCH") from exc
        if action_hash(action) != decision.action_hash:
            raise BindingFailure("ACTION_MISMATCH")
        now = utc_time(clock())
        if now < utc_time(decision.evaluated_at):
            raise BindingFailure("DECISION_FROM_FUTURE")
        current, states = evaluate_snapshot(session, action, now, decision_id)
        if current.decision_effect != "ALLOW":
            raise BindingFailure("DECISION_NO_LONGER_ADMISSIBLE", reason_codes=current.reason_codes)
        if current != decision.model_copy(update={"evaluated_at": now}):
            raise BindingFailure("DECISION_STATE_CHANGED")
        # The same references must also have supported the recorded time.
        historical, _ = evaluate_snapshot(session, action, decision.evaluated_at, decision_id)
        if historical != decision:
            raise BindingFailure("DECISION_LINK_INVALID")

        existing = session.scalars(select(AuthorizationRecord).where(
            AuthorizationRecord.action_id == action.action_id)).first()
        if existing:
            if existing.decision_id != decision_id:
                raise BindingFailure("ACTION_ALREADY_BOUND")
            auth = verify_bound_authorization(session, existing.authorization_id, action=action,
                                              resource=resource_binding(action), executor_id=decision.executor_id,
                                              now=now, config=config)
            return auth, False

        approval = _approval_binding(states["approval"])
        expires_at = min(now + timedelta(seconds=config.ttl_seconds), approval.expires_at,
                         *(state.expires_at for state in states.values()))
        if expires_at <= now:
            raise BindingFailure("INVALID_VALIDITY_WINDOW")
        try:
            payload = AuthorizationPayload(
                schema_version="0.1", authorization_id=authorization_id_factory(), decision_id=decision_id,
                decision_hash=object_hash(decision), action_id=action.action_id,
                actor_id=action.actor.actor_id, authority_principal_id=decision.authority_principal_id,
                authority_basis_id=decision.authority_basis_id, authorization_issuer_id=ISSUER,
                executor_id=decision.executor_id, action_type=action.action_type,
                action_hash=decision.action_hash, resource=resource_binding(action),
                governance_state_refs=tuple(_bound_ref(states[d]) for d in DIMENSIONS),
                policy_id=decision.policy_id, policy_version=decision.policy_version,
                risk_classification=decision.risk_classification, approval=approval,
                issued_at=now, expires_at=expires_at, usage=Usage(mode="single_use", nonce=secrets.token_hex(32)),
            )
            auth = sign_authorization(payload, config)
            if not verify_integrity(auth, config):
                raise BindingFailure("SIGNING_FAILURE")
        except (ValueError, ValidationError) as exc:
            raise BindingFailure("SIGNING_FAILURE") from exc
        session.add(AuthorizationRecord(authorization_id=auth.authorization_id, decision_id=decision_id,
                                        action_id=action.action_id, nonce=auth.usage.nonce,
                                        payload_json=auth.model_dump_json()))
        session.flush()
        session.add(AuthorizationConsumptionRecord(authorization_id=auth.authorization_id, consumed=False))
        session.flush()
        return auth, True
