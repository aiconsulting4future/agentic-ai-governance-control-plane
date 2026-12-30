"""Deterministic admissibility over trusted, freshly resolved state.

A decision is a historical observation, not an execution authorization.
"""
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from governance_control_plane.models.action import ActionContract
from governance_control_plane.models.governance import DIMENSIONS, Decision, GateResult, utc_time
from governance_control_plane.repositories.database import ActionRecord, DecisionRecord
from governance_control_plane.repositories.governance import resolve, write_transaction
from governance_control_plane.security.canonicalization import action_hash
from governance_control_plane.services.clock import Clock, utc_now


class ActionNotFound(Exception):
    pass


class StoredActionInvalid(Exception):
    pass


# Explicit status classifications for the native profile. All checks run;
# priority is independent of gate order.
STATUS_EFFECT = {
    "capability": {"VALID": "ALLOW", "INSUFFICIENT": "DENY", "DEGRADED": "HOLD", "INVALID": "DENY"},
    "identity": {"CURRENT": "ALLOW", "UNCERTAIN": "HOLD", "EXPIRED": "HOLD", "REVOKED": "DENY"},
    "authority_basis": {"CURRENT": "ALLOW", "WEAKENED": "ESCALATE", "UNCERTAIN": "HOLD", "ABSENT": "DENY", "REVOKED": "DENY"},
    "authority": {"CURRENT": "ALLOW", "WEAKENED": "ESCALATE", "UNCERTAIN": "HOLD", "ABSENT": "DENY", "REVOKED": "DENY"},
    "evidence": {"SUFFICIENT": "ALLOW", "STALE": "HOLD", "CONFLICTED": "HOLD", "INCOMPLETE": "HOLD", "INVALID": "DENY"},
    "scope": {"IN_SCOPE": "ALLOW", "PARTIAL": "ESCALATE", "OUT_OF_SCOPE": "DENY", "EXPIRED": "HOLD"},
    "policy": {"SATISFIED": "ALLOW", "CONDITIONAL": "ESCALATE", "VIOLATED": "DENY", "UNRESOLVED": "HOLD"},
    "risk": {"LOW": "HOLD", "MODERATE": "HOLD", "HIGH": "ALLOW", "CRITICAL": "ESCALATE", "UNRESOLVED": "HOLD"},
    "approval": {"NOT_REQUIRED": "ESCALATE", "PRESENT": "ALLOW", "PENDING": "ESCALATE", "EXPIRED": "HOLD", "REVOKED": "DENY"},
    "executor": {"ACTIVE": "ALLOW", "SUSPENDED": "DENY", "UNKNOWN": "HOLD"},
    "resource": {"ACTIVE": "ALLOW", "FROZEN": "DENY", "CLOSED": "DENY", "UNKNOWN": "HOLD"},
}
PRIORITY = {"ALLOW": 0, "ESCALATE": 1, "HOLD": 2, "DENY": 3}


def _new_decision_id() -> str:
    return "DEC-" + uuid4().hex


def load_action(session: Session, action_id: str) -> ActionContract:
    """Load the exact registered action and verify its material digest."""
    row = session.get(ActionRecord, action_id)
    if row is None:
        raise ActionNotFound(action_id)
    try:
        action = ActionContract.model_validate_json(row.payload_json)
    except (ValidationError, ValueError) as exc:
        raise StoredActionInvalid(action_id) from exc
    digest = action_hash(action)
    if action.action_id != action_id or row.action_hash != digest:
        raise StoredActionInvalid(action_id)

    return action


