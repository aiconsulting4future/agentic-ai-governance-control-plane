"""Explicit opt-in development fixture; never invoked by proposal registration.

The registry records are simulated trusted operator input, not real grants.
Seeding is insert-only and refuses to reset or refresh an existing state.
"""
import argparse
from datetime import timedelta
import os
from uuid import uuid4

from governance_control_plane.models.action import ActionContract
from governance_control_plane.models.governance import (
    Approval, Authority, AuthorityBasis, Capability, Evidence, Executor, GovernanceState,
    Identity, Policy, ProtectedResource, Risk, Scope, utc_time,
)
from governance_control_plane.repositories.database import create_database, initialize_database
from governance_control_plane.repositories.governance import SOURCES, _head, append_state, subject_for, write_transaction
from governance_control_plane.repositories.repositories import register_action
from governance_control_plane.scenarios.bank_transfer import bank_transfer_action
from governance_control_plane.security.canonicalization import action_hash
from governance_control_plane.services.clock import Clock, utc_now

PRINCIPAL = "Treasury-Manager-17"
BASIS = "TREASURY-MANDATE-01"
POLICY = "TREASURY-PAYMENTS"
EXECUTOR = "Payments-Service-Prod"


def fixture_states(action: ActionContract, now):
    """Build trusted test data. Noncanonical actions are for explicit tests only."""
    now = utc_time(now)
    digest = action_hash(action)
    values = (
        ("CAP-491", Capability(status="VALID")),
        ("ID-772", Identity(status="CURRENT", actor_type="ai_agent")),
        ("AUTHBASISSTATE-117", AuthorityBasis(status="CURRENT", principal_id=PRINCIPAL, basis_id=BASIS)),
        ("AUTH-9841", Authority(status="CURRENT", principal_id=PRINCIPAL, basis_id=BASIS)),
        ("EVD-225", Evidence(status="SUFFICIENT", action_hash=digest, invoice_approved=True,
                             beneficiary_verified=True, payment_unpaid=True)),
        ("SCP-773", Scope(status="IN_SCOPE", principal_id=PRINCIPAL, basis_id=BASIS,
                          maximum_minor=50_000_000, currency="INR", beneficiaries=("Vendor-ABC",))),
        ("TREASURY-PAYMENTS", Policy(status="SATISFIED", policy_id=POLICY, policy_version=17,
                                    maximum_minor=50_000_000, currency="INR")),
        ("RISK-442", Risk(status="HIGH", action_hash=digest)),
        ("EXECSTATE-001", Executor(status="ACTIVE", executor_id=EXECUTOR)),
        ("RESOURCESTATE-001", ProtectedResource(status="ACTIVE", currency="INR")),
    )

    def record(snapshot_id, value):
        return GovernanceState(record_id="STATE-" + uuid4().hex, snapshot_id=snapshot_id,
                               subject=subject_for(action, value.kind), value=value, version=1,
                               effective_at=now, updated_at=now, expires_at=now + timedelta(minutes=5),
                               source=SOURCES[value.kind], authoritative=True)

    records = [record(sid, value) for sid, value in values]
    records.append(record("APR-118", Approval(status="PRESENT", approval_id="APR-118", action_hash=digest,
                                               approver_id=PRINCIPAL, basis_id=BASIS, policy_id=POLICY,
                                               policy_version=17, assumptions=tuple(sorted(r.record_id for r in records)))))
    return tuple(records)


def seed_reference(engine, *, clock: Clock = utc_now):
    action = bank_transfer_action()
    # Exact registration is idempotent. No governance claim is added until the
    # separate atomic trusted publication succeeds.
    register_action(engine, action)
    with write_transaction(engine) as session:
        records = fixture_states(action, clock())
        if any(_head(session, s.subject, s.value.kind, authoritative) is not None
               for s in records for authoritative in (True, False)):
            raise ValueError("fixture state already exists; refusing to reset or refresh it")
        for state in records:
            append_state(session, state)
    return action.action_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.environ.get("GCP_DATABASE_URL", "sqlite:///instance/governance.db"))
    parser.add_argument("--seed-demo", action="store_true", required=True,
                        help="explicitly publish simulated governance state to a local development database")
    args = parser.parse_args()
    engine = create_database(args.database_url)
    try:
        initialize_database(engine)
        try:
            action_id = seed_reference(engine)
        except ValueError as exc:
            parser.exit(2, f"{exc}\n")
        print(f"Simulated trusted state seeded for {action_id}. Evaluate within 60 seconds.")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
