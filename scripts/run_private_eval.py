"""Run the product RAG pipeline against a private golden set and emit a report.

Drives the real HTTP API (login, conversations, queries), reconstructs the
retrieval ranking from the retrieval trace, judges answer faithfulness with
the configured chat provider, and writes a text-free RagEvaluationReport.

Credentials come from the environment (EMBEDDING_API_KEY / DEEPSEEK_API_KEY).
The report is only written when the caller explicitly attests that the live
credentials used are injected at runtime and never committed.

Usage:
    uv run python scripts/run_private_eval.py \
        --golden "/path/outside/repo/rag-golden-os-v1.jsonl" \
        --output .local/evals/rag/private-os/report.json \
        --attest-credentials-rotated
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

from evals.rag.report import (
    CitationObservation,
    FaithfulnessObservation,
    RagCaseObservation,
    build_rag_report,
    write_report,
)
from study_agent.config import Settings
from study_agent.infrastructure.db.models import RetrievalSnapshotModel
from study_agent.infrastructure.db.session import Database
from study_agent.providers.factory import build_provider_registry
from study_agent.providers.protocols import JsonCompletionPrompt, JsonCompletionProvider

_TERMINAL_STATUSES = {"answered", "abstained", "failed", "invalidated"}
_POLL_INTERVAL_SECONDS = 2.0
_POLL_TIMEOUT_SECONDS = 240.0
_GENERAL_KNOWLEDGE_BASIS = "ai_general_knowledge"
_FALLBACK_REFUSAL_CODE = "GENERAL_KNOWLEDGE_FALLBACK"

_JUDGE_SYSTEM_PROMPT = (
    "你是严格的评分器。给定问题、模型回答、引用的证据文本和参考答案要点，"  # noqa: RUF001
    "把回答拆解成独立论断（claims），逐条判断该论断是否被证据或参考要点支持。"  # noqa: RUF001
    '只输出 JSON：{"claims": [{"text": "...", "supported": true|false}]}。'  # noqa: RUF001
    "不确定或证据不足的论断一律判 supported=false，不要猜测。"  # noqa: RUF001
)


def _snapshot_ranking(snapshot: dict[str, Any]) -> list[str]:
    """Ordered chunk ids from the final cross-round fused candidate list."""
    ordered: list[str] = []
    for item in snapshot.get("evidence_payload") or []:
        evidence = item.get("evidence") if isinstance(item, dict) else None
        chunk_id = evidence.get("chunk_id") if isinstance(evidence, dict) else None
        if isinstance(chunk_id, str) and chunk_id not in ordered:
            ordered.append(chunk_id)
    return ordered


async def _load_snapshot(database_url: str, query_id: str) -> dict[str, Any]:
    database = Database(database_url)
    async with database.system_session("eval-private-runner") as session:
        snapshot = await session.scalar(
            select(RetrievalSnapshotModel).where(RetrievalSnapshotModel.query_id == query_id)
        )
        payload = json.loads(json.dumps(snapshot.evidence_payload)) if snapshot else []
    await database.dispose()
    return {"evidence_payload": payload}


async def _judge_answer(
    settings: Settings,
    question: str,
    answer_markdown: str,
    evidence_texts: dict[str, str],
    reference_points: str,
) -> FaithfulnessObservation | None:
    if not answer_markdown.strip():
        return None
    registry = build_provider_registry(settings)
    try:
        provider = registry.chat()
        if not isinstance(provider, JsonCompletionProvider):
            return None
        payload: dict[str, object] = {
            "question": question,
            "answer_markdown": answer_markdown,
            "evidence": [
                {"id": chunk_id, "text": text[:2000]}
                for chunk_id, text in list(evidence_texts.items())[:8]
            ],
            "reference_answer_points": reference_points[:2000],
        }
        draft = await provider.complete_json(
            JsonCompletionPrompt(
                system_prompt=_JUDGE_SYSTEM_PROMPT,
                payload=payload,
                response_schema_version="faithfulness-judge-1.0",
            )
        )
    finally:
        await registry.aclose()
    claims = draft.payload.get("claims")
    if not isinstance(claims, list) or not claims:
        return None
    supported = 0
    total = 0
    for claim in claims:
        if not isinstance(claim, dict) or not isinstance(claim.get("text"), str):
            continue
        total += 1
        supported += 1 if claim.get("supported") is True else 0
    if total == 0:
        return None
    return FaithfulnessObservation(
        score=supported / total,
        supported_claims=supported,
        total_claims=total,
        judge_model=settings.chat_model,
    )


async def run(golden_path: Path, args: argparse.Namespace) -> int:
    queries: list[dict[str, Any]] = []
    for line in golden_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            if record.get("record_type") == "query":
                queries.append(record)
    if not queries:
        raise SystemExit("golden set contains no query records")

    settings = Settings(_env_file=None)
    client = httpx.Client(base_url=args.api_base, timeout=60, trust_env=False)
    login = client.post(
        "/api/v1/auth/login",
        json={"email": args.email, "password": args.password},
    )
    login.raise_for_status()
    courses = client.get("/api/v1/courses").raise_for_status().json()
    course = next((c for c in courses if c["title"] == args.course_title), None)
    if course is None:
        raise SystemExit(f"course not found: {args.course_title}")

    observations: list[RagCaseObservation] = []
    for index, record in enumerate(queries, start=1):
        started = time.monotonic()
        conversation_id = (
            client.post(
                "/api/v1/courses/{}/conversations".format(course["id"]),
                json={"title": f"eval-{record['id']}"},
            )
            .raise_for_status()
            .json()["id"]
        )
        created = (
            client.post(
                f"/api/v1/courses/{course['id']}/queries",
                json={"question": record["query"], "conversation_id": conversation_id},
            )
            .raise_for_status()
            .json()
        )
        query_id = created["id"]
        snapshot: dict[str, Any] = {}
        deadline = time.monotonic() + _POLL_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            snapshot = client.get(f"/api/v1/queries/{query_id}").raise_for_status().json()
            if snapshot.get("status") in _TERMINAL_STATUSES:
                break
            await asyncio.sleep(_POLL_INTERVAL_SECONDS)
        latency_ms = (time.monotonic() - started) * 1000
        answer = snapshot.get("answer") or {}
        answer_basis = str(answer.get("answer_basis") or "").lower()
        general_fallback = answer_basis == _GENERAL_KNOWLEDGE_BASIS
        # Course-grounding semantics: a general-knowledge fallback answer does
        # not count as a course-evidence answer for this evaluation. A failed
        # query also produced no course-grounded answer — counting it as
        # "answered without citations" would corrupt the coverage metric.
        failed = snapshot.get("status") not in ("answered", "abstained") or not answer
        abstained = (
            failed
            or answer.get("status") == "abstained"
            or snapshot.get("status") == "abstained"
            or general_fallback
        )
        refusal = (answer.get("refusal") or {}).get("code")
        if general_fallback and not refusal:
            refusal = _FALLBACK_REFUSAL_CODE
        if failed and not refusal:
            refusal = f"QUERY_{str(snapshot.get('status') or 'unknown').upper()}"
        citations = [
            CitationObservation(chunk_id=citation["chunk_id"], supported=True)
            for citation in (answer.get("citations") or [])
        ]
        stored_snapshot = await _load_snapshot(args.database_url, query_id)
        retrieved = _snapshot_ranking(stored_snapshot)

        faithfulness: FaithfulnessObservation | None = None
        if not abstained and answer.get("answer_markdown"):
            evidence_texts = {
                citation["chunk_id"]: citation["quote"]
                for citation in (answer.get("citations") or [])
            }
            faithfulness = await _judge_answer(
                settings,
                record["query"],
                answer.get("answer_markdown") or "",
                evidence_texts,
                str(record.get("reference_answer_points") or ""),
            )

        observations.append(
            RagCaseObservation(
                query_id=record["id"],
                provider_boundary="live-provider",
                external_provider_called=True,
                retrieved_chunk_ids=retrieved,
                citations=citations,
                abstained=bool(abstained),
                refusal_code=refusal,
                latency_ms=latency_ms,
                faithfulness=faithfulness,
            )
        )
        print(
            f"[{index}/{len(queries)}] {record['id']} status={snapshot.get('status')} "
            f"retrieved={len(retrieved)} citations={len(citations)} "
            f"faithful={faithfulness.score if faithfulness else 'n/a'}"
        )

    report = build_rag_report(
        golden_path,
        observations,
        credentials_rotated=args.attest_credentials_rotated,
        limit=10,
    )
    output = write_report(report, args.output)
    print(f"report written: {output}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--golden", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--api-base", default="http://127.0.0.1:8001")
    parser.add_argument("--email", default="corpus@local.dev")
    parser.add_argument("--password", required=True)
    parser.add_argument("--course-title", default="操作系统")
    parser.add_argument(
        "--database-url",
        default="postgresql+asyncpg://study_agent@127.0.0.1:54329/study_agent_eval",
    )
    parser.add_argument(
        "--attest-credentials-rotated",
        action="store_true",
        help="attest that live credentials are runtime-injected and never committed",
    )
    args = parser.parse_args(argv)
    if not args.attest_credentials_rotated:
        raise SystemExit("live evaluation requires --attest-credentials-rotated (keys stay in env)")
    return asyncio.run(run(args.golden, args))


if __name__ == "__main__":
    sys.exit(main())
