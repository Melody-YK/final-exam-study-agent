"""Recognize evidence for the two parts of the course's pipeline definition."""

# ruff: noqa: RUF001 -- Patterns match full-width punctuation and letters in Chinese course material.
from __future__ import annotations

import re
from collections.abc import Iterable

# Match descriptions of dividing the work, not a list of hardware or stage timings.
_SPLIT = re.compile(
    r"分段|(?:拆|分|划|切)[^。！？\n]{0,14}(?:子任务|阶段|工序|步骤|功能段|[多几若干数个]段)"
    r"|(?:任务|指令)[^。！？\n]{0,12}(?:依次|逐段)[^。！？\n]{0,12}(?:阶段|部件|功能段)"
)
_OVERLAP = re.compile(
    r"重叠执行|重叠处理|交叠执行|时间上重叠|在不同[^。！？\n]{0,12}段[^。！？\n]{0,12}(?:同时|并行|重叠)"
    r"|同时[^。！？\n]{0,12}(?:不同|各自)[^。！？\n]{0,6}段"
)
_DISTINCT_TASKS = re.compile(
    r"(?:不同的?|多[个条项]|各个|另一个|后一[个条项]?|下一[个条项]?)\s*(?:任务|指令)"
    r"|(?:任务|指令)\s*[AＡ甲1一].{0,100}(?:任务|指令)\s*[BＢ乙2二]"
)
_DISTINCT_STAGES = re.compile(
    r"(?:不同|各自|各个|各)的?(?:功能|处理|执行|流水|阶)?(?:段|工序|步骤|部件)"
)
_CONCURRENT = re.compile(r"重叠|交叠|同时|同一(?:拍|时刻|周期)|并行")
_FETCH_EXECUTE = re.compile(
    r"第\s*k\s*条[「“]?执行[」”]?\s*[与和]\s*第\s*k\s*[+＋]\s*1\s*条"
    r"[「“]?取指[」”]?\s*同时进行",
    re.I,
)
_HANDOFF = re.compile(
    r"(?:前一|上一)[^。！？\n]{0,18}(?:下一|后续|第二)[^。！？\n]{0,4}段"
    r"[^。！？\n]{0,40}(?:后一|下一|另一个)[^。！？\n]{0,25}(?:前一|上一|第一|空出|空闲)[^。！？\n]{0,8}段"
)


def _describes_overlapping_tasks(text: str) -> bool:
    return bool(
        _HANDOFF.search(text)
        or overlap_example(text)
        or (
            _DISTINCT_TASKS.search(text)
            and _DISTINCT_STAGES.search(text)
            and _CONCURRENT.search(text)
        )
    )


def overlap_example(text: str) -> str | None:
    match = _FETCH_EXECUTE.search(text)
    return match.group() if match else None


def _supports_overlap(text: str) -> bool:
    return bool(_OVERLAP.search(text)) or _describes_overlapping_tasks(text)


def pipeline_source_ids(text_by_id: dict[str, str]) -> set[str]:
    """Reserve a source for each mechanism before the evidence budget is applied."""
    result = set()
    concrete = any(overlap_example(text) for text in text_by_id.values())
    for supports in (_SPLIT.search, overlap_example if concrete else _supports_overlap):
        for chunk_id, text in text_by_id.items():
            if supports(text):
                result.add(chunk_id)
                break
    return result


def pipeline_evidence_complete(texts: Iterable[str]) -> bool:
    chunks = tuple(texts)
    return any(_SPLIT.search(text) for text in chunks) and any(
        _supports_overlap(text) for text in chunks
    )


def pipeline_definition_complete(text: str) -> bool:
    return bool(_SPLIT.search(text)) and _describes_overlapping_tasks(text)


def reviewed_pipeline_definition(sources: dict[str, str]) -> tuple[str, tuple[str, ...]] | None:
    """Explain the mechanism only when both reviewed teaching statements are present."""
    split_handle = next(
        (
            handle
            for handle, text in sources.items()
            if "一个任务拆成几个子任务" in text and "各交给独立的功能部件" in text
        ),
        None,
    )
    if split_handle is None:
        return None
    for handle, source in sources.items():
        example = overlap_example(source)
        if example:
            definition = (
                "流水线把一个任务拆成依次执行的阶段，由各阶段的功能部件分别完成。"
                "前一个任务进入下一阶段时，后一个任务就可以使用空出的阶段，"
                "使不同任务在不同阶段重叠执行。例如，" + example + "。"
            )
            return definition, tuple(dict.fromkeys((split_handle, handle)))
    return None
