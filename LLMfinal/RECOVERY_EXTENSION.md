# Phase 6/7 recovery extension — integration candidate, not a verified release

This adds real code paths for operator approval, isolated generated validation, the existing SQLite fallback writer and PostgreSQL receipt-based synchronization. It is an opt-in local synthetic fixture only. It is not evidence that any actual LLM candidate has passed Phase 5. Do not edit historical results to imply success.

## Before testing

- Apply at the repository root with `python <extracted folder>/apply_recovery.py . --check`, then without `--check`.
- Review `git diff` and all new files. Existing Phase 1–5 commands should still be run with the extension disabled (default).
- From `LLMfinal`, run `uv sync --locked --all-groups`, `uv run --locked python -m pytest tests/unit tests/contract tests/adversarial -q`, `uv run --locked python -m ruff check .`, `uv run --locked python -m mypy apps packages`, `uv run --locked python scripts/export_contracts.py --check`.
- The extension adds regression tests; the author of this patch could not execute the complete repository or PostgreSQL/Docker. Syntax parsing is not an integration test. Resolve lint/type/SQL/runtime findings before claiming completion.
- Existing Phase 5 verification report source hashes include the runner source; changing the broker/contracts invalidates old report bindings. Run fresh verification; do not edit reports to match.

## Local fixture setup (developer environment only)

Use the existing local Phase 2/3 database and gateway/control setup, not a production database. The disposable harness automatically cleans up its services; for the new flow use a separately retained local fixture with the normal phase setup described in the existing runbook. Do not restart a gateway after opening a recovery run: existing fail-closed startup will intentionally move it to RECOVERY_REQUIRED.

1. Initialize the normal fixture using the existing setup. While the PG writer is NONE, set the existing `PBF_TEST_ALLOW_RESET=phase2-synthetic-disposable` and `PBF_TEST_ADMIN_DSN`, and choose a distinct 32+ character random `PBF_TEST_SYNC_PASSWORD`. Run `uv run --locked python scripts/install_recovery_sync.py` once. It creates the isolated `recovery_sync` role and restricted SQL functions. Do not grant it to the generated worker or regular primary. Never commit passwords.
2. Prepare fresh Docker readiness: `uv run --locked python scripts/verify_phase5.py --prepare-runtime`. Obtain the actual readiness JSON path. Create `tmp/recovery-candidates` before starting the gateway. Set `PBF_RECOVERY_ENABLED=1`, `PBF_RECOVERY_REGISTRY_ROOT` to the absolute candidate directory, `PBF_RECOVERY_READINESS_PATH` to the absolute readiness JSON, `PBF_RECOVERY_OPERATOR_TOKEN` to a distinct random 32+ character operator secret, and `PBF_RECOVERY_SYNC_DSN` to the loopback `recovery_sync` role connection string. Keep the existing `CONTROLLER_TOKEN`, `EVIDENCE_REGISTRY_PATH` and other gateway settings. The extension refuses non-loopback sync DSNs and artifact paths outside `LLMfinal/tmp`.
3. Start the existing gateway/control/primary services with these settings. The extension must be enabled before the actual incident is created. Trigger a real synthetic incident and confirm CONTEXT_READY via existing admin status. Do not insert or update state tables to activate service.
4. Start the local Ollama service and pull an approved, pinned free model. Generate for the *same incident* (not the historical standalone dev_a/dev_b job):

```powershell
uv run --locked python -m scripts.recovery_generate --gateway-port 18000 --model qwen2.5-coder:7b-instruct-q3_K_M --model-digest bb739a02927ef1dd238b0fa05813c8fe1d87cc793abdfaa30349cf7265135ecf | Set-Content -Encoding utf8 tmp/recovery-verification.json
```

Only continue if the actual output is `eligible: true`. The result must match the current incident, source evidence, generated candidate, runtime image, and actual test case evidence. The script neither approves nor activates. Failed candidates must remain blocked; investigate errors and generate a new candidate without altering verification policy.

5. The operator explicitly prepares then consumes the five-minute approval target:

```powershell
uv run --locked python -m scripts.recovery_operator prepare --verification-result tmp/recovery-verification.json
uv run --locked python -m scripts.recovery_operator activate --run-id <run UUID> --approval-id <issued UUID> --revision <issued revision>
```

6. Send actual canonical JSON requests to the existing `POST /api/orders` endpoint with a unique UUID `Idempotency-Key` per order. Repeat one request with the same key; it must return 200 and the same order, not insert another. While fallback is active, the gateway uses the frozen catalog and runs the exact approved generated validator in a restricted Docker worker. The trusted writer prices and saves the order plus outbox in one SQLite transaction. `GET /api/orders/{order_ref}` and `/api/catalog` are connected. The serving lease lasts 15 minutes; expiry rejects new writes. This is a JSON API, not a completed generated browser checkout UI.
7. Restore the primary fixture and confirm the existing detector's `primary_readiness_stable` stage. Obtain the current state revision through the existing controller-authorized run query, then explicitly run:

```powershell
uv run --locked python -m scripts.recovery_operator sync --run-id <run UUID> --revision <current revision>
```

The importer freezes the source, closes fallback admission, validates the snapshot, registers a durable sync session, imports each order+receipt transactionally, and compares actual persisted order payloads and source/target receipts. Retrying a partially completed sync uses the same immutable snapshot. Unresolved primary intents block reconciliation; they are not silently discarded. The original write fence remains NONE even after reconciliation (`AWAITING_FAILBACK_APPROVAL`). The separate final return approval and safe original writer reopening remain to be implemented and tested.

## Mandatory final integration evidence

- Failed/diagnostic/modified/stale report and expired or repeated approval all rejected.
- Genuine LIVE candidate, exact verified source and Docker execution, no policy relaxation.
- Five valid HTTP orders during primary outage, one identical replay, different-body same key rejected; five durable order/outbox pairs.
- Freeze during in-flight request, expired serving lease, missing outbox and tampered source fail closed.
- Real PostgreSQL import, same-event retry, partial failure/retry, mismatched key/hash rejection and full source/target receipt comparison. No production credentials or customer data.
- Re-run complete tests, Ruff and mypy; independently inspect the SQL role privileges, contract state transitions, timeouts, crash paths, and final return approval before representing end-to-end completion.

This extension is a code contribution for review, not a claim of implementation verification or new experimental results. Preserve the original submission's stated limitations until the corresponding tests really pass.

## Additional live HTTP smoke check

After a genuinely eligible candidate has been approved and activated, use the actual gateway SQLite path and run UUID. This command submits five **synthetic** HTTP orders, checks one identical retry and one conflicting retry, reads each order, and verifies the five durable order/outbox pairs using a read-only SQLite connection.

```powershell
uv run --locked python -m scripts.recovery_smoke --pack dev_a --sqlite <actual gateway sqlite path> --run-id <actual run UUID>
```

A report that fails to activate must never be bypassed. This smoke test has not been run against a real approved LIVE candidate in the authoring environment. If an approval target expires, the same verified selection can be prepared again using the current state revision; the server rejects a different artifact binding. The sync importer additionally verifies the frozen source digest and high-water mark before sending it to PostgreSQL.
