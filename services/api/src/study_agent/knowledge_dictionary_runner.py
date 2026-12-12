"""Runtime entry point for durable knowledge dictionary generation jobs."""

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
from study_agent.modules.knowledge_dictionary.jobs import KnowledgeDictionaryJobRunner
from study_agent.providers.factory import build_provider_registry


def _runner(settings: Settings, database: Database) -> KnowledgeDictionaryJobRunner:
    return KnowledgeDictionaryJobRunner(
        database,
        settings,
        provider_registry=build_provider_registry(settings),
        runner_id=f"knowledge-dictionary:{socket.gethostname()}:{os.getpid()}",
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
        with suppress(NotImplementedError):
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
        prog="study-agent-knowledge-dictionary-runner",
        description="Process durable, evidence-backed course dictionary generation jobs.",
    )
    parser.add_argument("--run-once", action="store_true", help="drain claimable jobs and exit")
    parser.add_argument("--poll-seconds", type=float, default=None)
    parser.add_argument("--json", action="store_true", help="print a machine-readable summary")
    return parser


def main() -> None:
    args = _parser().parse_args()
    try:
        settings = Settings()
    except ValidationError:
        _fail("INVALID_CONFIGURATION", 2)
    if args.poll_seconds is not None and args.poll_seconds <= 0:
        _fail("INVALID_POLL_SECONDS", 2)
    if args.poll_seconds is None:
        args.poll_seconds = settings.knowledge_dictionary_runner_poll_seconds
    outcomes = asyncio.run(
        _run(
            args,
            settings,
        )
    )
    payload = {"status": "ok", "processed": len(outcomes), "outcomes": outcomes}
    if args.json:
        print(json.dumps(payload, separators=(",", ":"), sort_keys=True))
    else:
        print(
            f"[knowledge-dictionary-runner] processed={payload['processed']} "
            f"outcomes={','.join(outcomes) or '-'}",
            flush=True,
        )


def _fail(code: str, exit_code: int) -> NoReturn:
    print(
        json.dumps(
            {"status": "failed", "code": code},
            separators=(",", ":"),
            sort_keys=True,
        ),
        file=sys.stderr,
    )
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
