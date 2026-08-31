# Plan 012: Protect authentication and workspace bootstrap flows

> **Executor instructions**: Add tests only; do not change runtime behavior unless a test proves an existing defect. Run each gate before continuing.
>
> **Drift check**: `git diff --stat 04855af..HEAD -- apps/web/src/app/AuthProvider.tsx apps/web/src/app/CourseSetup.tsx apps/web/src/features/auth/AuthPage.tsx apps/web/src/app`.

## Status

- **Priority**: P1
- **Effort**: M
- **Risk**: LOW
- **Depends on**: 011
- **Category**: tests
- **Planned at**: commit `04855af`, 2026-08-19

## Why this matters

Authentication and first-course setup are entry-point flows. Regressions here can make every other feature unreachable, yet the current audit found no focused tests for loading, failure, logout cache cleanup, form validation, or course selection.

## Current state

- `apps/web/src/app/AuthProvider.tsx:7-34` loads the current user and removes non-auth React Query data during logout.
- `apps/web/src/app/CourseSetup.tsx:16-125` lists courses, handles loading/error/empty states, creates a trimmed course title, and calls `onSelected`.
- `apps/web/src/features/auth/AuthPage.tsx` owns login/register UI and should be tested using its existing render/test utilities.
- Existing component tests use Vitest and Testing Library; match nearby tests in `apps/web/src/features/learning/*.test.tsx` and `apps/web/src/features/notes/*.test.tsx`.

## Scope

**In scope:** tests for `AuthProvider`, `CourseSetup`, and `AuthPage`; test fixtures/mocks required by those tests.

**Out of scope:** changing authentication API contracts, router behavior, CSS, backend auth, or introducing a new test framework.

## Steps

### Step 1: Characterize AuthProvider

Add tests for current-user loading, successful user state, failed request state, `setCurrentUser`, and logout. Assert logout calls the API, removes non-auth queries, and leaves the auth query set to null. Use a QueryClientProvider per test and reset it between tests.

**Verify:** `npm test --workspace @study-agent/web -- AuthProvider` → all new tests pass.

### Step 2: Cover CourseSetup states and mutations

Test loading, API error with retry, empty state, existing course selection, whitespace-only disabled submission, trimmed title submission, successful selection, API error rendering, and sign-out callback. Assert accessible labels/roles rather than CSS selectors.

**Verify:** `npm test --workspace @study-agent/web -- CourseSetup` → all new tests pass.

### Step 3: Cover authentication UI and protected navigation contract

Test the login/register mode, required-field validation, API failure message, successful account callback, and navigation/action supplied by the parent. Do not assert implementation-specific React Query internals in AuthPage tests.

**Verify:** `npm test --workspace @study-agent/web -- AuthPage` → all new tests pass.

## Done criteria

- Focused tests exist for all listed entry states.
- `npm run typecheck --workspace @study-agent/web` passes.
- `npm test --workspace @study-agent/web` passes.
- No production behavior changed unless explicitly justified by a failing regression test.

## STOP conditions

Stop if existing auth mocks cannot express a server response without changing the public API, if tests require real network access, or if a failure indicates a backend contract mismatch.

## Maintenance notes

Keep query cleanup assertions aligned with any future auth query-key changes. If authentication grows OAuth/session refresh, add coverage beside these tests rather than relying only on E2E tests.
