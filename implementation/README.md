# Native Reference Runtime — M4: Continuity Engine

**Status:** Development milestone; not an end-to-end governance implementation.
**Architecture baseline:** `v0.1.1`; requirements commit `60b390d7475746cbd5b961fea9a054cdf5d32fbf`.
**Implementation baseline:** M3 (commit `6e13d5e`, per supplied push log).
**Package version:** `0.2.0.dev4` (development version, not a release tag).

The native runtime follows the [Implementation Requirements](implementation-requirements-v0.1.md), [Action Contract](../specifications/action-contract.md), [Runtime Admissibility](../docs/03-runtime-admissibility.md), [Binding](../docs/04-binding.md), [Execution Authorization Contract](../specifications/execution-authorization.md), [Continuity](../docs/05-continuity.md), [Continuity Contract](../specifications/continuity-contract.md), and [Bank-Transfer Scenario](../examples/bank-transfer/README.md). No architecture/specification documents are replaced.

## Run locally

From the repository root, using Python 3.12+:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
python -m pytest -q
```

Reuse the existing M3 virtual environment. Existing action, governance-state, decision, authorization and consumption rows remain unchanged; SQLAlchemy creates the new M4 `continuity_checks` table automatically. No destructive migration is required.

### Start the API (binding and continuity require a key)

```bash
python -m uvicorn governance_control_plane.api.app:app --host 127.0.0.1 --port 8000
```

The default database is `instance/governance.db` (ignored by Git). Configure `GCP_DATABASE_URL` to select a different file-backed SQLite database. This is a local demonstration without authentication; **do not expose the service beyond localhost**.

- `GET /health` — M4 database-backed health check.
- `GET /docs` — Swagger.
- `POST /actions` — structural validation and immutable registration.
- `POST /actions/{action_id}/admissibility` — resolve current state and persist a new historical decision. No request body. All four evaluated outcomes return HTTP 201 because a decision record is created, not because an action is approved.
- `POST /decisions/{decision_id}/bind` — issue or return a bounded signed authorization for an eligible decision. No request body.
- `POST /authorizations/{authorization_id}/continuity` — independently evaluate current legitimacy, append a continuity record and return its result (HTTP 201). No request body.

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

SQLite `BEGIN IMMEDIATE` serializes publication with state resolution and decision persistence in the local database. This is not the protected commit boundary described in the architecture. M3 adds bounded authorization issuance and M4 adds continuity observations, but there is no execution, payment, route reporting or protected mutation endpoint.

## M3 binding mechanism

```text
Persisted ALLOW decision + exact registered action
  → reload decision and action, verify linkage and hash
  → re-evaluate the same current authoritative state under BEGIN IMMEDIATE
  → require current ALLOW and identical decision/governance references
  → verify that those records also supported the recorded decision time
  → bind action, resource, roles, governance-state references and content digests
  → bind policy, risk, approval, expiry and single-use nonce
  → HMAC-SHA256 integrity proof
  → persist authorization and UNUSED replay record in one transaction
  → BOUND candidate (not continuity or execution)
