"""Resolve present legitimacy independently of historical ALLOW and HMAC.

A check is a persisted observation under a local serialization boundary;
it neither consumes an authorization nor commits a protected consequence.
"""
from datetime import datetime, timedelta
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from governance_control_plane.models.action import ActionContract
from governance_control_plane.models.continuity import (
    ContextRef, ContinuityResult, DIMENSION_ORDER, DimensionResult, ExecutionContext,
    MaterialChange, ObservedStateRef, PRECEDENCE,
)
from governance_control_plane.models.governance import DIMENSIONS, StateRef, utc_time
from governance_control_plane.repositories.database import AuthorizationRecord, ContinuityRecord
from governance_control_plane.repositories.governance import MAX_AGE_SECONDS, write_transaction
from governance_control_plane.security.canonicalization import action_hash
from governance_control_plane.security.integrity import BindingConfig, object_hash
from governance_control_plane.services.admissibility import (
    ActionNotFound, StoredActionInvalid, evaluate_snapshot, load_action,
)
from governance_control_plane.services.binding import (
    BindingFailure, _require_unused, load_integrity_authorization,
    resource_binding, verify_historical_link,
)
from governance_control_plane.services.clock import Clock, utc_now

# Native profile: a VALID observation has at most five seconds of advisory
# freshness. It never substitutes for commit-time current-state validation.
CONTINUITY_MAX_AGE_SECONDS = 5
POLICY = "NATIVE-TREASURY-CONTINUITY-v1"
GATE_EFFECT = {"ALLOW": "VALID", "DENY": "REJECT", "HOLD": "HOLD", "ESCALATE": "ESCALATE"}


def _new_id() -> str:
    return "CONT-" + uuid4().hex


