"""Auto-label a private golden set with dense recall plus an LLM relevance judge.

Candidate chunks are ranked by cosine similarity between the reference answer
points and the already-stored chunk embeddings, merged with keyword-overlap
candidates. A chat provider judges each candidate against the full chunk text
and writes a per-decision reason log for human audit.

Usage:
    EMBEDDING_API_KEY=... DEEPSEEK_API_KEY=... CHAT_BASE_URL=... \
    uv run python -m evals.rag.auto_label_golden \
        --course-title 操作系统 \
        --source "考试/操作系统综合习题集_分类详解版.md" \
        --output "/path/outside/repo/rag-golden-os-v1.jsonl" \
        --review-out "/path/outside/repo/rag-golden-os-v1.review.jsonl"
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import SecretStr
from sqlalchemy import select

from evals.rag.build_private_golden import (
    Question,
    _question_id,
    extract_file,
)
from study_agent.config import Settings
from study_agent.infrastructure.db.models import ChunkEmbeddingModel, CourseModel
from study_agent.infrastructure.db.session import Database
from study_agent.modules.retrieval.tokenizer import ChineseTokenizer
from study_agent.providers.errors import ProviderError
from study_agent.providers.factory import build_provider_registry
from study_agent.providers.protocols import (
    JsonCompletionPrompt,
    JsonCompletionProvider,
)

_DENSE_CANDIDATES = 10
_KEYWORD_CANDIDATES = 10
_JUDGE_MAX_CHUNK_CHARS = 1600
_JUDGE_SYSTEM_PROMPT = (
    "你是严格的检索相关性标注员。给定问题、参考答案要点和一段课程资料文本，"  # noqa: RUF001
    "判断这段文本是否包含能实质回答该问题的内容。"
    "标准：文本必须承载答案的实质内容（概念、算法、推导、数据），"  # noqa: RUF001
    "仅仅是话题相关或字面词重叠不算相关。"
    '只输出 JSON：{"relevant": true|false, "reason": "一句话理由"}。'  # noqa: RUF001
)


def _cosine_top(
    query_vector: list[float],
    chunk_vectors: dict[str, list[float]],
    top_k: int,
) -> list[tuple[str, float]]:
    query = np.asarray(query_vector, dtype=np.float32)
    scores: list[tuple[str, float]] = []
    for chunk_id, vector in chunk_vectors.items():
        candidate = np.asarray(vector, dtype=np.float32)
        denom = float(np.linalg.norm(query) * np.linalg.norm(candidate))
        if denom <= 0:
            continue
        scores.append((chunk_id, float(np.dot(query, candidate) / denom)))
    scores.sort(key=lambda item: -item[1])
    return scores[:top_k]


def _keyword_top(
    query: str, chunks: list[dict[str, Any]], tokenizer: ChineseTokenizer, top_k: int
) -> list[str]:
    query_tokens = set(tokenizer.tokenize(query))
    scored: list[tuple[float, str]] = []
    for chunk in chunks:
        overlap = len(query_tokens.intersection(chunk["tokens"]))
        if overlap:
            scored.append((overlap / (len(query_tokens) ** 0.5 + 1), chunk["chunk_id"]))
    scored.sort(key=lambda item: -item[0])
    return [chunk_id for _, chunk_id in scored[:top_k]]


async def _load_chunk_embeddings(
    database_url: str, chunk_ids: set[str]
) -> tuple[dict[str, list[float]], dict[str, str]]:
    database = Database(database_url)
    vectors: dict[str, list[float]] = {}
    model_ids: dict[str, str] = {}
    async with database.system_session("eval-auto-label") as session:
        rows = (
            await session.execute(
                select(
                    ChunkEmbeddingModel.chunk_id,
                    ChunkEmbeddingModel.embedding,
                    ChunkEmbeddingModel.embedding_model_id,
                ).where(ChunkEmbeddingModel.chunk_id.in_(chunk_ids))
            )
        ).all()
        for chunk_id, embedding, model_id in rows:
            vectors[chunk_id] = list(embedding)
            model_ids[chunk_id] = model_id
    await database.dispose()
    return vectors, model_ids


async def _judge_candidate(
    settings: Settings,
    question: str,
    answer_points: str,
    chunk_text: str,
) -> tuple[bool, str]:
    registry = build_provider_registry(settings)
    try:
        provider = registry.chat()
        if not isinstance(provider, JsonCompletionProvider):
            raise SystemExit("chat provider does not support JSON completion")
        draft = await provider.complete_json(
            JsonCompletionPrompt(
                system_prompt=_JUDGE_SYSTEM_PROMPT,
                payload={
                    "question": question,
                    "reference_answer_points": answer_points[:1600],
                    "chunk_text": chunk_text[:_JUDGE_MAX_CHUNK_CHARS],
                },
                response_schema_version="relevance-judge-1.0",
            )
        )
    finally:
        await registry.aclose()
    relevant = draft.payload.get("relevant") is True
    reason = str(draft.payload.get("reason") or "")
    return relevant, reason


def _question_query_text(question: Question) -> str:
    return f"{question.query}\n{question.answer_points[:400]}"


async def auto_label(args: argparse.Namespace) -> int:
    questions: list[Question] = []
    for source in args.source:
        path = source if source.is_absolute() else args.source_root / source
        extracted = extract_file(path)
        print(f"{path.name}: {len(extracted)} questions")
        questions.extend(extracted)
    if not questions:
        raise SystemExit("no questions extracted")
    unique_questions: list[Question] = []
    seen_ids: set[str] = set()
    for question in questions:
        question_id = _question_id(question.query)
        if question_id in seen_ids:
            print(f"dedupe: {question.query[:40]}")
            continue
        seen_ids.add(question_id)
        unique_questions.append(question)
    questions = unique_questions
    print(f"unique questions: {len(questions)}")

    settings = Settings(_env_file=None, database_url=SecretStr(args.database_url))
    database = Database(settings.database_url.get_secret_value())
    tokenizer = ChineseTokenizer(settings.course_terms)
    async with database.system_session("eval-auto-label") as session:
        course_id = await session.scalar(
            select(CourseModel.id).where(CourseModel.title == args.course_title)
        )
        if course_id is None:
            raise SystemExit(f"course not found: {args.course_title}")
    await database.dispose()

    from evals.rag.build_private_golden import load_course_chunks

    chunks = await load_course_chunks(args.database_url, args.course_title)
    by_id = {chunk["chunk_id"]: chunk for chunk in chunks}
    print(f"chunks: {len(chunks)}")

    chunk_vectors, model_ids = await _load_chunk_embeddings(args.database_url, set(by_id))
    embedding_model_id = next(iter(model_ids.values()), None)
    print(f"stored embeddings: {len(chunk_vectors)} (model {embedding_model_id})")

    registry = build_provider_registry(settings)
    try:
        embedding_provider = registry.embedding()
        answer_vectors = await embedding_provider.embed_documents(
            [_question_query_text(question) for question in questions]
        )
    finally:
        await registry.aclose()

    output_parent = args.output.parent
    output_parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    review_handle = args.review_out.open("w", encoding="utf-8") if args.review_out else None

    records: list[dict[str, Any]] = []
    for index, question in enumerate(questions, start=1):
        dense_scores = _cosine_top(answer_vectors[index - 1], chunk_vectors, _DENSE_CANDIDATES)
        keyword_ids = _keyword_top(
            _question_query_text(question), chunks, tokenizer, _KEYWORD_CANDIDATES
        )
        candidate_ids: list[str] = []
        for chunk_id, _score in dense_scores:
            if chunk_id not in candidate_ids:
                candidate_ids.append(chunk_id)
        for chunk_id in keyword_ids:
            if chunk_id not in candidate_ids:
                candidate_ids.append(chunk_id)

        chosen: list[str] = []
        for chunk_id in candidate_ids:
            chunk = by_id[chunk_id]
            dense_rank = next(
                (r for r, (cid, _) in enumerate(dense_scores, start=1) if cid == chunk_id),
                None,
            )
            try:
                try:
                    relevant, reason = await _judge_candidate(
                        settings,
                        question.query,
                        question.answer_points,
                        chunk["text"],
                    )
                except ProviderError:
                    await asyncio.sleep(5)
                    relevant, reason = await _judge_candidate(
                        settings,
                        question.query,
                        question.answer_points,
                        chunk["text"],
                    )
            except (ProviderError, SystemExit) as exc:
                reason = f"judge error: {exc}"
                relevant = False
            verdict = "RELEVANT" if relevant else "skip"
            kw_mark = "-" if chunk_id in keyword_ids else ""
            print(
                f"[{index}/{len(questions)}] {verdict} dense#{dense_rank} kw#{kw_mark} "
                f"{chunk_id[:24]} | {reason[:70]}"
            )
            if review_handle:
                review_handle.write(
                    json.dumps(
                        {
                            "query_id": _question_id(question.query),
                            "query": question.query,
                            "chunk_id": chunk_id,
                            "dense_rank": dense_rank,
                            "relevant": relevant,
                            "reason": reason,
                            "chunk_text": chunk["text"],
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
            if relevant and chunk_id not in chosen:
                chosen.append(chunk_id)

        record = {
            "schema_version": "1.0",
            "record_type": "query",
            "id": _question_id(question.query),
            "split": "train",
            "query": question.query,
            "relevant_chunk_ids": chosen,
            "expect_abstain": False,
            "reference_answer_points": question.answer_points,
            "source": question.source,
        }
        records.append(record)
        with args.output.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(f"  -> {len(chosen)} relevant chunks saved")

    if review_handle:
        review_handle.close()
    print(f"\nlabeled {len(records)} questions -> {args.output}")
    if args.review_out:
        print(f"review log -> {args.review_out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--course-title", required=True)
    parser.add_argument("--source", action="append", required=True, type=Path)
    default_root = Path.home() / "Desktop/学校/操作系统/考试"
    parser.add_argument("--source-root", type=Path, default=default_root)
    parser.add_argument(
        "--database-url",
        default="postgresql+asyncpg://study_agent@127.0.0.1:54329/study_agent_eval",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--review-out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.output.exists():
        args.output.unlink()
    if args.review_out.exists():
        args.review_out.unlink()
    return asyncio.run(auto_label(args))


if __name__ == "__main__":
    sys.exit(main())