```

A historical ALLOW cannot be bound after authority becomes stale or is revoked. Even a new current ALLOW relying on different state references requires a new decision rather than silently reusing an old decision.

### Authorization contract

The native `schema_version: 0.1` object preserves:

- generated authorization ID (canonical regression fixture `AUTHZ-7F92`), action ID/hash, originating decision ID and decision content digest;
- requesting actor (`Treasury-Agent-01`), independently governed authority principal (`Treasury-Manager-17`) and basis (`TREASURY-MANDATE-01`), issuance service (`Governance-Binding-Service-Prod`), and intended executor (`Payments-Service-Prod`);
- resource type/ID, tenant and environment;
- all eleven governance state references (snapshot, version, metadata, record ID and SHA-256 content digest), policy ID/version, HIGH risk, and action-specific approval with approving identity, authority basis, timestamp, and expiry;
- issued_at, expires_at, single_use with random 256-bit nonce, algorithm, local key fingerprint and HMAC signature.

The secret is required for issuance. The canonical HMAC representation uses sorted compact JSON with ASCII escaping and a domain separator, plus algorithm and key identity. Only the signature is omitted from the signed material. The M1 canonical action hash is unchanged. HMAC is symmetric-key integrity, not a public-key signature or independently verifiable attestation.

### Signing configuration (local only)

Set a fresh random 32-byte hex key in the shell **before** starting Uvicorn:

```bash
export GCP_INTEGRITY_SECRET="$(python -c 'import secrets; print(secrets.token_hex(32))')"
```

Never commit or share the key. Use the same key across a server restart if verifying an existing authorization; changing it invalidates verification of old artifacts. The runtime reads the configuration on startup. No key is written to the database. If the key is absent/invalid or a supplied TTL is invalid (TTL absent defaults to 120s), the binding endpoint fails closed with HTTP 503 `INTEGRITY_SETUP_FAILURE`; M1/M2 endpoints remain usable. Optional `GCP_AUTHORIZATION_TTL_SECONDS` is an integer from 1 to 300 inclusive.

The default TTL is 120 seconds, capped by bound records' explicit expiration and approval's freshness deadline. Each authorization is valid for static time checks at `issued_at <= now < expires_at`. Authority freshness remains an independent current-state condition; a cryptographically valid unexpired authorization may still be inadmissible. All time is UTC from the injectable runtime clock. Distributed trusted time and key rotation protocols are not implemented.

### Test M3 over HTTP

Use a NEW isolated demo database instead of your previously seeded M2 database. If the following demo path already exists, choose another filename in both terminals. Do not delete your existing database.

**Terminal 1**, repository root, virtual environment active, stop prior server on port 8000:

```bash
source .venv/bin/activate
export GCP_DATABASE_URL="sqlite:///instance/m3-demo.db"
export GCP_INTEGRITY_SECRET="$(python -c 'import secrets; print(secrets.token_hex(32))')"
python -m uvicorn governance_control_plane.api.app:app --host 127.0.0.1 --port 8000
```

**Terminal 2**, repository root:

```bash
source .venv/bin/activate
python -m governance_control_plane.scenarios.binding_demo --database-url sqlite:///instance/m3-demo.db
```

The opt-in smoke test calls the real local API, registers the action, gets HOLD before seeding, checks the database matches the server, seeds simulated state once, gets ALLOW, binds, and repeats the bind. Expected: HTTP 201 on issuance, HTTP 200 on repeat with the exact same artifact. It prints the decision/authorization IDs and expiry; no real payment is performed. For manual testing use Swagger (http://127.0.0.1:8000/docs). To evaluate manually, seed via `python -m governance_control_plane.scenarios.governance_fixture --seed-demo --database-url sqlite:///instance/m3-demo.db` instead of running the smoke test, then evaluate ACT-2041 and paste the returned decision ID into the bind endpoint **within 60 seconds of seeding**. The endpoint expects no JSON body.

### Persistence and replay semantics

Two added tables: `authorizations` (immutable payload; unique decision, action and nonce) and `authorization_consumption` (initially consumed=false, consumed_at=null, execution_id=null). The transaction creates both or neither. In this deliberately conservative M3 profile, one immutable action can have at most one authorization, including after expiry. The same still-eligible decision returns the existing unchanged artifact while valid and unconsumed. A different decision for an already-bound action is rejected. A new action ID would require a new exact-action evaluation and approval; automatic renewal/reissuance is deliberately not implemented.

The internal `verify_bound_authorization` routine checks stored authorization integrity and key/issuer, decision linkage/content, exact action and resource, supplied executor identity from a future trusted execution context, the exclusive expiry bound, unused replay state, and historical state content digests. A successful static check does **not** establish current legitimacy. M4 exposes continuity separately; no consumption or execution endpoint is exposed. Atomic consumption with consequence is a later M5 obligation; uniqueness and simulated consumed-state tests are not proof of C6 under actual mutation.