def evaluate_continuity_in_transaction(session: Session, authorization_id: str,
                                      config: BindingConfig, *, now: datetime,
                                      context: ExecutionContext | None = None,
                                      continuity_id_factory=_new_id) -> ContinuityResult:
    """Resolve and persist a check using the caller's existing transaction.

    M4 uses BEGIN IMMEDIATE. A later enforcement service must use the same
    transaction for fresh checks AND protected commit; a previous VALID
    record (even before valid_until) is never an authorization to mutate.
    """
    now = utc_time(now)
    row = session.get(AuthorizationRecord, authorization_id)
    if row is None:
        raise BindingFailure("AUTHORIZATION_NOT_FOUND", status=404)

    checks = {d: [] for d in DIMENSION_ORDER}
    changes = []
    current_refs = ()
    bound_refs = ()
    context_ref = None
    digest = None
    artifact_hash = None
    verified = False
    valid_until = None

    def add(dimension, effect, code):
        checks[dimension].append((effect, code))

    def change(dimension, code, bound=None, current=None):
        changes.append(MaterialChange(dimension=dimension, code=code,
                                      bound_record_id=bound, current_record_id=current))

    def finish():
        dimensions = tuple(
            DimensionResult(dimension=d, effect=max((effect for effect, _ in checks[d]), key=PRECEDENCE.get),
                            checked=True, reason_codes=tuple(code for _, code in checks[d]))
            if checks[d] else DimensionResult(dimension=d, effect="HOLD", checked=False,
                                               reason_codes=("NOT_EVALUATED",))
            for d in DIMENSION_ORDER)
        result = max((d.effect for d in dimensions), key=PRECEDENCE.get)
        record = ContinuityResult(
            schema_version="0.1", continuity_check_id=continuity_id_factory(),
            authorization_id=authorization_id, decision_id=row.decision_id, action_id=row.action_id,
            action_hash=digest, authorization_hash=artifact_hash,
            result=result, evaluated_at=now, continuity_policy=POLICY,
            historical_integrity_verified=verified, execution_context=context_ref,
            bound_state_refs=bound_refs, current_state_refs=current_refs,
            dimension_results=dimensions, material_changes=tuple(changes),
            reason_codes=tuple(dict.fromkeys(code for d in dimensions for code in d.reason_codes)),
            requires_commit_revalidation=True,
            valid_until=valid_until if result == "VALID" else None,
        )
        session.add(ContinuityRecord(continuity_check_id=record.continuity_check_id,
                                     authorization_id=authorization_id, action_id=row.action_id,
                                     result=record.result, payload_json=record.model_dump_json()))
        session.flush()
        return record

    # Historical integrity is a prerequisite. Do not interpret unverified
    # authorization payloads as current governance evidence.
    try:
        auth = load_integrity_authorization(session, authorization_id, config)
        action = load_action(session, auth.action_id)
        if (auth.action_hash != action_hash(action) or auth.actor_id != action.actor.actor_id
                or auth.action_type != action.action_type or auth.resource != resource_binding(action)):
            raise BindingFailure("ACTION_MISMATCH")
        verify_historical_link(session, auth, action)
    except (ActionNotFound, StoredActionInvalid):
        add("historical_proof", "REJECT", "ACTION_MISMATCH")
        return finish()
    except BindingFailure as exc:
        add("historical_proof", "REJECT", exc.code)
        return finish()

    verified = True
    bound_refs = auth.governance_state_refs
    digest = auth.action_hash
    artifact_hash = object_hash(auth)
    add("historical_proof", "VALID", "HISTORICAL_PROOF_VALID")
    add("action", "VALID", "EXACT_REGISTERED_ACTION_VALID")

    # Current state is independently loaded from authoritative heads, NOT
    # from the authorization snapshot nor from any caller-provided input.
    current, states = evaluate_snapshot(session, action, now, auth.decision_id)
    observed = {r.dimension: r for r in current.governance_state_refs}
    bound = {r.dimension: r for r in bound_refs}
    current_refs = tuple(
        ObservedStateRef(**r.model_dump(), usable=d in states,
                         state_hash=object_hash(states[d]) if d in states else None)
        for d, r in observed.items())
    for gate in current.gate_results:
        d = gate.dimension
        effect = GATE_EFFECT[gate.effect]
        for code in gate.reason_codes:
            # Explicitly expired standing/approval/delegation are invalid
            # rather than inherited from a historically valid authorization.
            if code in {"IDENTITY_EXPIRED", "APPROVAL_EXPIRED", "SCOPE_EXPIRED"}:
                effect = "REJECT"
            add(d, effect, code)

        if d not in states:
            # Availability/freshness loss is consequential even where a
            # historical record has not changed its ID.
            change(d, "CURRENT_STATE_UNRESOLVED", bound[d].record_id,
                   observed[d].record_id if d in observed else None)
            continue

        state = states[d]
        ref = observed[d]
        original = StateRef.model_validate(bound[d].model_dump(exclude={"state_hash"}))
        if ref != original or object_hash(state) != bound[d].state_hash:
            code = "GOVERNANCE_STATE_CHANGED"
            if d == "policy" and (state.value.policy_id, state.value.policy_version) != (auth.policy_id, auth.policy_version):
                code = "POLICY_VERSION_CHANGED"
            elif d == "risk" and state.value.status == "CRITICAL":
                code = "RISK_ESCALATED"
            elif d == "approval":
                code = "APPROVAL_STATE_CHANGED"
            change(d, code, bound[d].record_id, ref.record_id)
            # Fresh and otherwise acceptable revisions nevertheless require a
            # fresh evaluation/binding in this exact-assumptions profile.
            # Stale, invalid, uncertain or escalated revisions retain their
            # own outcome (do not turn CRITICAL risk into mere revalidation).
            add(d, "REVALIDATE" if effect == "VALID" else effect, code)

    # A correctly signed authorization cannot establish the standing of the
    # original mandate. Compare the independently resolved basis and grant
    # with the authority derivation actually bound into the artifact.
    for d in ("authority_basis", "authority"):
        if d in states:
            value = states[d].value
            if (value.principal_id, value.basis_id) != (auth.authority_principal_id, auth.authority_basis_id):
                add(d, "REJECT", "BOUND_AUTHORITY_BASIS_MISMATCH")
                change(d, "BOUND_AUTHORITY_BASIS_MISMATCH", bound[d].record_id, states[d].record_id)

    executor = states["executor"].value.executor_id if "executor" in states else None
    if executor is not None and executor != auth.executor_id:
        add("executor", "REJECT", "EXECUTOR_MISMATCH")
        change("executor", "EXECUTOR_MISMATCH", bound["executor"].record_id, states["executor"].record_id)

    # HTTP uses a server-resolved LOCAL SIMULATION, not proof of authenticated
    # caller identity. Future enforcement must supply trusted actual context.
    if context is None:
        context_ref = ContextRef(source="LOCAL_REGISTRY_SIMULATION", action_id=action.action_id,
                                 action_hash=digest, resource=resource_binding(action), executor_id=executor)
        if executor is None:
            add("execution_context", "HOLD", "EXECUTOR_CONTEXT_UNRESOLVED")
        elif executor != auth.executor_id:
            add("execution_context", "REJECT", "EXECUTOR_MISMATCH")
        else:
            add("execution_context", "VALID", "SIMULATED_EXECUTION_CONTEXT_MATCH")
    else:
        try:
            context = ExecutionContext.model_validate_json(context.model_dump_json(by_alias=True))
        except (ValueError, ValidationError) as exc:
            add("execution_context", "REJECT", "EXECUTION_CONTEXT_INVALID")
        else:
            context_ref = ContextRef(source="TRUSTED_INTERNAL_ADAPTER", action_id=context.action.action_id,
                                     action_hash=action_hash(context.action), resource=context.resource,
                                     executor_id=context.executor_id)
            add("execution_context", "VALID", "EXECUTION_CONTEXT_CHECKED")
            if context_ref.action_id != auth.action_id or context_ref.action_hash != digest:
                add("action", "REJECT", "ACTION_MISMATCH")
                change("action", "ACTION_MISMATCH")
            if context.resource != auth.resource or resource_binding(context.action) != auth.resource:
                add("execution_context", "REJECT", "RESOURCE_MISMATCH")
                change("execution_context", "RESOURCE_MISMATCH")
            if context.executor_id != auth.executor_id:
                add("execution_context", "REJECT", "EXECUTOR_MISMATCH")
                change("execution_context", "EXECUTOR_MISMATCH")

    if now < auth.issued_at:
        add("temporal_validity", "REJECT", "AUTHORIZATION_NOT_YET_VALID")
        change("temporal_validity", "AUTHORIZATION_NOT_YET_VALID")
    elif now >= auth.expires_at:
        add("temporal_validity", "REJECT", "AUTHORIZATION_EXPIRED")
        change("temporal_validity", "AUTHORIZATION_EXPIRED")
    else:
        add("temporal_validity", "VALID", "AUTHORIZATION_UNEXPIRED")

    try:
        _require_unused(session, authorization_id)
    except BindingFailure as exc:
        add("replay_state", "REJECT" if exc.code == "AUTHORIZATION_CONSUMED" else "HOLD", exc.code)
        change("replay_state", exc.code)
    else:
        add("replay_state", "VALID", "AUTHORIZATION_UNUSED")

    if len(states) == len(DIMENSIONS):
        valid_until = min(auth.expires_at, now + timedelta(seconds=CONTINUITY_MAX_AGE_SECONDS),
                          *(min(s.expires_at, s.updated_at + timedelta(seconds=MAX_AGE_SECONDS[d]))
                            for d, s in states.items()))
    return finish()


def evaluate_continuity(engine: Engine, authorization_id: str, config: BindingConfig, *,
                        clock: Clock = utc_now, context: ExecutionContext | None = None,
                        continuity_id_factory=_new_id) -> ContinuityResult:
    """Atomically resolve current local state and append a historical check."""
    with write_transaction(engine) as session:
        return evaluate_continuity_in_transaction(session, authorization_id, config, now=clock(),
                                                  context=context, continuity_id_factory=continuity_id_factory)
