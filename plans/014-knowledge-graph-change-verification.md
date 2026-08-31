# Plan 014: Validate and land the current knowledge-graph changes safely

> **Executor instructions**: This plan is for the existing dirty worktree changes, not a redesign. Preserve unrelated user edits and do not reset or discard files.
>
> **Drift check**: `git diff --stat 04855af -- apps/web/src/api/client.test.ts apps/web/src/api/client.ts apps/web/src/features/knowledge-graph services/api/src/study_agent/modules/answering/queries.py services/api/src/study_agent/modules/knowledge_graph/service.py services/api/tests/integration/test_knowledge_graph.py services/api/tests/integration/test_queries.py`.

## Status

- **Priority**: P0
- **Effort**: M
- **Risk**: MED
- **Depends on**: none
- **Category**: tests/tech-debt
- **Planned at**: commit `04855af`, 2026-08-19

## Why this matters

The worktree contains 11 modified source/test files and one untracked JPG. The change expands the knowledge graph from 14/30 to 48/120 nodes/edges, adds graph search/filter/learning actions, extends query fallback usage accounting, and adds integration coverage. It must be verified as one coherent slice before further product work builds on it.

## Current state

- Frontend graph changes are in `apps/web/src/features/knowledge-graph/KnowledgeGraphPage.tsx` and `knowledge-graph.css`; tests are in `KnowledgeGraphPage.test.tsx`.
- API client graph limit changes are in `apps/web/src/api/client.ts` and its test.
- Backend graph projection changes are in `services/api/src/study_agent/modules/knowledge_graph/service.py`; query fallback changes are in `modules/answering/queries.py`.
- Backend integration coverage is in `services/api/tests/integration/test_knowledge_graph.py` and `test_queries.py`.
- The project convention is generated-contract equality plus `make check`; the graph plan must not silently modify OpenAPI unless the endpoint contract changed.

## Scope

**In scope:** exactly the 11 modified files listed above, plus the untracked JPG only for disposition. Tests may be added beside these files if a demonstrated gap requires them.

**Out of scope:** unrelated refactors, graph algorithm replacement, new database schema, generated contract changes without API-shape change, and deleting/resetting unrelated worktree edits.

## Steps

### Step 1: Review the dirty diff and image disposition

Read the complete diff and inspect the JPG metadata/content if needed. Determine whether the image is a private course artifact, demo fixture, or accidental file. If private/unknown, do not commit it; report it for user disposition. Do not copy its content into reports.

**Verify:** `git diff --check` → no output; `git status --short` lists only the known files and the JPG.

### Step 2: Run focused frontend and backend tests

Run graph API/client/unit tests and backend graph/query integration tests against the repository-supported test database setup. Verify search/filter selection, related-node focus, source preview authorization, learning-unit matching, graph limits, evidence-abstention fallback, usage aggregation, and conversation context behavior.

**Verify:** the focused Vitest/Pytest commands exit 0 with no failures.

### Step 3: Run static and contract gates

Run frontend typecheck/lint/build and Python Ruff/mypy for affected packages. If API schemas changed, regenerate and compare OpenAPI/TypeScript outputs; otherwise confirm generated files are unchanged.

**Verify:** `npm run typecheck`, `npm run lint`, `npm run build`, `uv run ruff check .`, and the relevant mypy command all exit 0.

### Step 4: Run the full project gate

Run the documented root gate after arranging the supported uv cache/database environment. A cache permission failure is infrastructure-blocked, not a code pass; report the exact command and blocker rather than weakening the gate.

**Verify:** `make check` exits 0; otherwise classify failure as code, environment, or external-infrastructure and stop.

## Done criteria

- Focused graph/query tests pass.
- Static, type, lint, build, contract, and full gates pass.
- No unexpected generated-file or scope changes exist.
- The JPG has an explicit keep/delete/ignore decision from the maintainer.
- No source behavior is changed by this verification plan itself.

## STOP conditions

Stop on any mismatch between the dirty diff and this scope, any authorization/citation regression, any generated contract drift, or if the JPG may contain private material and no maintainer decision is available.

## Maintenance notes

The larger graph payload increases client work; monitor response size and render time before raising limits again. Keep evidence and learning-unit actions server-authorized; UI filtering is not an authorization boundary.
