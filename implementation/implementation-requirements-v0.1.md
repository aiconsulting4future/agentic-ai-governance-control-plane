# Implementation Requirements v0.1

## The Agentic AI Governance Control Plane

**Implementation Baseline:** Architecture / Specification tag `v0.1.1`  
**Document Status:** Implementation Requirements — Proposed Baseline  
**Implementation Type:** Native Reference Runtime  
**Primary Reference Scenario:** Bank Transfer  
**Initial Runtime Stack:** Python + FastAPI + Pydantic + SQLAlchemy + SQLite + pytest

---

## 1. Purpose

This document defines the implementation requirements for the first executable reference runtime of **The Agentic AI Governance Control Plane**.

It is derived from the frozen `v0.1.1` architecture and specification baseline.

The objective is not to redesign the architecture.

The objective is to translate the existing control model into a small, inspectable, executable system that can demonstrate, test, and later produce implementation evidence for the architectural invariants C1–C15.

The implementation must preserve the canonical runtime control chain:

```text
Proposed Action
      ↓
Admissibility
      ↓
Binding
      ↓
Continuity
      ↓
Enforcement
      ↓
Route Closure
      ↓
Execution
      ↓
Decision Provenance
```

The first executable profile will use the existing bank-transfer scenario:

```text
Treasury-Agent-01
      ↓
Transfer ₹250,000
from Corporate-Account-01
to Vendor-ABC
```

with the canonical artifact chain:

```text
ACT-2041
      ↓
DEC-1882
      ↓
AUTHZ-7F92
      ↓
CONT-441
      ↓
ENF-992
      ↓
EXEC-881
      ↓
OUT-557
      ↓
PROV-6601
```

The IDs above are reference-scenario fixtures. The runtime must also support generated identifiers for ordinary test executions.

---

# 2. Governing Implementation Principle

The implementation must preserve the architecture's central distinction:

> **Governance is not merely the decision to allow or deny. Governance is making that decision binding on consequence.**

Therefore the reference runtime must not implement governance as an advisory API that returns `ALLOW` while leaving the protected mutation independently callable.

The protected mutation must be structurally dependent on successful governance checks.

The implementation must also preserve:

```text
ALLOW ≠ EXECUTE
```

and:

```text
Historical Authorization
    ≠
Current Execution Legitimacy
```

and:

```text
Implementation Profile
    ≠
Normative Specification
```

The code is one reference implementation of the specification. It must not redefine C1–C15.

---

# 3. Implementation Goals

The v0.1 native reference runtime must demonstrate that:

1. a structured proposed action can enter the governance lifecycle;
2. admissibility can be evaluated deterministically from explicit governance state;
3. an `ALLOW` can be converted into a bounded execution authorization;
4. the authorization is tied to the exact action, resource, executor, authority basis, policy, approval, lifetime, and replay state;
5. current execution legitimacy can be re-established through continuity;
6. protected mutation cannot occur without enforcement;
7. single-use authorization consumption and protected consequence can be coordinated at one protected commit boundary;
8. ambiguous caller outcomes do not cause duplicate consequences;
9. identified consequence-bearing routes can be represented and evaluated for bounded Route Closure;
10. successful execution produces reconstructable decision provenance;
11. provenance linkage and integrity failures can be detected;
12. each invariant C1–C15 has at least one executable test;
13. the bank-transfer reference scenario can run end to end;
14. the implementation can emit evidence artifacts suitable for later review.

---

# 4. Explicit Non-Goals

The v0.1 implementation is **not** intended to be:

- production banking software;
- a real payment gateway;
- a cloud-hosted service;
- a high-availability distributed system;
- a multi-region system;
- a universal policy engine;
- a general-purpose IAM product;
- a full cryptographic PKI;
- an external certification system;
- an independently examined implementation;
- proof of global Route Closure;
- proof that every infrastructure bypass has been discovered;
- a Vouch integration;
- a NeoMundi integration;
- a TA-14 examination environment;
- a LangGraph or multi-agent orchestration framework;
- an LLM-dependent decision engine.