def evaluate_snapshot(session: Session, action: ActionContract, now, decision_id: str):
    """Evaluate current heads under the caller's transaction, without persisting."""
    now = utc_time(now)
    action_id = action.action_id
    digest = action_hash(action)
    refs = []
    states = {}
    checks = {d: [] for d in DIMENSIONS}

    def add(dimension, effect, code):
        checks[dimension].append((effect, code))

    for dimension in DIMENSIONS:
        state, ref, problem = resolve(session, action, dimension, now)
        if ref is not None:
            refs.append(ref)
        if problem is not None:
            add(dimension, "HOLD", f"{dimension.upper()}_STATE_{problem}")
            continue
        states[dimension] = state
        add(dimension, STATUS_EFFECT[dimension][state.value.status],
            f"{dimension.upper()}_{state.value.status}")

    values = {d: state.value for d, state in states.items()}
    identity = values.get("identity")
    basis = values.get("authority_basis")
    authority = values.get("authority")
    evidence = values.get("evidence")
    scope = values.get("scope")
    policy = values.get("policy")
    risk = values.get("risk")
    approval = values.get("approval")
    executor = values.get("executor")
    resource = values.get("resource")

    if identity and identity.actor_type != action.actor.actor_type:
        add("identity", "DENY", "ACTOR_TYPE_MISMATCH")
    if authority and basis and (authority.principal_id, authority.basis_id) != (basis.principal_id, basis.basis_id):
        add("authority", "DENY", "AUTHORITY_BASIS_MISMATCH")
    if scope:
        if authority and (scope.principal_id, scope.basis_id) != (authority.principal_id, authority.basis_id):
            add("scope", "DENY", "DELEGATION_BASIS_MISMATCH")
        if (action.parameters.amount_minor > scope.maximum_minor or action.parameters.currency != scope.currency
                or action.parameters.beneficiary_id not in scope.beneficiaries):
            add("scope", "DENY", "ACTION_OUTSIDE_DELEGATION")
    if evidence:
        if evidence.action_hash != digest:
            add("evidence", "DENY", "EVIDENCE_ACTION_MISMATCH")
        if evidence.status == "SUFFICIENT" and not (evidence.invoice_approved and evidence.beneficiary_verified and evidence.payment_unpaid):
            add("evidence", "DENY", "MANDATORY_PAYMENT_EVIDENCE_VIOLATION")
    if policy:
        if policy.policy_id != "TREASURY-PAYMENTS":
            add("policy", "HOLD", "UNSUPPORTED_POLICY")
        if action.parameters.amount_minor > policy.maximum_minor or action.parameters.currency != policy.currency:
            add("policy", "DENY", "POLICY_PAYMENT_LIMIT_VIOLATION")
    if resource and resource.currency != action.parameters.currency:
        add("resource", "DENY", "RESOURCE_CURRENCY_MISMATCH")
    if risk:
        if risk.action_hash != digest:
            add("risk", "DENY", "RISK_ACTION_MISMATCH")
        # In this narrow profile all transfers are treated at least HIGH
        # regardless of the agent's self-declared consequence metadata.
        if risk.status in {"LOW", "MODERATE"}:
            add("risk", "HOLD", "RISK_BELOW_PROFILE_MINIMUM")
    if approval and approval.status == "PRESENT":
        if approval.action_hash != digest:
            add("approval", "DENY", "APPROVAL_ACTION_MISMATCH")
        if authority and (approval.approver_id, approval.basis_id) != (authority.principal_id, authority.basis_id):
            add("approval", "DENY", "APPROVER_AUTHORITY_MISMATCH")
        if policy and (approval.policy_id, approval.policy_version) != (policy.policy_id, policy.policy_version):
            add("approval", "ESCALATE", "APPROVAL_POLICY_CHANGED")
        if len(states) == len(DIMENSIONS):
            current = {s.record_id for d, s in states.items() if d != "approval"}
            if set(approval.assumptions) != current or len(approval.assumptions) != len(current):
                add("approval", "ESCALATE", "APPROVAL_ASSUMPTIONS_CHANGED")

    gates = tuple(GateResult(dimension=d,
                             effect=max((effect for effect, _ in checks[d]), key=PRIORITY.get),
                             reason_codes=tuple(code for _, code in checks[d])) for d in DIMENSIONS)
    effect = max((g.effect for g in gates), key=PRIORITY.get)
    decision = Decision(
        decision_id=decision_id, action_id=action_id, action_hash=digest,
        decision_effect=effect, evaluated_at=now, governance_state_refs=tuple(refs),
        policy_id=policy.policy_id if policy else None,
        policy_version=policy.policy_version if policy else None,
        authority_principal_id=authority.principal_id if authority else None,
        authority_basis_id=authority.basis_id if authority else None,
        executor_id=executor.executor_id if executor else None,
        risk_classification=risk.status if risk else None,
        approval_id=approval.approval_id if approval else None,
        gate_results=gates, reason_codes=tuple(code for g in gates for code in g.reason_codes),
        eligible_for_binding=effect == "ALLOW",
    )
    return decision, states


def evaluate_action(engine: Engine, action_id: str, *, clock: Clock = utc_now,
                    decision_id_factory=_new_decision_id) -> Decision:
    """Resolve, evaluate and persist a fresh decision in one SQLite transaction."""
    with write_transaction(engine) as session:
        action = load_action(session, action_id)
        decision, _ = evaluate_snapshot(session, action, clock(), decision_id_factory())
        session.add(DecisionRecord(decision_id=decision.decision_id, action_id=action_id,
                                   action_hash=decision.action_hash, payload_json=decision.model_dump_json()))
        session.flush()
        return decision
