"""M4 HTTP smoke test: VALID followed by a controlled governance-state change.

Run only against a fresh isolated local demo database with the same URL as
the running server. The operator publishes simulated evidence, not payment.
"""
import argparse
from urllib.error import HTTPError, URLError
from uuid import uuid4

from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from governance_control_plane.models.governance import GovernanceState
from governance_control_plane.repositories.database import (
    AuthorizationConsumptionRecord, ContinuityRecord, GovernanceStateRecord, create_database,
)
from governance_control_plane.repositories.governance import append_state, write_transaction
from governance_control_plane.scenarios.binding_demo import request, require, run_demo as run_binding_demo
from governance_control_plane.services.clock import utc_now

CASES = {
    "authority-revoked": ("authority_basis", {"status": "REVOKED"}, "REJECT", "AUTHORITY_BASIS_REVOKED"),
    "evidence-stale": ("evidence", {"status": "STALE"}, "HOLD", "EVIDENCE_STALE"),
    "policy-changed": ("policy", {"policy_version": 18}, "REVALIDATE", "POLICY_VERSION_CHANGED"),
    "risk-escalated": ("risk", {"status": "CRITICAL"}, "ESCALATE", "RISK_ESCALATED"),
}


def run_demo(database_url, port, case="authority-revoked"):
    base = f"http://127.0.0.1:{port}"
    _, health = request(base, "/health")
    require(health.get("milestone") == "M4", "M4 server required")
    authorization = run_binding_demo(database_url, port)
    auth_id = authorization["authorization_id"]
    path = f"/authorizations/{auth_id}/continuity"
    status, valid = request(base, path, "POST")
    require(status == 201 and valid["result"] == "VALID", "expected initial VALID continuity")
    require(valid["requires_commit_revalidation"], "VALID must not grant commit permission")
    print("7. Continuity: VALID", valid["continuity_check_id"], flush=True)

    dimension, updates, expected, reason = CASES[case]
    ref = next(r for r in authorization["governance_state_refs"] if r["dimension"] == dimension)
    engine = create_database(database_url)
    try:
        with write_transaction(engine) as session:
            check = session.get(ContinuityRecord, valid["continuity_check_id"])
            require(check is not None and check.authorization_id == auth_id,
                    "server continuity record not found in specified database")
            row = session.get(GovernanceStateRecord, ref["record_id"])
            require(row is not None, "bound state not found")
            state = GovernanceState.model_validate_json(row.payload_json)
            changed = state.model_copy(update={
                "record_id": "STATE-" + uuid4().hex,
                "version": state.version + 1,
                "updated_at": utc_now(),
                "value": state.value.model_copy(update=updates),
            })
            append_state(session, changed)
        print(f"8. Simulated change: {case}", flush=True)
        status, blocked = request(base, path, "POST")
        require(status == 201 and blocked["result"] == expected, f"expected {expected}, got {blocked['result']}")
        require(reason in blocked["reason_codes"], f"missing reason {reason}")
        require(blocked["historical_integrity_verified"], "historical proof should remain intact")
        require(blocked["authorization_hash"] == valid["authorization_hash"], "authorization changed")
        print(f"9. Continuity: {expected} ({reason})", blocked["continuity_check_id"], flush=True)
        print("   Historical authorization integrity: STILL VALID", flush=True)
        with Session(engine) as session:
            replay = session.get(AuthorizationConsumptionRecord, auth_id)
            require(replay is not None and not replay.consumed, "authorization unexpectedly consumed")
        print("PASS — current legitimacy changed; no payment executed or authorization consumed.", flush=True)
        return valid, blocked
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--case", choices=tuple(CASES), default="authority-revoked")
    args = parser.parse_args()
    try:
        run_demo(args.database_url, args.port, args.case)
    except HTTPError as exc:
        parser.exit(1, f"HTTP {exc.code}: {exc.read().decode(errors='replace')}\n")
    except (URLError, RuntimeError, ValueError, SQLAlchemyError) as exc:
        parser.exit(1, f"Demo failed: {exc}\n")


if __name__ == "__main__":
    main()