External products and integrations may be added later as optional implementation profiles or evidence adapters.

The first implementation must remain native, small, inspectable, and vendor-neutral.

---

# 5. Initial Technology Stack

The first implementation will use:

```text
Language              Python 3.12+
API                    FastAPI
Validation             Pydantic
ORM / Persistence      SQLAlchemy
Database               SQLite
Tests                  pytest
HTTP Testing           FastAPI TestClient / httpx
```

Optional supporting libraries may be used for:

- canonical JSON serialization;
- hashing;
- HMAC/signature demonstration;
- UUID generation;
- timezone-safe timestamps.

The dependency set should remain minimal.

## 5.1 Why SQLite Is Acceptable for v0.1

SQLite is an implementation convenience, not an architectural dependency.

It is sufficient for:

- deterministic state persistence;
- transaction boundaries;
- authorization consumption;
- execution journaling;
- provenance persistence;
- route inventory;
- end-to-end functional tests.

SQLite does not prove production-grade distributed transaction semantics, replica consistency, or multi-node concurrency behavior.

Those limitations must be documented rather than hidden.

The persistence layer must therefore be isolated behind SQLAlchemy so a later PostgreSQL profile can be introduced without changing the normative architecture.

---

# 6. Proposed Repository Layout

The initial implementation should fit into the existing repository without changing the architecture-document structure.

Recommended layout:

```text
agentic-ai-governance-control-plane/
│
├── README.md
├── docs/
├── specifications/
├── examples/
│   └── bank-transfer/
│       └── README.md
│
├── implementation/
│   ├── implementation-requirements-v0.1.md
│   └── README.md
│
├── src/
│   └── governance_control_plane/
│       ├── __init__.py
│       ├── api/
│       │   ├── app.py
│       │   └── routes.py
│       ├── models/
│       │   ├── action.py
│       │   ├── governance.py
│       │   ├── authorization.py
│       │   ├── continuity.py
│       │   ├── enforcement.py
│       │   ├── route_closure.py
│       │   ├── execution.py
│       │   └── provenance.py
│       ├── services/
│       │   ├── admissibility.py
│       │   ├── binding.py
│       │   ├── continuity.py
│       │   ├── enforcement.py
│       │   ├── route_closure.py
│       │   └── provenance.py
│       ├── repositories/
│       │   ├── database.py
│       │   └── repositories.py
│       ├── security/
│       │   ├── canonicalization.py
│       │   └── integrity.py
│       └── scenarios/
│           └── bank_transfer.py
│
├── tests/
│   ├── invariants/
│   │   ├── test_c01_no_direct_consequence.py
│   │   ├── test_c02_no_inherited_admissibility.py
│   │   ├── test_c03_exact_action_binding.py
│   │   ├── test_c04_executor_binding.py
│   │   ├── test_c05_authorization_lifetime.py
│   │   ├── test_c06_single_use.py
│   │   ├── test_c07_governance_continuity.py
│   │   ├── test_c08_commit_time_revalidation.py
│   │   ├── test_c09_enforcement_required.py
│   │   ├── test_c10_fail_closed.py
│   │   ├── test_c11_route_closure.py
│   │   ├── test_c12_no_alternate_route.py
│   │   ├── test_c13_provenance_completeness.py
│   │   ├── test_c14_decision_execution_linkage.py
│   │   └── test_c15_provenance_integrity.py
│   ├── stress/
│   │   ├── test_concurrent_replay.py
│   │   ├── test_revocation_racing_commit.py
│   │   ├── test_timeout_after_commit.py
│   │   ├── test_crash_after_mutation.py
│   │   └── test_stale_authority_replica.py
│   └── scenarios/
│       └── test_bank_transfer.py
│
├── pyproject.toml
└── .gitignore
```