### Binding failures

Non-ALLOW decisions and stale/changed state return HTTP 409 with machine-readable detail (e.g., `DECISION_NOT_ALLOW`, `DECISION_NO_LONGER_ADMISSIBLE`, `DECISION_STATE_CHANGED`); unknown IDs return 404. Caller-supplied bind body returns 422. Missing integrity setup or unavailable persistence returns 503. Static proof checks include `INTEGRITY_INVALID`, `ACTION_MISMATCH`, `RESOURCE_MISMATCH`, `EXECUTOR_MISMATCH`, `AUTHORIZATION_EXPIRED`, `AUTHORIZATION_CONSUMED`, and `REPLAY_STATE_UNRESOLVED`. No rejected or partial artifact is returned.

## M4 continuity engine

An intact, unexpired, unused authorization can still cease to be legitimate. M4 implements the local treasury continuity profile against the frozen Continuity Contract, rather than treating M3's historical ALLOW or HMAC as continuing permission.

```text
Persisted BOUND authorization
  → verify historical authorization, action, decision and bound record digests
  → independently reload current authoritative heads in a serialized transaction
  → evaluate current governance gates against the exact action
  → compare bound/current references, authority principal and independent basis
  → check executor/resource context, expiry and replay state
  → append continuity observation (never a mutation authorization)
```

The deterministic result precedence is **REJECT > REVALIDATE > HOLD > ESCALATE > VALID**.

| Result | Meaning in this profile |
|---|---|
| VALID | Historical integrity checks, all current controls, exact context, time and replay checks pass; no material change. |
| REVALIDATE | A fresh otherwise acceptable security-relevant state revision changes the bound assumptions (e.g. policy version). A new evaluation and binding are required; no automatic reissue. |
| HOLD | Required current state or replay/context information is unresolved, unavailable or stale. |
| ESCALATE | Current risk or another gate requires higher-level judgment. |
| REJECT | An explicit invalid/revoked condition, integrity or action/context mismatch, expired authorization, or consumed authorization. |

All outcomes are non-executing. The engine resolves all 11 M2 governance dimensions, plus historical proof, action, execution context, temporal validity and replay state. If historical proof cannot be established, the untrusted payload is not used as governance evidence, the result is REJECT and unexamined dimensions explicitly report NOT_EVALUATED. Required authority basis is independently resolved even if the authorization signature remains intact. Current executor identity must match the bound executor; actual HTTP caller authentication is not provided.

A new usable state reference or changed content digest is conservatively material even if the evaluated status is still favorable. Other current-state failures retain their gate outcomes; an unusable head never falls back to its previously valid version. Explicit expired standing/approval/scope are rejected. In the native profile renewed approval binds all exact supporting records. If revalidation is needed, an existing artifact cannot be silently modified or refreshed: the M3 one-authorization-per-action restriction still applies (use a new action instance and new exact approval for a new authorization); safe supersession and renewal are not implemented.

### Continuity record

Each successfully evaluated check is appended to `continuity_checks` with its own generated ID, authorization/decision/action IDs, authorization and action hashes (when verified), UTC evaluation time, local continuity policy identifier, historical-integrity status, context source, bound and observed current state references, 16 ordered dimension results, material changes and reason codes. Current observed references distinguish usable records with content digests from stale/future heads; missing or malformed references may be absent and are explained by gate reasons. Records are distinct observations and are not independent cryptographic attestations.

`VALID` alone has a `valid_until`, the earliest of the authorization expiry, applicable governance freshness/expiry deadlines, and evaluation time + five seconds. This is an advisory horizon, not a guarantee against intervening revocation. **Every result requires commit revalidation**, even a fresh VALID. The five-second ceiling is a profile choice. The service neither consumes an authorization nor executes a payment. Historical rows remain unchanged.

