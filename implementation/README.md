# Native Reference Runtime — M2: Governance State and Admissibility

**Status:** Development milestone; not an end-to-end governance implementation.
**Architecture baseline:** `v0.1.1`; requirements commit `60b390d7475746cbd5b961fea9a054cdf5d32fbf`.
**Implementation baseline:** M1 (commit `2e4e79c`, as reported in the repository screenshot).
**Package version:** `0.2.0.dev2` (development version, not a release tag).

The native runtime follows the [Implementation Requirements](implementation-requirements-v0.1.md), [Action Contract](../specifications/action-contract.md), [Runtime Admissibility](../docs/03-runtime-admissibility.md), and [Bank-Transfer Scenario](../examples/bank-transfer/README.md). No architecture/specification documents are replaced.

## Run locally

From the repository root, using Python 3.12+:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
python -m pytest -q
```

An existing M1 virtual environment may be reused. Existing M1 action rows and hashes remain unchanged; SQLAlchemy creates the two new tables automatically. No destructive migration is required.

### Start API without governance state

```bash
python -m uvicorn governance_control_plane.api.app:app --host 127.0.0.1 --port 8000
```

The default database is `instance/governance.db` (ignored by Git). Configure `GCP_DATABASE_URL` to select a different file-backed SQLite database. This is a local demonstration without authentication; **do not expose the service beyond localhost**.

- `GET /health` — M2 database-backed health check.
- `GET /docs` — Swagger.
- `POST /actions` — structural validation and immutable registration.
- `POST /actions/{action_id}/admissibility` — resolve current state and persist a new historical decision. No request body. All four evaluated outcomes return HTTP 201 because a decision record is created, not because an action is approved.

Register the canonical action in a second terminal using the activated virtual environment:

```bash
python -m governance_control_plane.scenarios.bank_transfer | \
  curl -sS -X POST http://127.0.0.1:8000/actions \
    -H 'Content-Type: application/json' --data-binary @-

curl -sS -X POST http://127.0.0.1:8000/actions/ACT-2041/admissibility | python -m json.tool
```

With no governance state, the result is `HOLD`; registering an action does not provision its authority.

### Opt-in, isolated happy-path fixture

For an isolated, single-terminal smoke test, run from the repository root (virtual environment active):

```bash
demo_dir=$(mktemp -d)
export GCP_DATABASE_URL="sqlite:///$demo_dir/governance.db"
python -m governance_control_plane.scenarios.governance_fixture --seed-demo
python - <<'PY'
from os import environ
from governance_control_plane.repositories.database import create_database
from governance_control_plane.services.admissibility import evaluate_action
engine = create_database(environ["GCP_DATABASE_URL"])
try:
    print(evaluate_action(engine, "ACT-2041").model_dump_json(indent=2))
finally:
    engine.dispose()