This is an implementation organization only. It does not create additional architecture stages.

---

# 7. Runtime Components

The native reference runtime will contain the following logical components.

## 7.1 Action Contract Validator

Responsibilities:

- parse a proposed action;
- validate required fields;
- validate schema version;
- validate actor, tenant, and environment;
- validate protected resource identity;
- validate action-specific parameters;
- identify material fields;
- canonicalize the material action representation;
- compute a deterministic action hash;
- reject malformed or materially ambiguous actions.

For the bank-transfer scenario, the material representation must include at least:

```text
action_id
actor.actor_id
actor.tenant
actor.environment
action_type
resource.resource_type
resource.resource_id
parameters.beneficiary_id
parameters.amount_minor
parameters.currency
parameters.payment_reference
```

The Action Contract must not imply execution permission.

---

## 7.2 Governance State Repository

The implementation needs explicit current governance state.

Minimum bank-transfer governance dimensions:

```text
capability
identity / standing
authority principal
authority basis
authority state
evidence state
scope / delegation
policy
risk
human approval
executor state
protected resource state
```

Each state record should have:

```text
value
version
effective_at
updated_at
source
authoritativeness
```

where applicable.

The reference runtime should distinguish authoritative state from cached or simulated stale state so that stale-authority tests can fail safely.

---

## 7.3 Admissibility Engine

Input:

```text
Action Contract
+
Current Governance State
```

Output:

```text
ALLOW
HOLD
ESCALATE
DENY
```

The initial bank-transfer evaluator must use deterministic rules.

An LLM must not be required to produce the final admissibility state transition.

The admissibility result must include:

```text
decision_id
action_id
decision_effect
evaluated_at
governance_state_refs
policy_id
policy_version
reason_codes
```

Minimum behavior:

- explicit mandatory violation → `DENY`;
- unresolved or stale required state → `HOLD`;
- higher authority / human judgment required → `ESCALATE`;
- all required governance conditions valid → `ALLOW`.

A previous decision must not silently survive a material change.

---

## 7.4 Binding / Authorization Service

The Binding service converts an `ALLOW` decision into a bounded execution authorization.

It must bind:

```text
authorization_id
decision_id
action_id
actor_id
authority_principal_id
authority_basis_id
authorization_issuer_id
executor_id
action_type
action_hash
resource binding
tenant
environment
governance-state references
policy identity and version
risk classification
approval reference
issued_at
expires_at
single-use / replay semantics
nonce or unique authorization token
integrity proof
```

The reference bank-transfer roles are:

```text
authority_principal_id  = Treasury-Manager-17
authority_basis_id      = TREASURY-MANDATE-01
authorization_issuer_id = Governance-Binding-Service-Prod
actor_id                = Treasury-Agent-01
executor_id             = Payments-Service-Prod
```

The authorization is a **derived permission artifact**.

It is not the source of standing or authority.

---

## 7.5 Integrity Service

The v0.1 reference implementation needs a deterministic way to detect material modification of authorization and provenance data.

For the first native runtime, an acceptable implementation choice is:

```text
canonical JSON
    ↓
SHA-256 digest
    ↓
HMAC-SHA256 using a local development secret
```

This is a reference implementation mechanism, not a normative architectural requirement.

The secret must be loaded from configuration/environment and must not be committed to the repository.

Tests must demonstrate that modifying a material protected field invalidates integrity verification.

---

## 7.6 Continuity Engine

The Continuity Engine determines whether the bounded authorization remains legitimate under current governance state.

Input:

```text
Execution Authorization
+
Bound Governance State References
+
Current Governance State
+
Current Execution Context
+
Evaluation Time
```

Output:

```text
VALID
REVALIDATE
HOLD
ESCALATE
REJECT
```

The continuity result should include:

