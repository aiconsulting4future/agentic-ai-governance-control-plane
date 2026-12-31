import json

from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from governance_control_plane.api.app import create_app
from governance_control_plane.repositories.database import ActionRecord
from governance_control_plane.scenarios.bank_transfer import bank_transfer_action, bank_transfer_payload
from governance_control_plane.security.canonicalization import action_hash


def test_health_and_initialization(tmp_path):
    db = tmp_path / "nested" / "runtime.db"
    with TestClient(create_app(f"sqlite:///{db}")) as client:
        assert client.get("/health").json() == {"status": "ok", "milestone": "M4"}
        assert inspect(client.app.state.engine).get_table_names() == ["actions", "authorization_consumption", "authorizations", "continuity_checks", "decisions", "governance_state"]
        assert db.is_file()


def test_register_and_reopen(tmp_path):
    url = f"sqlite:///{tmp_path / 'runtime.db'}"
    with TestClient(create_app(url)) as client:
        response = client.post("/actions", json=bank_transfer_payload())
        assert response.status_code == 201
        assert response.json() == {"action_id": "ACT-2041", "action_hash": action_hash(bank_transfer_action()),
                                   "status": "STRUCTURALLY_VALID", "created": True}
    with TestClient(create_app(url)) as client:
        response = client.post("/actions", json=bank_transfer_payload())
        assert response.status_code == 200
        assert response.json()["created"] is False
        with Session(client.app.state.engine) as session:
            rows = session.scalars(select(ActionRecord)).all()
            assert len(rows) == 1
            assert json.loads(rows[0].payload_json)["parameters"]["amount_minor"] == 25_000_000


def test_reused_action_id_cannot_overwrite(tmp_path):
    with TestClient(create_app(f"sqlite:///{tmp_path / 'runtime.db'}")) as client:
        assert client.post("/actions", json=bank_transfer_payload()).status_code == 201
        data = bank_transfer_payload()
        data["parameters"]["amount_minor"] = 1
        response = client.post("/actions", json=data)
        assert response.status_code == 409
        assert response.json()["detail"] == "ACTION_ID_CONFLICT"
        with Session(client.app.state.engine) as session:
            row = session.get(ActionRecord, "ACT-2041")
            assert row.action_hash == action_hash(bank_transfer_action())
            assert json.loads(row.payload_json)["parameters"]["amount_minor"] == 25_000_000


def test_invalid_proposal_not_persisted(tmp_path):
    with TestClient(create_app(f"sqlite:///{tmp_path / 'runtime.db'}")) as client:
        data = bank_transfer_payload()
        data["parameters"]["amount_minor"] = True
        assert client.post("/actions", json=data).status_code == 422
        with Session(client.app.state.engine) as session:
            assert session.scalars(select(ActionRecord)).all() == []


def test_duplicate_json_key_rejected(tmp_path):
    with TestClient(create_app(f"sqlite:///{tmp_path / 'runtime.db'}")) as client:
        raw = json.dumps(bank_transfer_payload()).replace('"amount_minor": 25000000', '"amount_minor": 1, "amount_minor": 25000000')
        response = client.post("/actions", content=raw, headers={"Content-Type": "application/json"})
        assert response.status_code == 422
        assert response.json()["detail"] == "AMBIGUOUS_OR_INVALID_JSON"
        with Session(client.app.state.engine) as session:
            assert session.scalars(select(ActionRecord)).all() == []


def test_no_execution_endpoint_in_m4(tmp_path):
    with TestClient(create_app(f"sqlite:///{tmp_path / 'runtime.db'}")) as client:
        assert client.post("/authorizations/anything/execute", json={}).status_code == 404
        assert set(client.get("/openapi.json").json()["paths"]) == {"/health", "/actions", "/actions/{action_id}/admissibility", "/decisions/{decision_id}/bind", "/authorizations/{authorization_id}/continuity"}
