"""Remap golden labels onto re-chunked corpus via token-containment matching.

When the chunker version changes, every chunk id changes and existing golden
labels dangle. This one-off operational script recovers the old chunk texts
from the auto-label audit log, matches each against the re-chunked corpus by
token containment, and writes a remapped golden file.

Usage:
    uv run python -m evals.rag.remap_golden_labels
(paths are configured for the current OS regression; edit for other courses)
"""

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pydantic import SecretStr

from evals.rag.build_private_golden import load_course_chunks
from study_agent.config import Settings
from study_agent.modules.retrieval.tokenizer import ChineseTokenizer

DB = "postgresql+asyncpg://study_agent@127.0.0.1:54329/study_agent_eval"
GOLDEN_DIR = Path.home() / "Desktop/学校/操作系统/考试/golden"
GOLDEN_V1 = GOLDEN_DIR / "rag-golden-os-v1.jsonl"
AUDIT = GOLDEN_DIR / "rag-golden-os-v1.audit.jsonl"
GOLDEN_V2 = GOLDEN_DIR / "rag-golden-os-v2.jsonl"
THRESHOLD = 0.7


async def load_v1_texts_from_audit(audit: Path) -> dict[str, str]:
    texts: dict[str, str] = {}
    for line in audit.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        texts[rec["chunk_id"]] = rec["chunk_text"]
    return texts


async def load_v2_chunks(database_url: str, course_title: str, tokenizer: ChineseTokenizer):
    return await load_course_chunks(database_url, course_title)


def main() -> int:
    settings = Settings(_env_file=None, database_url=SecretStr(DB))
    tokenizer = ChineseTokenizer(settings.course_terms)

    v1_texts = asyncio.run(load_v1_texts_from_audit(AUDIT))
    print(f"v1 texts in audit log: {len(v1_texts)}")

    chunks = asyncio.run(load_course_chunks(DB, "操作系统"))
    for c in chunks:
        c["tokens"] = set(c["tokens"])
    print(f"v2 chunks: {len(chunks)}")

    records = [
        json.loads(line)
        for line in GOLDEN_V1.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    out, mapped, unmapped = [], 0, 0
    all_new_ids: set[str] = set()
    for r in records:
        if r["record_type"] != "query":
            continue
        new_labels: list[str] = []
        if not r["expect_abstain"]:
            for old_id in r["relevant_chunk_ids"]:
                old_text = v1_texts.get(old_id)
                if not old_text:
                    unmapped += 1
                    continue
                old_tokens = set(tokenizer.tokenize(old_text))
                if not old_tokens:
                    unmapped += 1
                    continue
                best: tuple[float, str] | None = None
                for c in chunks:
                    overlap = len(old_tokens & c["tokens"]) / len(old_tokens)
                    if overlap >= THRESHOLD and (best is None or overlap > best[0]):
                        best = (overlap, c["chunk_id"])
                if best:
                    new_labels.append(best[1])
                    mapped += 1
                else:
                    unmapped += 1
        new_labels = list(dict.fromkeys(new_labels))
        r["relevant_chunk_ids"] = new_labels
        all_new_ids.update(new_labels)
        out.append(r)

    chunk_records = [
        {"schema_version": "1.0", "record_type": "chunk", "id": cid} for cid in sorted(all_new_ids)
    ]
    GOLDEN_V2.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in chunk_records)
        + "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out),
        encoding="utf-8",
    )
    empty = sum(
        1
        for r in out
        if r["record_type"] == "query" and not r["expect_abstain"] and not r["relevant_chunk_ids"]
    )
    print(f"label remap: {mapped} mapped, {unmapped} unmapped/dropped")
    print(f"answerable with empty labels after remap: {empty}")
    print(f"written: {GOLDEN_V2}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