PY
```

This seeds **simulated** local trusted state for the exact canonical action and evaluates it immediately. Expected result: `ALLOW`, `eligible_for_binding: true`, with 11 governance-state references, policy `TREASURY-PAYMENTS` v17, approval `APR-118`, and separate authority principal, basis and executor. The ordinary decision ID is generated; the deterministic regression test supplies the example `DEC-1882`.

The fixture has a 60-second authority freshness ceiling. A later evaluation will return `HOLD`; no automatic renewal occurs. Seeding refuses to reset or refresh existing registry state. Use a **new isolated demo database** for another run; do not delete an existing working database. The CLI is trusted operator tooling, not connected to HTTP and not a real mandate/approval issuer.

## M1 foundation retained

- First profile: `treasury/transfer_funds` using Action Contract section 21, including schema version and payment reference. No new action fields are required.
- All execution identifiers are bounded case-sensitive ASCII. Money uses positive integer minor units in signed 64-bit range. Currency is a three-letter code; the native treasury rules further restrict the canonical fixture to INR.
- Schema-owned materiality, deterministic full-action hash (excluding display label), UTC microsecond timestamps, explicit nulls and normalized field ordering are unchanged. This format is native, not an RFC 8785 or cross-language standard.
- The expected ACT-2041 digest remains:

  ```text
  sha256:5fd4689c4e3fc839c693074e826d5a6b29dd7eff040d4377de79647be1ddcf4c
  ```

- Registration is insert-only: HTTP 201 for new, 200 for exact normalized repeat, 409 for reused ID with different payload (including changed display label); invalid input or duplicate JSON keys return 422. Registration is not identity, authority or admissibility verification.

## M2 state model

`GovernanceState` records include an immutable record ID, scenario snapshot ID, typed value, subject, version, effective time, update time, expiration, source and authoritativeness. `governance_state` and `decisions` are new tables.

This bounded local profile scopes registry records by the exact tenant, environment, actor, action type and resource. Evidence, risk, and approval are additionally scoped by the exact action hash. This is intentionally a single-delegation profile: broader identity/mandate/resource registries and revocation fan-out across multiple subjects are future work, not established properties of M2.

The profile uses the following separately resolved state dimensions:

| Dimension | Native rule / reference |
|---|---|
| Capability | Validator status (CAP-491); no inference from capability to authority |
| Identity/standing | Current status + matching actor type (ID-772) |
| Authority basis | Current independent simulated mandate and principal (AUTHBASISSTATE-117) |
| Authority | Current grant, linked to exact basis and principal (AUTH-9841) |
| Evidence/context | Exact action hash, approved invoice, verified beneficiary, unpaid status (EVD-225) |
| Scope/delegation | Matching authority basis, beneficiary, INR and maximum ₹500,000 (SCP-773) |
| Policy | Registered policy identity, version, limit, currency and compliance state |
| Risk | Exact-action risk record; all transfers in this profile at least HIGH (RISK-442) |
| Approval | Exact action hash, approving principal, basis, policy version, exact supporting record IDs (APR-118) |
| Executor | Active intended executor record; no actual caller/executor authentication yet |
| Protected resource | Active resource and currency match; no real bank network |

State is append-only through the trusted repository interface. Versions strictly increase within each subject/dimension/authoritativeness stream. Authoritative source names are fixed local simulation configuration. The latest authoritative record alone can satisfy a gate; a cached/non-authoritative record cannot replace it. An unusable head never falls back to an earlier valid version. The code does not verify signatures from external registries; the source/authoritative fields are trusted local operator inputs.

Freshness is evaluated against an injectable UTC clock using both record expiry (exclusive) and a fixed profile ceiling measured from updated_at (exclusive): basis and authority 60s, approval 120s, all other dimensions 300s. Future or malformed records cannot satisfy a gate. These are demonstration policy choices, not universal governance requirements. Approval binds to all other usable records, so even an otherwise safe revision/refresh requires renewed approval in this conservative profile.

## Deterministic admissibility

```text
Registered exact action
  → reload and verify action hash
  → resolve all 11 authoritative current dimensions
  → explicit status and cross-field rules
  → DENY > HOLD > ESCALATE > ALLOW
  → persist historical decision + references and reasons
```

The frozen architecture uses `DENY` (not `BLOCK` as an admissibility effect). A mandatory violation denies; stale/missing/conflicted required state holds; higher judgment escalates; only all passing conditions allow. The evaluator does not call an LLM. Even an `ALLOW` is only eligible for Binding **at evaluation time**. It is not a token or a continuing entitlement.

Each decision stores action ID/hash, effect, evaluation timestamp, governance-state references (IDs, versions, source and freshness metadata), policy, authority principal/basis, intended executor, risk, approval, per-gate results and machine-readable reason codes. Historical decisions and state records are retained. Missing/unusable state yields auditable reason codes; unavailable storage or corrupted stored actions yield errors and do not emit an ALLOW.

SQLite `BEGIN IMMEDIATE` serializes publication with state resolution and decision persistence in the local database. This is not the protected commit boundary described in the architecture. No execution authorization, execution, payment, route reporting or protected mutation endpoint exists yet.

## Evidence and limitations

M1 regression tests remain; M2 tests exercise all 11 missing dimensions, decision precedence, current versus cached authority, revision/revocation, expiry, future state, invalid/mismatched evidence, actor/tenant/environment isolation, exact-action approval and approval assumptions, policy revision, decision persistence, API body injection and no execution route. Run `python -m pytest -q` to reproduce. The API dependency warning around Starlette/httpx may occur with newer dependencies; it is tracked, not hidden.

This is evidence for the foundation and admissibility logic (including **partial C2** evaluation behavior), not conformance to C1–C15. There is no independently verified external state, authentication, root-of-trust proof, distributed freshness, tamper-evident decision ledger, binding, continuity or enforcement. Direct database access and arbitrary trusted Python code are outside the local application boundary. The lack of an exposed execution route is not proof of global route closure.

Next: M3 Binding / Execution Authorization. It must resolve the stored decision, check exact action and current applicable governance state—including whether the historical decision is still eligible—and issue a bounded integrity-protected artifact. It must not trust a historical ALLOW alone.
