"""M2 local API: proposal registration and deterministic admissibility."""
from contextlib import asynccontextmanager
import json
import os
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from governance_control_plane.models.action import ActionContract
from governance_control_plane.models.governance import Decision
from governance_control_plane.services.admissibility import ActionNotFound, StoredActionInvalid, evaluate_action
from governance_control_plane.services.clock import Clock, utc_now
from governance_control_plane.repositories.database import create_database, initialize_database
from governance_control_plane.repositories.repositories import ActionConflict, register_action


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError(f"non-finite JSON number: {value}")


async def reject_ambiguous_json(request: Request) -> None:
    try:
        json.loads(await request.body(), object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise HTTPException(status_code=422, detail="AMBIGUOUS_OR_INVALID_JSON") from exc


class ActionRegistration(BaseModel):
    action_id: str
    action_hash: str
    status: Literal["STRUCTURALLY_VALID"] = "STRUCTURALLY_VALID"
    created: bool


def create_app(database_url: str | None = None, *, clock: Clock = utc_now) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = create_database(database_url or os.environ.get("GCP_DATABASE_URL", "sqlite:///instance/governance.db"))
        try:
            initialize_database(engine)
            app.state.engine = engine
            yield
        finally:
            engine.dispose()

    application = FastAPI(title="Agentic AI Governance Control Plane — M2", version="0.2.0.dev2", lifespan=lifespan)

    @application.get("/health")
    def health(request: Request):
        with request.app.state.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return {"status": "ok", "milestone": "M2"}

    @application.post("/actions", status_code=201, response_model=ActionRegistration,
                      dependencies=[Depends(reject_ambiguous_json)])
    def submit_action(action: ActionContract, request: Request, response: Response):
        try:
            registered = register_action(request.app.state.engine, action)
        except ActionConflict as exc:
            raise HTTPException(status_code=409, detail="ACTION_ID_CONFLICT") from exc
        if not registered.created:
            response.status_code = 200
        return ActionRegistration(action_id=registered.action_id, action_hash=registered.action_hash,
                                  created=registered.created)

    async def reject_evaluation_body(request: Request) -> None:
        if await request.body():
            raise HTTPException(status_code=422, detail="GOVERNANCE_STATE_MUST_BE_RESOLVED_SERVER_SIDE")

    @application.post("/actions/{action_id}/admissibility", status_code=201, response_model=Decision,
                      dependencies=[Depends(reject_evaluation_body)])
    def admissibility(action_id: str, request: Request):
        try:
            return evaluate_action(request.app.state.engine, action_id, clock=clock)
        except ActionNotFound as exc:
            raise HTTPException(status_code=404, detail="ACTION_NOT_FOUND") from exc
        except StoredActionInvalid as exc:
            raise HTTPException(status_code=409, detail="STORED_ACTION_INVALID") from exc
        except SQLAlchemyError as exc:
            raise HTTPException(status_code=503, detail="GOVERNANCE_STATE_UNAVAILABLE") from exc

    return application


app = create_app()
