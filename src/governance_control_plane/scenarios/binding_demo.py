"""Opt-in local M3 HTTP smoke test against a fresh, isolated demo database.

Start the server first with the same database URL and a configured HMAC key.
This does not create a payment or consume an authorization.
"""
import argparse
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from governance_control_plane.repositories.database import DecisionRecord, create_database
from governance_control_plane.scenarios.bank_transfer import bank_transfer_payload
from governance_control_plane.scenarios.governance_fixture import seed_reference


def request(base, path, method="GET", data=None):
    body = None if data is None else json.dumps(data).encode()
    req = Request(base + path, data=body, method=method,
                  headers={"Content-Type": "application/json"} if body is not None else {})
    with urlopen(req, timeout=10) as res:
        return res.status, json.load(res)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def run_demo(database_url, port):
    base = f"http://127.0.0.1:{port}"
    status, health = request(base, "/health")
    require(status == 200 and health.get("milestone") in ("M3", "M4"), "M3 or M4 server required")
    print(f"1. Health: {health['milestone']} OK", flush=True)
    status, registration = request(base, "/actions", "POST", bank_transfer_payload())
    require(status in (200, 201) and registration["status"] == "STRUCTURALLY_VALID", "registration failed")
    print("2. Action registered:", registration["action_id"], flush=True)
    path = "/actions/ACT-2041/admissibility"
    status, hold = request(base, path, "POST")
    require(status == 201 and hold["decision_effect"] == "HOLD", "fresh unseeded demo database required")
    print("3. Before seeding: HOLD", flush=True)
    engine = create_database(database_url)
    try:
        # Verify the server and this process are using the same database before
        # publishing any simulated governance state.
        with Session(engine) as session:
            row = session.get(DecisionRecord, hold["decision_id"])
            require(row is not None and row.action_hash == hold["action_hash"],
                    "database URL does not match the running server")
        seed_reference(engine)
    finally:
        engine.dispose()
    status, allowed = request(base, path, "POST")
    require(status == 201 and allowed["decision_effect"] == "ALLOW", "expected ALLOW with seeded state")
    print("4. After seeding: ALLOW", allowed["decision_id"], flush=True)
    bind_path = f"/decisions/{allowed['decision_id']}/bind"
    status, authorization = request(base, bind_path, "POST")
    require(status == 201 and authorization["usage"]["mode"] == "single_use", "binding failed")
    print("5. BOUND:", authorization["authorization_id"], flush=True)
    print("   Hash:", authorization["action_hash"], flush=True)
    print("   Executor:", authorization["executor_id"], flush=True)
    print("   Expires:", authorization["expires_at"], flush=True)
    status, repeat = request(base, bind_path, "POST")
    require(status == 200 and repeat == authorization, "repeat binding must return the same artifact")
    print("6. Repeat bind: same authorization (HTTP 200)", flush=True)
    print("PASS — no payment executed and authorization not consumed.", flush=True)
    return authorization


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True, help="same fresh file-backed SQLite URL as the server")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    try:
        run_demo(args.database_url, args.port)
    except HTTPError as exc:
        parser.exit(1, f"HTTP {exc.code}: {exc.read().decode(errors='replace')}\n")
    except (URLError, RuntimeError, ValueError, SQLAlchemyError) as exc:
        parser.exit(1, f"Demo failed: {exc}\n")


if __name__ == "__main__":
    main()