The HTTP route accepts no caller-supplied state, action or executor: the local environment derives a simulated context from the registered action and authoritative executor record. The internal transaction-level service accepts a typed execution context from a future trusted enforcement adapter and compares the exact action, resource and executor. This interface does not itself authenticate the adapter. The wrapper evaluates and records under SQLite BEGIN IMMEDIATE; only M5 can make checking and consequence inseparable. It is unsafe to use an earlier VALID response as permission to mutate.

HTTP 201 indicates creation of a new continuity observation, not permission. Unknown authorization ID returns 404; a nonempty request body returns 422; unavailable integrity configuration or persistence returns 503. The five evaluated results above use the response body's `result` field.

### Run M4's live demonstration

Use a NEW isolated SQLite database. If the path already exists, choose an unused name in both terminals. Do not delete your earlier database. Stop any earlier server running on port 8000.

**Terminal 1**, repository root:

```bash
source .venv/bin/activate
export GCP_DATABASE_URL="sqlite:///instance/m4-demo.db"
export GCP_INTEGRITY_SECRET="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export GCP_AUTHORIZATION_TTL_SECONDS=120
python -m uvicorn governance_control_plane.api.app:app --host 127.0.0.1 --port 8000
```

**Terminal 2**, repository root:

```bash
source .venv/bin/activate
python -m governance_control_plane.scenarios.continuity_demo --database-url sqlite:///instance/m4-demo.db
```

The script drives the actual HTTP endpoints: M4 health, registration, HOLD without state, simulated seeding, ALLOW, BOUND and repeat binding, VALID continuity, then a trusted operator publishes a revoked authority-basis record before the next continuity check. Expected final result: REJECT with AUTHORITY_BASIS_REVOKED, historical integrity still verified, unchanged authorization digest and unconsumed replay record. The demo does not transfer money.

Optional independent scenarios (start the server using a NEW database for each and supply the same database URL to the script): `--case evidence-stale` (HOLD), `--case policy-changed` (REVALIDATE), `--case risk-escalated` (ESCALATE). Each begins with a successful VALID check. The script does not reset existing records. The fixture is simulated operator data, not a verified external registry, and freshness is time-limited; use a fresh database when repeating.

### M4 verification

The test suite covers outcome precedence, independent mandate and delegation revocation, identity, evidence, scope, policy, risk, approval, capability, executor/resource changes, freshness deadlines, missing/future/malformed/non-authoritative state, material and nonmaterial context, historical integrity and linkage, consumed/unresolved replay, persistence/rollback, consecutive checks after revocation, M3 database upgrade, and HTTP contracts. These tests are evidence of the local engine's behavior, not of protection against all execution paths.

## Evidence and limitations

M1–M3 regression tests remain. M3 adds tests for exact binding, references and approval, non-ALLOW rejection, stale and changed state, deterministic historical linkage, key and integrity errors, action/resource/executor substitution, the expiry boundary, consumed-state rejection, duplicate/concurrent issuance, rollback, HTTP body injection and persistence. Reproduce with `python -m pytest -q`. Starlette/httpx may still emit the known test-client deprecation warning; it is tracked rather than hidden.

This is local first-party implementation evidence for M1–M4, including partial C2–C5 behavior at the binding/static proof level, replay-state groundwork for C6, and current-state continuity observations. It does not establish C6 or C8 at an actual protected commit boundary, nor complete conformance. The authoritative state is simulated and only trusted in the local operator boundary. There is no real identity/executor authentication, external attestation, root-of-trust proof, distributed freshness, independent tamper-evident decision ledger, enforcement, atomic consumption with consequence, or route closure. Direct database access and arbitrary trusted Python execution are outside this boundary. Binding adds content digests at issuance; it cannot independently attest historical M2 rows before issuance.

Next: M5 enforcement and protected commit. A fresh continuity evaluation must be inseparable from the consequence-bearing boundary, including atomic replay consumption and mutation in the native profile.