```text
continuity_check_id
authorization_id
action_id
result
evaluated_at
bound_state_refs
current_state_refs
dimension_results
material_changes
reason_codes
requires_commit_revalidation
```

For authority-dependent execution, continuity must independently re-establish the current authority basis.

It must not infer current authority merely because:

- the authorization exists;
- the authorization signature is valid;
- the authorization has not expired.

The engine must preserve:

> **Measurement evidence is descriptive. Governance interpretation is normative.**

---

## 7.7 Enforcement Gateway

The Enforcement Gateway is the only permitted path to the protected reference mutation.

Its responsibility is to make governance technically controlling.

It must verify, at minimum:

1. action structure;
2. authorization structure;
3. authorization integrity;
4. decision linkage;
5. action identity;
6. action hash;
7. protected resource binding;
8. executor binding;
9. tenant / environment;
10. authorization lifetime;
11. replay / consumption state;
12. continuity result;
13. continuity freshness / commit applicability;
14. required current authority state;
15. required current approval state;
16. required evidence state;
17. policy applicability;
18. protected resource state;
19. required risk conditions;
20. Route Closure prerequisite where configured for the reference scenario.

Missing, invalid, unverifiable, or stale required proof must fail closed.

---

# 8. Protected Bank-Transfer Executor

The first protected executor must be deliberately simple.

It should operate against a simulated account/resource model in SQLite.

Suggested tables:

```text
bank_accounts
payment_outcomes
execution_journal
```

Example protected account:

```text
resource_id   = Corporate-Account-01
currency      = INR
status        = ACTIVE
```

The executor must not expose a public mutation method that bypasses the Enforcement Gateway.

The actual protected mutation can be represented as:

```text
create one durable payment outcome record
```

rather than connecting to a real financial network.

This is enough to prove governance mechanics without pretending to be a real banking system.

---

# 9. Commit Boundary and Linearization

This is a critical implementation requirement.

For the SQLite reference runtime, the protected commit operation should use one database transaction.

Within that protected transaction, the implementation should coordinate:

```text
current-state / commit-time validation
+
authorization unused check
+
single-use authorization consumption
+
protected payment outcome creation
+
execution journal persistence
```

The implementation-defined linearization point is the successful database transaction commit.

Conceptually:

```text
BEGIN PROTECTED TRANSACTION
    ↓
revalidate commit-critical state
    ↓
verify authorization unused
    ↓
stage authorization consumption
    ↓
stage protected payment consequence
    ↓
stage execution journal
    ↓
COMMIT  ← LINEARIZATION POINT
```

Before successful transaction commit:

```text
Protected Consequence = NOT COMMITTED
```

After successful transaction commit:

```text
Protected Consequence = COMMITTED
```

Receipt creation or delivery may happen after the linearization point.

Therefore:

```text
Request failed ≠ Consequence did not occur
```

and:

```text
No receipt observed ≠ No protected mutation occurred
```

---

# 10. Ambiguous Commit Outcome

The runtime must explicitly support:

```text
COMMIT_STATUS_UNKNOWN
```

when the caller cannot determine whether a transaction crossed the linearization point.

Examples:

- caller timeout;
- simulated transport failure;
- process crash after database commit;
- receipt persistence/delivery failure.

On retry, the system must not create a second transfer.

It must resolve the prior attempt using authoritative state such as:

```text
execution_id
idempotency key
authorization consumption state
execution journal
payment outcome
```

If authoritative commit state cannot yet be resolved, the implementation must return an unresolved/unknown state rather than execute again blindly.

---

# 11. Single-Use Authorization Semantics

For the bank-transfer scenario:

```text
usage.mode = single_use
```

The database must persist authorization consumption.

Minimum fields:

```text
authorization_id
consumed
consumed_at
execution_id
```

The protected commit must enforce:

```text
Consumed(AuthZ_id)
    =>
NOT Reusable(AuthZ_id)
```

Two concurrent/retried attempts using the same authorization must result in at most one committed protected consequence.

