"""Runtime entry point for the single-concurrency semantic map runner."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import socket
import sys
from contextlib import suppress
from typing import NoReturn

from pydantic import ValidationError

from study_agent.config import Settings
from study_agent.infrastructure.db.session import Database
from study_agent.modules.semantic_map.jobs import SemanticMapJobRunner


def _runner(settings: Settings, database: Database) -> SemanticMapJobRunner:
    runner_id = f"semantic-map:{socket.gethostname()}:{os.getpid()}"
    return SemanticMapJobRunner(
        database,
        repository_lease_seconds=settings.semantic_map_runner_lease_seconds,
        max_attempts=settings.semantic_map_build_max_attempts,
        retry_delay_seconds=settings.semantic_map_build_retry_seconds,
        runner_id=runner_id,
        heartbeat_seconds=max(1.0, settings.semantic_map_runner_lease_seconds / 3),
    )


async def _run(args: argparse.Namespace, settings: Settings) -> list[str]:
    database = Database(settings.database_url.get_secret_value())
    runner = _runner(settings, database)
    stop = asyncio.Event()

    def _request_stop(*_: object) -> None:
        stop.set()

    loop = asyncio.get_running_loop()
    for signal_name in ("SIGINT", "SIGTERM"):
        signal_number = getattr(signal, signal_name, None)
        if signal_number is None:
            continue
        with suppress(NotImplementedError):  # pragma: no cover - platform dependent
            loop.add_signal_handler(signal_number, _request_stop)

    outcomes: list[str] = []
    try:
        while not stop.is_set():
            outcome = await runner.run_once()
            if outcome is not None:
                outcomes.append(outcome)
                continue
            if args.run_once:
                break
            try:
                await asyncio.wait_for(stop.wait(), timeout=args.poll_seconds)
            except TimeoutError:
                continue
    finally:
        await database.dispose()
    return outcomes


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="study-agent-semantic-map-runner",
        description="Process durable semantic map rebuild jobs using stored embeddings.",
    )
    parser.add_argument(
        "--run-once",
        action="store_true",
        help="drain currently claimable jobs and exit",
    )
    parser.add_argument("--poll-seconds", type=float, default=None)
    parser.add_argument("--json", action="store_true", help="print a machine-readable summary")
    return parser


def main() -> None:
    args = _parser().parse_args()
    try:
        settings = Settings()
    except ValidationError:
        _fail("INVALID_CONFIGURATION", 2)
    if args.poll_seconds is not None:
        if args.poll_seconds <= 0:
            _fail("INVALID_POLL_SECONDS", 2)
        args.poll_seconds = args.poll_seconds
    else:
        args.poll_seconds = settings.semantic_map_runner_poll_seconds
    outcomes = asyncio.run(_run(args, settings))
    payload = {"status": "ok", "processed": len(outcomes), "outcomes": outcomes}
    if args.json:
        print(json.dumps(payload, separators=(",", ":"), sort_keys=True))
    else:
        print(
            f"[semantic-map-runner] processed={payload['processed']} "
            f"outcomes={','.join(outcomes) or '-'}",
            flush=True,
        )


def _fail(code: str, exit_code: int) -> NoReturn:
    print(
        json.dumps({"status": "failed", "code": code}, separators=(",", ":"), sort_keys=True),
        file=sys.stderr,
    )
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
