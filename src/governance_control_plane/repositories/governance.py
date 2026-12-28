"""Trusted local state publication and current-state resolution.

State is appended, never overwritten. Only the authoritative stream for a
subject/dimension can satisfy a gate. An unusable head never falls back to an
older apparently valid version (or to a cached record).
"""
from contextlib import contextmanager
from datetime import datetime, timedelta
import hashlib

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from governance_control_plane.models.action import ActionContract
from governance_control_plane.models.governance import (
    DIMENSIONS, Dimension, GovernanceState, StateRef, Subject,
)
from governance_control_plane.repositories.database import GovernanceStateRecord
from governance_control_plane.security.canonicalization import action_hash, canonical_json

# Local simulation trust configuration, not an external authentication system.
SOURCES = {
    "capability": "CAPABILITY-REGISTRY", "identity": "STANDING-REGISTRY",
    "authority_basis": "MANDATE-REGISTRY", "authority": "DELEGATION-REGISTRY",
    "evidence": "PAYABLES-REGISTRY", "scope": "SCOPE-REGISTRY",
    "policy": "POLICY-REGISTRY", "risk": "RISK-REGISTRY",
    "approval": "APPROVAL-REGISTRY", "executor": "EXECUTOR-REGISTRY",
    "resource": "RESOURCE-REGISTRY",
}
# Demonstration freshness ceilings; expiry may shorten these windows.
MAX_AGE_SECONDS = {d: 300 for d in DIMENSIONS}
MAX_AGE_SECONDS.update(authority=60, authority_basis=60, approval=120)
EXACT_ACTION = frozenset(("evidence", "risk", "approval"))


def subject_for(action: ActionContract, dimension: Dimension) -> Subject:
    return Subject(tenant=action.actor.tenant, environment=action.actor.environment,
                   actor_id=action.actor.actor_id, action_type=action.action_type,
                   resource_type=action.resource.resource_type, resource_id=action.resource.resource_id,
                   action_hash=action_hash(action) if dimension in EXACT_ACTION else None)


def subject_key(subject: Subject) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(subject.model_dump(mode="json")).encode()).hexdigest()


@contextmanager
def write_transaction(engine: Engine):
    # Serialize trusted state publication and snapshot+decision persistence in
    # SQLite. This is not the later protected consequence/commit boundary.
    with Session(engine) as session:
        session.execute(text("BEGIN IMMEDIATE"))
        try:
            yield session
            session.commit()
        except BaseException:
            session.rollback()
            raise


def _head(session: Session, subject: Subject, dimension: Dimension, authoritative: bool):
    return session.scalars(select(GovernanceStateRecord).where(
        GovernanceStateRecord.subject_key == subject_key(subject),
        GovernanceStateRecord.dimension == dimension,
        GovernanceStateRecord.authoritative == authoritative,
    ).order_by(GovernanceStateRecord.version.desc()).limit(1)).first()


def append_state(session: Session, state: GovernanceState) -> None:
    """Trusted operator/adapter only; caller must hold write_transaction."""
    # Revalidate even instances built via Pydantic's unchecked model_copy.
    state = GovernanceState.model_validate_json(state.model_dump_json())
    dimension = state.value.kind
    if (state.subject.action_hash is not None) != (dimension in EXACT_ACTION):
        raise ValueError("invalid subject granularity")
    if state.authoritative and state.source != SOURCES[dimension]:
        raise ValueError("unrecognized authoritative source")
    prior = _head(session, state.subject, dimension, state.authoritative)
    if prior is not None and state.version <= prior.version:
        raise ValueError("state version must increase")
    session.add(GovernanceStateRecord(record_id=state.record_id, subject_key=subject_key(state.subject),
                                      dimension=dimension, authoritative=state.authoritative,
                                      version=state.version, payload_json=state.model_dump_json()))
    session.flush()


def reference(state: GovernanceState) -> StateRef:
    return StateRef(dimension=state.value.kind, record_id=state.record_id, snapshot_id=state.snapshot_id,
                    version=state.version, source=state.source, authoritative=state.authoritative,
                    updated_at=state.updated_at, expires_at=state.expires_at)


def resolve(session: Session, action: ActionContract, dimension: Dimension, now: datetime):
    """Return (usable state, observed ref, unresolved reason)."""
    subject = subject_for(action, dimension)
    row = _head(session, subject, dimension, True)
    if row is None:
        cached = _head(session, subject, dimension, False)
        return None, None, "NON_AUTHORITATIVE" if cached is not None else "MISSING"
    try:
        state = GovernanceState.model_validate_json(row.payload_json)
    except (ValidationError, ValueError):
        return None, None, "MALFORMED"
    if (state.subject != subject or state.value.kind != dimension or state.record_id != row.record_id
            or state.version != row.version or not state.authoritative or state.source != SOURCES[dimension]):
        return None, None, "UNVERIFIABLE"
    ref = reference(state)
    if now < state.effective_at or now < state.updated_at:
        return None, ref, "FUTURE"
    if now >= state.expires_at or now - state.updated_at >= timedelta(seconds=MAX_AGE_SECONDS[dimension]):
        return None, ref, "STALE"
    return state, ref, None