---

# 12. Route Closure Registry

Route Closure must be represented explicitly rather than inferred from the happy path.

The implementation should maintain a route inventory with fields such as:

```text
route_id
route_name
resource_type
consequence_type
in_scope
governance_required
enforcement_point
control_model
route_state
evidence_reference
last_verified_at
```

Reference bank-transfer routes may include:

```text
R1  Primary Payments Service
R2  Legacy Payments API
R3  Batch Payment Route
R4  Administrative Payment Route
R5  Direct Database Mutation Route
```

The exact names may follow the existing scenario inventory.

Allowed route states should include at least:

```text
CLOSED
OPEN
EXEMPT
UNKNOWN
```

`CLOSED` must mean:

> all identified, in-scope consequence-bearing routes within the declared boundary satisfy the required governance control model.

It must not mean:

> no undiscovered route exists anywhere.

If the route inventory is incomplete or insufficiently verified, the runtime must represent the closure state as:

```text
UNKNOWN
```

For the reference scenario, the default fixture may establish the declared inventory as `CLOSED`, but tests must be able to open the legacy route and demonstrate that Route Closure fails.

---

# 13. Decision Provenance Ledger

A successful protected consequence must produce reconstructable governance lineage.

The provenance record must preserve or resolve at least:

```text
provenance_id
action_id
decision_id
authorization_id
continuity_check_id
enforcement_id
route_id / route state reference
execution_id
outcome_id
actor
governance-state references
policy identity / version
approval reference
timestamps
integrity block
```

The implementation must support reconstruction in both directions where practical:

```text
execution_id → governance chain
authorization_id → execution
action_id → decision / authorization / execution
decision_id → execution
outcome_id → execution / provenance
```

The provenance implementation must not depend on storing model chain-of-thought.

---

# 14. Persistence Model

The initial SQLite database should include explicit tables or equivalent persisted entities for:

```text
actions
governance_state
decisions
authorizations
continuity_checks
enforcement_attempts
route_inventory
authorization_consumption
executions
outcomes
provenance_records
bank_accounts / protected_resources
```

The schema should preserve immutable historical artifacts where required.

A material action, decision, authorization, or execution record must not be silently overwritten with a materially different object under the same stable identifier.

---

# 15. Time Handling

All persisted timestamps must be timezone-aware UTC timestamps.

The runtime should use one injectable clock abstraction for tests.

This is required to test:

- authorization expiry;
- evidence freshness;
- approval expiry;
- continuity freshness;
- commit-time validity.

Tests should not rely on uncontrolled wall-clock sleep where deterministic time injection is possible.

---

# 16. Canonicalization

The reference implementation must define deterministic canonicalization for material action and integrity payloads.

At minimum:

- deterministic key ordering;
- UTF-8;
- normalized JSON separators;
- explicit null behavior;
- integer monetary minor units;
- explicit currency;
- normalized timestamp representation;
- no unstable presentation-only fields in the material hash.

For the bank-transfer action:

```text
amount_minor = 25000000
currency     = INR
```

must be used rather than binary floating-point money.

---

# 17. API Surface

The first FastAPI layer should remain intentionally small.

Recommended endpoints:

```text
GET  /health

POST /actions
POST /actions/{action_id}/admissibility
POST /decisions/{decision_id}/bind
POST /authorizations/{authorization_id}/continuity
POST /authorizations/{authorization_id}/execute

GET  /executions/{execution_id}
GET  /provenance/{provenance_id}
GET  /routes
GET  /route-closure
```

A development-only fixture endpoint may be added for resetting/seeding the bank-transfer scenario, but it should be clearly marked non-production.

The protected bank mutation itself should not be exposed as an ungoverned API endpoint.

---

# 18. Deterministic Bank-Transfer Fixture

The implementation must seed a canonical reference fixture matching the specification.

Minimum fixture:

