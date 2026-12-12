"""Semi-automatic private golden-set builder for course RAG evaluation.

Extracts questions from locally curated Markdown sources, proposes candidate
chunks from the active course corpus, and walks a human through relevance
confirmation. Output stays outside the repository (course-materials folder).

Usage:
    uv run python -m evals.rag.build_private_golden \
        --course-title 操作系统 \
        --source "考试/操作系统综合习题集_分类详解版.md" \
        --source "考试/2023-2024B试题整理与详解.md" \
        --output "/path/outside/repo/rag-golden-os-v1.review.jsonl"

Two source formats are supported and auto-detected per file:
- workbook: "## 1.1 标题" sections with "**题目**" / "**答案**" blocks
- paper: "## 一、题名" sections with "### 题目" / "### 标准答案与讲解" blocks
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import SecretStr
from sqlalchemy import select

from study_agent.config import Settings
from study_agent.infrastructure.db.models import (
    CourseModel,
    DocumentModel,
    RevisionChunkModel,
)
from study_agent.infrastructure.db.session import Database
from study_agent.modules.retrieval.tokenizer import ChineseTokenizer

_MACHINE_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_TOP_CANDIDATES = 8


@dataclass(frozen=True, slots=True)
class Question:
    source: str
    query: str
    answer_points: str
    expect_abstain: bool = False


def _question_id(query: str) -> str:
    return "q-" + hashlib.sha256(query.encode("utf-8")).hexdigest()[:24]


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------------------
# Source extraction
# ---------------------------------------------------------------------------


def extract_workbook(text: str, source: str) -> list[Question]:
    """Question bank format: '## N.N 标题' with **题目** / **答案** blocks."""
    questions: list[Question] = []
    sections = re.split(r"^## ", text, flags=re.MULTILINE)[1:]
    for section in sections:
        header = section.splitlines()[0]
        if not re.match(r"\d+\.\d+", header) or header.startswith("0."):
            continue
        question_match = re.search(r"\*\*题目\*\*\s*\n(.*?)(?=\n\*\*|\Z)", section, re.DOTALL)
        answer_match = re.search(r"\*\*答案\*\*\s*\n(.*?)(?=\n\*\*|\Z)", section, re.DOTALL)
        if not question_match or not answer_match:
            continue
        query = _clean(question_match.group(1))
        answer = _clean(answer_match.group(1))
        if query:
            questions.append(Question(source=source, query=query, answer_points=answer))
    return questions


_ANSWER_HEADER = re.compile(
    r"### (?:标准答案|本题最终答案|最终答案|参考答案|答案|讲解)\s*\n(.*?)(?=\n### |\Z)",
    re.DOTALL,
)


def extract_paper(text: str, source: str) -> list[Question]:
    """Exam transcription format: '## 一、...' with 题目/答案 variant blocks."""
    questions: list[Question] = []
    sections = re.split(r"^## ", text, flags=re.MULTILINE)[1:]
    for section in sections:
        header = section.splitlines()[0]
        if re.match(r"\d+\.\d+", header) or header.startswith(("使用说明", "来源")):
            continue
        question_match = re.search(r"### 题目\s*\n(.*?)(?=\n### |\Z)", section, re.DOTALL)
        answer_match = _ANSWER_HEADER.search(section)
        if not question_match or not answer_match:
            continue
        query = _clean(question_match.group(1))
        answer = _clean(answer_match.group(1))
        if query:
            questions.append(Question(source=source, query=query, answer_points=answer))
    return questions


def extract_file(path: Path) -> list[Question]:
    text = path.read_text(encoding="utf-8")
    source = path.name
    workbook = extract_workbook(text, source)
    if workbook:
        return workbook
    return extract_paper(text, source)


# ---------------------------------------------------------------------------
# Candidate chunks from the active course corpus
# ---------------------------------------------------------------------------


async def load_course_chunks(database_url: str, course_title: str) -> list[dict[str, Any]]:
    settings = Settings(_env_file=None, database_url=SecretStr(database_url))
    database = Database(settings.database_url.get_secret_value())
    tokenizer = ChineseTokenizer(settings.course_terms)
    async with database.system_session("eval-golden-builder") as session:
        course_id = await session.scalar(
            select(CourseModel.id).where(CourseModel.title == course_title)
        )
        if course_id is None:
            raise SystemExit(f"course not found: {course_title}")
        revision_ids = (
            (
                await session.execute(
                    select(DocumentModel.active_revision_id)
                    .where(
                        DocumentModel.course_id == course_id,
                        DocumentModel.deletion_epoch == 0,
                    )
                    .order_by(DocumentModel.active_revision_id)
                )
            )
            .scalars()
            .all()
        )
        # Labeling may run before activation: preview chunks carry the same
        # content-derived chunk ids, so labels stay valid after switching.
        preview_ids = (
            (
                await session.execute(
                    select(DocumentModel.preview_revision_id).where(
                        DocumentModel.course_id == course_id,
                        DocumentModel.preview_revision_id.is_not(None),
                        DocumentModel.deletion_epoch == 0,
                    )
                )
            )
            .scalars()
            .all()
        )
        revision_ids = list(dict.fromkeys([*revision_ids, *preview_ids]))
        rows = (
            (
                await session.execute(
                    select(RevisionChunkModel).where(
                        RevisionChunkModel.revision_id.in_(revision_ids)
                    )
                )
            )
            .scalars()
            .all()
        )
    await database.dispose()
    return [
        {"chunk_id": row.id, "text": row.text, "tokens": tokenizer.tokenize(row.text)}
        for row in rows
    ]


_FALLBACK_TOKENIZER = ChineseTokenizer(())


def propose_candidates(query: str, chunks: list[dict[str, str]]) -> list[dict[str, str]]:
    query_tokens = set(_FALLBACK_TOKENIZER.tokenize(query))
    scored: list[tuple[float, dict[str, str]]] = []
    for chunk in chunks:
        overlap = len(query_tokens.intersection(chunk["tokens"]))
        if overlap:
            scored.append((overlap / (len(query_tokens) ** 0.5 + 1), chunk))
    scored.sort(key=lambda item: -item[0])
    return [chunk for _, chunk in scored[:_TOP_CANDIDATES]]


# ---------------------------------------------------------------------------
# Interactive labeling
# ---------------------------------------------------------------------------


def label(questions: list[Question], chunks: list[dict[str, str]], output: Path) -> None:
    done: list[dict[str, object]] = []
    if output.exists():
        done = [
            json.loads(line)
            for line in output.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        labeled_ids = {item["query_id"] for item in done}
        questions = [q for q in questions if _question_id(q.query) not in labeled_ids]
        print(f"resuming: {len(done)} already labeled, {len(questions)} remaining")

    for index, question in enumerate(questions, start=1):
        print(f"\n=== [{index}/{len(questions)}] {question.source} ===")
        print(f"Q: {question.query}")
        preview = question.answer_points[:160] + ("…" if len(question.answer_points) > 160 else "")
        print(f"A: {preview}")
        candidates = propose_candidates(question.query, chunks)
        for rank, chunk in enumerate(candidates, start=1):
            excerpt = _clean(chunk["text"])[:110]
            print(f"  [{rank}] {chunk['chunk_id'][:20]}… {excerpt}")
        raw = input("relevant ranks (comma sep, 'n'=none, 's'=skip, 'q'=quit): ").strip()
        if raw == "q":
            break
        if raw == "s":
            continue
        chosen: list[str] = []
        if raw != "n":
            for token in raw.split(","):
                if not token.strip().isdigit() or not 1 <= int(token) <= len(candidates):
                    print(f"  ignoring invalid rank: {token}")
                    continue
                chosen.append(candidates[int(token) - 1]["chunk_id"])
        done.append(
            {
                "schema_version": "1.0",
                "record_type": "query",
                "id": _question_id(question.query),
                "split": "train",
                "query": question.query,
                "relevant_chunk_ids": chosen,
                "expect_abstain": question.expect_abstain and not chosen,
                "reference_answer_points": question.answer_points,
                "source": question.source,
            }
        )
        output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with output.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(done[-1], ensure_ascii=False) + "\n")
        print(f"  saved ({len(done)} total)")
    print(f"\nlabeled total: {len(done)} -> {output}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--course-title", required=True)
    parser.add_argument("--source", action="append", required=True, type=Path)
    default_root = Path.home() / "Desktop/学校/操作系统/考试"
    parser.add_argument("--source-root", type=Path, default=default_root)
    parser.add_argument(
        "--database-url",
        default=("postgresql+asyncpg://study_agent@127.0.0.1:54329/study_agent_eval"),
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--list-only", action="store_true", help="extract questions without labeling"
    )
    args = parser.parse_args(argv)

    questions: list[Question] = []
    for source in args.source:
        path = source if source.is_absolute() else args.source_root / source
        extracted = extract_file(path)
        print(f"{path.name}: {len(extracted)} questions")
        questions.extend(extracted)
    if not questions:
        raise SystemExit("no questions extracted; check the source format")
    if args.list_only:
        for question in questions:
            print(f"- [{question.source}] {question.query}")
        return 0
    chunks = asyncio.run(load_course_chunks(args.database_url, args.course_title))
    print(f"corpus chunks: {len(chunks)}")
    label(questions, chunks, args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
