# Plan 013: Cover isolated parsing and note-batch HTTP boundaries

> **Executor instructions**: Add deterministic tests; preserve all public contracts. Do not call real providers or external services.
>
> **Drift check**: `git diff --stat 04855af..HEAD -- services/worker/src/study_worker/parsers/docling_process.py services/worker/tests/test_docling_profile.py services/api/src/study_agent/api/routers/note_batches.py services/api/tests/contract/test_openapi.py services/api/tests/integration/test_note_batch_demo.py`.

## Status

- **Priority**: P1
- **Effort**: M
- **Risk**: MED
- **Depends on**: 012
- **Category**: tests
- **Planned at**: commit `04855af`, 2026-08-19

## Why this matters

Docling is an isolated parser boundary and note batches expose asynchronous HTTP semantics. Current tests exercise environment setup and a narrow happy path, leaving timeout, malformed output, ETag/precondition, ownership, error mapping, and event-stream branches unprotected.

## Current state

- `services/worker/src/study_worker/parsers/docling_process.py:29-181` validates executable/artifact roots, sandbox/media/page contracts, bounded output, child errors, hashes, backend, and page coverage.
- `services/worker/tests/test_docling_profile.py:19-56` mostly covers profile environment setup.
- `services/api/src/study_agent/api/routers/note_batches.py:33-285` maps service errors, ETags, preconditions, scheduling, polling, ownership, and event streams.
- Existing integration patterns are in `services/api/tests/integration/test_note_batch_demo.py`; use fake providers and the repository's fixture/database helpers.

## Scope

**In scope:** `services/worker/tests/test_docling_process.py` (or the closest existing worker test file), `services/api/tests/integration/test_note_batches.py` (or an existing note-batch test file), and narrowly scoped test fixtures.

**Out of scope:** parser implementation, router/API contract changes, provider calls, migration changes, and E2E tests.

## Steps

### Step 1: Test Docling constructor and argument policy

Cover invalid limits, relative/symlink/non-executable executable paths, invalid artifact roots, accepted arguments, and rejected argument mutations. Use temporary files and a fake runner or monkeypatch; do not execute Docling.

**Verify:** `uv run pytest services/worker/tests/test_docling_process.py -q` → all tests pass.

### Step 2: Test parser result and process failure mapping

Use a fake `RestrictedProcessRunner` and sandbox to cover sandbox mismatch, media/page rejection, timeout, process boundary failure, nonzero child JSON errors, missing output, symlink output, oversized output, invalid JSON/model validation, hash/backend/coverage mismatch, and valid normalized output.

**Verify:** `uv run pytest services/worker/tests/test_docling_process.py -q` → all branches pass.

### Step 3: Cover note-batch HTTP contracts

Add parameterized integration tests for ownership/not-found, each mapped service error, valid and invalid `If-Match`/ETag preconditions, schedule/poll transitions, idempotent retry behavior, and event-stream completion, failure, empty, and disconnect/cleanup behavior. Assert status, problem code, headers, and body shape—not only response success.

**Verify:** `uv run pytest services/api/tests/integration/test_note_batches.py -q` → all new tests pass.

### Step 4: Run contract and full targeted gates

Ensure OpenAPI route assertions remain valid and run the relevant worker/API suites.

**Verify:** `uv run pytest services/api/tests/contract/test_openapi.py services/api/tests/integration/test_note_batch_demo.py services/api/tests/integration/test_note_batches.py services/worker/tests/test_docling_process.py -q` → exit 0.

## Done criteria

- All listed parser failure classes have deterministic tests.
- Note-batch error, precondition, ownership, polling, and stream branches are covered.
- No external provider/network is used.
- Targeted tests and `make check` pass.

## STOP conditions

Stop if a branch requires changing a response contract, if the event stream cannot be tested without a real server, or if an existing fixture depends on private course data or credentials.

## Maintenance notes

When adding a new service error or parser result validation rule, add a named regression case in the corresponding table-driven tests. Keep stream tests bounded and cancellation-aware to avoid flaky timing dependencies.