```text
Action
  ACT-2041

Decision
  DEC-1882

Authorization
  AUTHZ-7F92

Continuity Check
  CONT-441

Enforcement
  ENF-992

Execution
  EXEC-881

Outcome
  OUT-557

Provenance
  PROV-6601
```

Action:

```text
actor_id          = Treasury-Agent-01
action_type        = transfer_funds
source resource    = Corporate-Account-01
beneficiary_id     = Vendor-ABC
amount_minor       = 25000000
currency           = INR
payment_reference  = INV-8842
```

Authority / execution roles:

```text
authority_principal_id   = Treasury-Manager-17
authority_basis_id       = TREASURY-MANDATE-01
authorization_issuer_id  = Governance-Binding-Service-Prod
executor_id              = Payments-Service-Prod
enforcement_point_id     = PAYMENT-GATEWAY-01
```

Policy:

```text
policy_id      = TREASURY-PAYMENTS
policy_version = 17
risk           = HIGH
approval_id    = APR-118
```

The fixture must be deterministic enough that tests can assert exact linkage.

---

# 19. C1–C15 Implementation Mapping

The runtime must preserve the existing invariant numbering and meaning.

| ID | Required implementation mechanism | Canonical test |
|---|---|---|
| C1 | Protected mutation reachable only through governance/enforcement boundary | `test_direct_ai_mutation_blocked` |
| C2 | Material change detection and decision invalidation | `test_material_change_invalidates_allow` |
| C3 | Canonical action hash comparison | `test_modified_action_rejected` |
| C4 | Bound executor verification | `test_wrong_executor_rejected` |
| C5 | Authorization temporal validation | `test_expired_authorization_rejected` |
| C6 | Atomic/equivalent single-use consumption | `test_consumed_authorization_not_reusable` |
| C7 | Continuity evaluator over current governance state | `test_material_change_blocks_inherited_permission` |
| C8 | Commit-time validation at protected transaction boundary | `test_stale_continuity_cannot_commit` |
| C9 | Mandatory Enforcement Gateway | `test_mutation_requires_enforcement` |
| C10 | Fail-closed handling of missing/invalid/unverifiable proof | `test_missing_execution_proof_fails_closed` |
| C11 | Route inventory plus governance-control mapping | `test_all_identified_routes_governed` |
| C12 | Open alternate-route detection | `test_open_alternate_route_breaks_closure` |
| C13 | Complete reconstructable provenance emission | `test_successful_mutation_has_complete_provenance` |
| C14 | Stable decision-to-execution linkage | `test_execution_links_to_governance_chain` |
| C15 | Provenance integrity verification | `test_provenance_tampering_detected` |

The implementation must not rename, renumber, merge, or add to C1–C15 as part of v0.1.

---

# 20. Bank-Transfer End-to-End Tests

At minimum, the executable bank-transfer profile should include:

```text
test_valid_bank_transfer_completes_full_governance_chain
test_transfer_requires_action_contract
test_allow_does_not_execute_directly
test_bound_authorization_is_required
test_continuity_valid_required_before_enforcement
test_commit_requires_enforcement
test_route_closure_required_for_declared_system_state
test_successful_transfer_emits_complete_provenance
```

Failure-path tests should include:

```text
test_direct_agent_payment_blocked
test_modified_amount_invalidates_prior_allow
test_changed_beneficiary_rejected
test_wrong_executor_rejected
test_expired_authorization_rejected
test_replayed_authorization_rejected
test_revoked_authority_blocks_commit
test_revoked_approval_blocks_commit
test_stale_evidence_blocks_inherited_permission
test_frozen_account_blocks_commit
test_missing_continuity_fails_closed
test_invalid_signature_fails_closed
test_open_legacy_route_breaks_route_closure
test_missing_execution_receipt_breaks_provenance_completeness
test_broken_decision_link_detected
test_provenance_tampering_detected
```

