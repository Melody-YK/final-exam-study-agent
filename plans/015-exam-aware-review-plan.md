# Plan 015: Design an exam-aware daily review plan

> **Executor instructions**: Treat this as a bounded product/design spike first. Do not implement a large autonomous agent or replace the existing mastery model.
>
> **Drift check**: `git diff --stat 04855af..HEAD -- docs/learning-loop.md apps/web/src/features/learning apps/web/src/api services/api/src/study_agent/modules/learning`.

## Status

- **Priority**: P1
- **Effort**: L
- **Risk**: MED
- **Depends on**: 012, 014
- **Category**: direction
- **Planned at**: commit `04855af`, 2026-08-19

## Why this matters

The product brief promises prioritization based on exam date, scope, question types, and available time, but the current system stops at fixed 0/1/3/7-day review intervals. Existing learning summaries already expose due items and weak units. This spike should define a deterministic daily plan that turns mastery data into an actionable study schedule without pretending mastery estimates are perfect.

## Current state and constraints

- `docs/learning-loop.md:36-38` defines mastery levels and fixed review intervals; preserve these semantics as the underlying facts.
- `apps/web/src/features/learning/LearningSummary.tsx:23-113` displays due counts, weak units, and next review actions.
- `agent.md:14-17,351-357` states the intended inputs: exam date, exam scope, question types, and available time.
- `services/api/src/study_agent/modules/learning` owns learning units, attempts, mastery, sessions, and summaries.
- `apps/web/src/features/learning` owns current learning UI. Existing source/evidence links must remain available.
- Do not introduce an LLM planner, spaced-repetition replacement, background infinite generation, or collaboration in this plan.

## Scope

**In scope:** a written product/technical design in `docs/` or a follow-up plan, deterministic priority formula prototype, API/UI contract proposal, fixture scenarios, and explicit open questions.

**Out of scope:** production implementation, migration, new question types, changing mastery intervals, external calendar integration, teacher/cohort features, and autonomous agent orchestration.

## Steps

### Step 1: Define user inputs and invariants

Specify exam date/timezone, exam scope selection using existing learning-unit IDs, daily minutes, target question types, blackout days, and what happens when inputs are missing or contradictory. Define that the server UTC clock remains authoritative and that stale/insufficient-evidence units cannot be scheduled as practice.

**Verify:** design text contains a typed input table, validation rules, default behavior, and no new entity/API is implemented.

### Step 2: Define deterministic prioritization

Prototype a pure function that ranks candidate units using due status, mastery level, overdue age, scope, evidence readiness, estimated effort, and exam proximity. Include tie-breakers and explainable reason codes such as `overdue`, `weak_foundation`, `exam_scope`, or `insufficient_capacity`. Bound daily workload by available minutes and keep unscheduled items visible.

**Verify:** fixture scenarios cover no exam date, far-away exam, imminent exam, zero time, stale sources, weak prerequisites, and ties; output is deterministic and explainable.

### Step 3: Design API and UI boundaries

Propose whether plan settings belong to the course or learner, the response shape for daily actions, idempotency/update semantics, and how actions deep-link to existing learning, notes, graph, and QA surfaces. Prefer a small prioritized action list over a passive analytics dashboard.

**Verify:** design includes request/response examples with identifiers and reason codes, plus an authorization rule requiring the current Principal and course scope.

### Step 4: Define evaluation before implementation

Specify offline metrics: schedule validity, scope compliance, workload fit, reason-code correctness, source readiness, and stability under repeated requests. Define a small consented user test to measure completed actions and perceived usefulness, without storing unnecessary learning content or credentials.

**Verify:** design lists acceptance thresholds or an explicit method for selecting them, and distinguishes synthetic fixture results from real learning outcomes.

## Done criteria

- A maintainer-approved design exists before production implementation.
- Inputs, ranking, reason codes, API/UI boundaries, authorization, and evaluation are explicit.
- Existing mastery/review semantics remain unchanged.
- No production source, schema, or generated contract changes are made by this spike.

## STOP conditions

Stop if the design requires changing mastery semantics, adding an external scheduler, guessing exam scope from untrusted model output, or resolving whether plan settings are per-user/per-course without maintainer input.

## Maintenance notes

The next implementation plan must begin with characterization tests for the current learning summary and a pure-function test matrix. Keep the planner deterministic until outcome data shows a model-based policy is justified.
