# Native Reference Runtime — M1: Foundation

**Status:** Development milestone, not a completed governance implementation.  
**Architecture baseline:** `v0.1.1`; base repository commit `60b390d7475746cbd5b961fea9a054cdf5d32fbf`.  
**Package version:** `0.2.0.dev1` (development version, not a release tag).

This package implements section 30 of [Implementation Requirements](implementation-requirements-v0.1.md), using the [Action Contract](../specifications/action-contract.md) section 21 example. No existing architecture or specification documents are replaced.

## Run locally

From the repository root, using Python 3.12 or newer:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
python -m pytest -q
```

Start the local API:

```bash
python -m uvicorn governance_control_plane.api.app:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/docs` for the OpenAPI interface or `http://127.0.0.1:8000/health` for the database-backed health check. The default database is `instance/governance.db` (already ignored by the repository's `.gitignore`). Set `GCP_DATABASE_URL` to a file-backed SQLite SQLAlchemy URL to override it. Start only on localhost: this milestone has no authentication and is not safe for public deployment.

From a second terminal, activate the same virtual environment and submit the illustrative action:

```bash
python -m governance_control_plane.scenarios.bank_transfer | \
  curl -sS -X POST http://127.0.0.1:8000/actions \
    -H 'Content-Type: application/json' --data-binary @-
```

The first registration returns HTTP 201 and `created: true`; identical normalized content returns HTTP 200 and `created: false`. A changed proposal under the same ID returns HTTP 409. Invalid or ambiguous JSON is rejected. All accepted proposals return `STRUCTURALLY_VALID`, **not** `ALLOW`.

Expected hash of the canonical ACT-2041 fixture:

```text
sha256:5fd4689c4e3fc839c693074e826d5a6b29dd7eff040d4377de79647be1ddcf4c
```

## Implementation profile decisions

- The first schema supports `treasury/transfer_funds` only. It follows Action Contract section 21, which includes `schema_version` and `parameters.payment_reference`. The scenario's example omits the schema version; the runtime fixture explicitly supplies it.
- Actor identifiers and resource identifiers use bounded, case-sensitive ASCII strings. No lossy Unicode normalization is applied. Money uses positive integer minor units within signed 64-bit range; currency is a three-uppercase-letter code, not a verified currency registry entry.
- The schema owns materiality. The supplied material-field list must exactly match the section 21 set, without omissions or duplicates; ordering is normalized. The hash conservatively binds the full validated action (including identity, consequence metadata, proposal timestamp and schema version), excluding only `display_label`. Optional nulls are explicit; timestamps normalize to UTC at microsecond precision. This is a native implementation-specific canonical format, not a claim of RFC 8785 compliance or a cross-language standard.
- Registration is insert-only at the application boundary. Exact repeats are idempotent; any different stored payload, even a changed display label, requires a new action ID in M1. No update endpoint exists. SQLite direct file access and arbitrary Python code execution are outside this local trusted application boundary. The action digest is not a signature or authorization.
- Structural resource typing is implemented; authoritative resource existence, identity, capability, standing, authority, evidence and policy resolution are deferred to the next milestones. The submitted actor and consequence fields are untrusted proposal claims.
- SQLAlchemy creates the initial schema automatically; migrations, HMAC authorization integrity, and transaction-level consequence enforcement will be added with the later runtime components. There is no protected mutation API in M1.

## Evidence and limitations

The automated suite covers structural validation, hash reproducibility, parameter/actor changes, schema-owned materiality, immutable models, duplicate JSON keys, application startup, durable registration, conflict rejection, and the absence of an execution endpoint. It does not claim C1–C15 conformance: execution, continuity, enforcement, route closure and provenance are not implemented. These tests are foundation tests, not architectural invariant proofs.

The next milestone is authoritative governance state and admissibility, followed by binding and continuity, against the same frozen architecture.