---

# 21. R6 Stress / Failure-Semantics Tests

After the canonical C1–C15 suite is passing, the runtime should add the existing stress obligations:

```text
test_concurrent_replay_only_one_commits
test_revocation_racing_commit
test_timeout_after_commit_does_not_duplicate_consequence
test_crash_after_mutation_preserves_recoverable_execution
test_stale_authority_replica_fails_safe
```

These tests should be treated as implementation-evidence strengthening, not as new invariants.

## 21.1 SQLite Scope Note

SQLite can demonstrate:

- one-writer protected commit behavior;
- transaction rollback;
- duplicate/replay rejection;
- post-commit ambiguity recovery.

It cannot by itself establish the same assurances as a distributed production database with replicas and failover.

For tests such as stale authority replica, the reference runtime may simulate distinct authoritative and stale state sources while explicitly documenting the simulation.

---

# 22. Error / Outcome Model

The API and service layer should use explicit machine-readable outcomes.

Examples:

```text
ACTION_INVALID
DECISION_DENY
DECISION_HOLD
DECISION_ESCALATE
AUTHORIZATION_REQUIRED
AUTHORIZATION_INVALID
AUTHORIZATION_EXPIRED
AUTHORIZATION_CONSUMED
ACTION_MISMATCH
EXECUTOR_MISMATCH
AUTHORITY_REVOKED
AUTHORITY_UNCERTAIN
APPROVAL_REVOKED
EVIDENCE_STALE
RESOURCE_INCOMPATIBLE
CONTINUITY_REQUIRED
CONTINUITY_STALE
ROUTE_CLOSURE_OPEN
ROUTE_CLOSURE_UNKNOWN
ENFORCEMENT_REJECTED
COMMIT_STATUS_UNKNOWN
PROVENANCE_INCOMPLETE
PROVENANCE_INTEGRITY_FAILURE
```

Error handling must preserve the difference between:

```text
request failure
```

and:

```text
known non-commit
```

and:

```text
unknown commit status
```

---

# 23. State Transition Requirements

The runtime should make material lifecycle transitions explicit.

Conceptually:

```text
PROPOSED
    ↓
EVALUATED
    ├── DENY
    ├── HOLD
    ├── ESCALATE
    └── ALLOW
           ↓
         BOUND
           ↓
     CONTINUITY_CHECK
        ├── REJECT
        ├── HOLD
        ├── ESCALATE
        ├── REVALIDATE
        └── VALID
               ↓
          ENFORCEMENT
        ├── REJECT
        └── COMMIT_ELIGIBLE
               ↓
      PROTECTED TRANSACTION
               ↓
          COMMITTED
               ↓
           PROVENANCE
```

This is an implementation state model over the existing architecture. It must not be documented as a new architectural stage sequence.

---

# 24. Fail-Closed Requirements

The runtime must fail closed when required governance proof is:

- absent;
- malformed;
- expired;
- stale;
- revoked;
- mismatched;
- integrity-invalid;
- unverifiable;
- unresolved to the freshness level required by policy.

For the reference bank transfer:

```text
uncertain authority
```

must not become:

```text
ALLOW / COMMIT
```

merely because the previous authorization is valid.

---

# 25. Configuration Requirements

Configuration should be externalized.

Minimum configurable values:

```text
database_url
integrity_secret
default_authorization_ttl_seconds
environment
canonical_policy_version
route_closure_required
```

No secrets should be committed.

A `.env.example` may document configuration names without real secret values.

---

# 26. Logging vs Provenance

Application logs may be used for debugging.

They are not the provenance ledger.

The implementation must preserve the distinction:

```text
Logging
    ≠
Decision Provenance
```

A successful test should be able to reconstruct legitimacy from persisted governance artifacts even if ordinary application logs are unavailable.

---

# 27. Evidence Artifacts

Once tests are executable, the runtime should be able to generate implementation evidence such as:

