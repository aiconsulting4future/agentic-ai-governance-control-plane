"""Insert-only action registration through the application interface."""
from dataclasses import dataclass

from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from governance_control_plane.models.action import ActionContract
from governance_control_plane.repositories.database import ActionRecord
from governance_control_plane.security.canonicalization import action_hash, action_payload, canonical_json


class ActionConflict(Exception):
    """A registered identifier cannot silently refer to another proposal."""


@dataclass(frozen=True)
class RegisteredAction:
    action_id: str
    action_hash: str
    created: bool


def register_action(engine: Engine, action: ActionContract) -> RegisteredAction:
    payload = canonical_json(action_payload(action))
    digest = action_hash(action)
    with Session(engine) as session:
        try:
            session.add(ActionRecord(action_id=action.action_id, action_hash=digest, payload_json=payload))
            session.commit()
            return RegisteredAction(action.action_id, digest, True)
        except IntegrityError:
            session.rollback()
            existing = session.get(ActionRecord, action.action_id)
            if existing is None:
                raise
            if existing.payload_json != payload or existing.action_hash != digest:
                raise ActionConflict(action.action_id)
            return RegisteredAction(action.action_id, digest, False)
