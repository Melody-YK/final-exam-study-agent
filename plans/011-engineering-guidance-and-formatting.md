# Plan 011: Make formatting and contributor guidance reproducible

> **Executor instructions**: Follow every step and stop on the conditions below. Do not modify business behavior.
>
> **Drift check**: `git diff --stat 04855af..HEAD -- Makefile package.json apps/web/package.json package-lock.json README.md docs/development.md` (the current worktree may also contain unrelated uncommitted changes; preserve them).

## Status

- **Priority**: P1
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: dx/docs
- **Planned at**: commit `04855af`, 2026-08-19

## Why this matters

`Makefile` invokes Prettier, but the frontend manifest does not declare it and `make check` does not verify formatting. New contributors and coding agents also lack a root contribution guide. This makes clean installs and review output dependent on local state.

## Current state

- `Makefile:7-12` runs Prettier only for write-formatting; `format-check` runs Ruff only.
- `apps/web/package.json:26-45` has no Prettier dependency or script.
- `Makefile:54-60` runs format-check, lint, typecheck, tests, and build, but no frontend formatting check.
- `README.md:20-27` lists commands; `docs/development.md:9-18` gives high-level TDD guidance.
- Follow the existing npm workspace scripts and Python `make` targets; generated OpenAPI files must be regenerated, not hand-edited.

## Scope

**In scope:** `apps/web/package.json`, `package-lock.json`, root `package.json` only if needed for scripts, `Makefile`, `README.md`, `docs/development.md`, and a new root `CONTRIBUTING.md`.

**Out of scope:** application source, generated schema contents, dependency upgrades unrelated to Prettier, and `.claude/planning/`.

## Steps

### Step 1: Add a pinned, workspace-usable Prettier check

Declare Prettier in the appropriate package manifest and add a deterministic frontend `format-check` script using the repository's existing file scope. Add a root Make target that invokes Ruff and the frontend check, then include it in `make check` without changing `format` behavior.

**Verify:** `npm ci` → exit 0; `npm run format-check --workspace @study-agent/web` → exit 0; `make format-check` → exit 0.

### Step 2: Document contributor and agent workflow

Create `CONTRIBUTING.md` covering Python 3.12, Node 24+, uv, PostgreSQL/pgvector, `make sync`, `make check`, scoped checks, local-only data/credential rules, generated OpenAPI policy, and the requirement to run `git diff --check`. Update README development links/commands only where necessary; do not claim production readiness.

**Verify:** `grep -n "make check\|.env.example\|generated\|git diff --check" CONTRIBUTING.md README.md` → each required topic is present.

## Test plan

No product tests are needed. Verify clean install, formatting, and the existing full static/test/build gates.

## Done criteria

- `npm ci` succeeds.
- `make format-check` succeeds.
- `make check` succeeds.
- `CONTRIBUTING.md` documents setup, validation, generated files, and local-only boundaries.
- `git diff --check` succeeds and only in-scope files changed.

## STOP conditions

Stop if Prettier is already supplied by a different locked package, if adding the check requires changing application code, or if clean installation changes unrelated lockfile packages.

## Maintenance notes

Keep the Prettier file scope explicit so generated OpenAPI output is not silently reformatted. When frontend tooling changes, update both the workspace script and this guide.