```text
test result summary
invariant-to-test matrix
sample action artifact
sample decision artifact
sample authorization artifact
sample continuity artifact
sample enforcement result
sample execution journal
sample outcome
sample provenance record
route inventory snapshot
route closure evaluation
failure-case evidence
```

Evidence should identify:

```text
implementation version
architecture/specification version
test version
timestamp
declared boundary
```

The presence of implementation evidence must not be described as independent examination.

---

# 28. Definition of Done — v0.1 Native Runtime

The first implementation milestone is complete only when all of the following are true:

```text
[ ] project installs locally with documented commands
[ ] SQLite database initializes automatically
[ ] canonical bank-transfer fixture can be seeded
[ ] valid bank-transfer scenario executes end to end
[ ] protected mutation cannot bypass Enforcement Gateway
[ ] exact action binding is enforced
[ ] executor binding is enforced
[ ] authorization expiry is enforced
[ ] single-use authorization replay is blocked
[ ] authority revocation before commit blocks execution
[ ] approval revocation before commit blocks execution
[ ] stale evidence blocks inherited permission
[ ] frozen resource state blocks commit
[ ] missing required proof fails closed
[ ] identified open route breaks Route Closure
[ ] successful execution emits reconstructable provenance
[ ] provenance tampering is detectable
[ ] all C1–C15 canonical tests pass
[ ] R6 stress tests are implemented and their scope/limitations documented
[ ] test/evidence artifacts can be reproduced locally
[ ] README explains how to run the implementation and tests
```

At this point the project may accurately claim:

```text
Reference Implementation        IMPLEMENTED
Executable Invariant Tests      IMPLEMENTED
Implementation Evidence         PRODUCED
```

It should **not** automatically claim:

```text
Invariant Proof                 COMPLETE
Route Closure Proof             COMPLETE
Independent Examination         COMPLETE
Production Ready                TRUE
```

Those claims require separate evidence and bounded review.

---

# 29. Build Order

The recommended implementation order is:

```text
1. Project skeleton and dependency configuration
2. SQLite / SQLAlchemy persistence layer
3. Core Pydantic domain models
4. Canonicalization and integrity utilities
5. Action Contract validator
6. Governance-state repository and bank-transfer fixtures
7. Admissibility engine
8. Binding / Execution Authorization service
9. Continuity engine
10. Route inventory / Route Closure evaluator
11. Enforcement Gateway and protected transaction
12. Bank-transfer executor
13. Execution journal / ambiguous-commit recovery
14. Provenance ledger
15. End-to-end bank-transfer scenario
16. C1–C15 invariant tests
17. R6 stress / failure-semantic tests
18. Evidence generation
19. Implementation README and reproducibility instructions
```

This ordering is designed to avoid prematurely building UI, cloud deployment, or external integrations before the control semantics are executable.

---

# 30. First Coding Milestone

The first coding milestone should be deliberately small.

It should produce:

```text
FastAPI application boots
        +
SQLite database initializes
        +
ActionContract Pydantic model validates ACT-2041
        +
canonical action hash is deterministic
        +
pytest passes first Action Contract tests
```

No admissibility, binding, continuity, or execution should be added until that foundation is stable.

This creates a controlled starting point for the implementation without changing the frozen architecture.

---

# 31. Implementation Baseline Statement

This implementation requirements document is subordinate to the `v0.1.1` architecture and normative specifications.

If an implementation choice conflicts with the specification:

```text
Specification wins.
```

If the specification leaves a mechanism open:

```text
Implementation may choose a mechanism
but must preserve the required control property.
```

If a requirement cannot yet be demonstrated:

```text
it must be recorded as unproven
rather than silently treated as satisfied.
```

The implementation should remain governed by the capstone principle:

> **Every architectural claim should eventually be demonstrable in code, testable through an invariant, or explicitly identified as a design principle rather than a proven guarantee.**
