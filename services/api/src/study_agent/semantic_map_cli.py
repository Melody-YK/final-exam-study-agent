"""Enqueue a semantic map rebuild using only embeddings already stored in PostgreSQL.

The command never projects directly: it registers the request in the durable job
table, so the API, the runner, and this CLI share exactly one publish path.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import NoReturn

from pydantic import ValidationError

from study_agent.config import Settings
from study_agent.identity.principal import AuthenticationMethod, Principal
from study_agent.infrastructure.db.session import Database
from study_agent.modules.semantic_map.jobs import (
    SemanticMapJobNotClaimable,
    SemanticMapJobRepository,
    SemanticMapJobRunner,
)
from study_agent.modules.semantic_map.repository import (
    SemanticMapModelUnavailable,
    SemanticMapNotFound,
    SemanticMapRepository,
    SemanticMapSourceChanged,
)

_PROBLEM_CODES = {
    SemanticMapNotFound: ("COURSE_NOT_FOUND", 3),
    SemanticMapModelUnavailable: ("EMBEDDING_MODEL_UNAVAILABLE", 3),
    SemanticMapJobNotClaimable: ("SEMANTIC_MAP_SOURCE_NOT_INITIALIZED", 3),
    SemanticMapSourceChanged: ("SEMANTIC_MAP_SOURCE_CHANGED", 4),
}


async def _enqueue(args: argparse.Namespace, settings: Settings) -> dict[str, object]:
    database = Database(settings.database_url.get_secret_value())
    principal = Principal(
        subject=args.subject,
        authentication_method=AuthenticationMethod(args.authentication_method),
    )
    jobs = SemanticMapJobRepository(
        database,
        runner_id=f"semantic-map-cli:{principal.subject}",
        lease_seconds=settings.semantic_map_runner_lease_seconds,
        max_attempts=settings.semantic_map_build_max_attempts,
    )
    try:
        if args.embedding_model_id is None:
            # Validate ambiguity up front so the user gets a clear failure instead
            # of a job that can never resolve a model.
            await SemanticMapRepository(database).resolve_model(
                principal,
                provider=settings.embedding_provider,
                model_name=settings.embedding_model,
                dimensions=settings.embedding_dimensions,
            )
        await _ensure_source_state(database, principal, args.course_id)
        job = await jobs.request_rebuild(principal, args.course_id)
        payload: dict[str, object] = {
            "status": "queued",
            "job_id": job.id,
            "action": job.action,
            "requested_source_generation": job.requested_source_generation,
        }
        if not args.wait:
            return payload
        runner = SemanticMapJobRunner(
            database,
            repository_lease_seconds=settings.semantic_map_runner_lease_seconds,
            max_attempts=settings.semantic_map_build_max_attempts,
            retry_delay_seconds=settings.semantic_map_build_retry_seconds,
            runner_id=f"semantic-map-cli:{principal.subject}",
        )
        outcomes = await runner.drain(limit=args.max_jobs)
        payload["outcomes"] = outcomes
        semantic_map = await SemanticMapRepository(database).read_current_state(
            principal, args.course_id
        )
        payload["status"] = outcomes[-1] if outcomes else "idle"
        payload["map_status"] = "ready" if semantic_map.version_is_current else "unpublished"
        if semantic_map.version is not None:
            payload["version_id"] = semantic_map.version.id
            payload["point_count"] = semantic_map.version.point_count
            payload["algorithm"] = semantic_map.version.algorithm
        return payload
    finally:
        await database.dispose()


async def _ensure_source_state(
    database: Database,
    principal: Principal,
    course_id: str,
) -> None:
    """Backfill the semantic source generation for an existing course."""

    from study_agent.modules.semantic_map.repository import SemanticMapRepository

    await SemanticMapRepository(database).ensure_source_generation(principal, course_id)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="study-agent-semantic-map",
        description="Enqueue (and optionally run) a semantic map rebuild.",
    )
    parser.add_argument("--course-id", required=True)
    parser.add_argument("--embedding-model-id")
    parser.add_argument("--subject", default="local-user")
    parser.add_argument(
        "--authentication-method",
        choices=[item.value for item in AuthenticationMethod],
        default=AuthenticationMethod.LOCAL.value,
    )
    parser.add_argument(
        "--wait",
        action="store_true",
        help="run the queued job immediately instead of only enqueueing it",
    )
    parser.add_argument("--max-jobs", type=int, default=3)
    return parser


def main() -> None:
    args = _parser().parse_args()
    try:
        settings = Settings()
        payload = asyncio.run(_enqueue(args, settings))
    except ValidationError:
        _fail("INVALID_CONFIGURATION", 2)
    except Exception as exc:
        for error_type, (code, exit_code) in _PROBLEM_CODES.items():
            if isinstance(exc, error_type):
                _fail(code, exit_code)
        _fail("SEMANTIC_MAP_ENQUEUE_FAILED", 4)
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True))


def _fail(code: str, exit_code: int) -> NoReturn:
    print(
        json.dumps({"status": "failed", "code": code}, separators=(",", ":"), sort_keys=True),
        file=sys.stderr,
    )
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
