"""Source spellings and search-only aliases for computer architecture terms."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class GraphTerm:
    label: str
    aliases: tuple[str, ...]
    # Only these expressions count as source mentions. Search aliases may be ambiguous.
    mentions: re.Pattern[str]
    fragments: tuple[str, ...] = ()
    legacy_key: str | None = None
    category: str | None = None
    # Alternative spellings precise enough to identify a relation endpoint in prose.
    source_names: tuple[str, ...] = ()


TERMS = {
    "流水线": GraphTerm("流水线", (), re.compile(r"(?<!超)流水线"), category="结构"),
    "超流水线": GraphTerm("超流水线", ("超流水线处理机",), re.compile("超流水线")),
    "超标量": GraphTerm(
        "超标量处理机", ("超标量",), re.compile("超标量"), ("超标",), legacy_key="超标"
    ),
    "互连网络": GraphTerm(
        "互连网络",
        ("网络", "互联网络"),
        re.compile("互[连联]网络"),
        ("网络",),
        legacy_key="网络",
        category="结构",
        source_names=("互联网络",),
    ),
    "指令数据相关": GraphTerm(
        "指令数据相关",
        ("数据相关", "指令相关", "相关"),
        re.compile(r"指令数据相关|数据相关(?!性)|写读(?:相关)?|读写相关|写写相关"),
        ("相关",),
        legacy_key="相关",
        source_names=("数据相关",),
    ),
    "指令发射与完成调度": GraphTerm(
        "指令发射与完成调度",
        ("调度", "指令调度", "多流水线调度"),
        re.compile(r"指令发射与完成调度|多流水线(?:的)?调度|[顺乱]序发射|发射次序|完成次序"),
        ("调度",),
        category="调度方法",
        source_names=("多流水线调度",),
    ),
    "非线性流水线任务启动调度": GraphTerm(
        "非线性流水线任务启动调度",
        ("调度", "非线性流水线调度", "任务启动调度"),
        re.compile(r"非线性流水线(?:任务启动|的)?调度|禁止启动距离|启动循环"),
        ("调度",),
        category="调度方法",
        source_names=("非线性流水线调度", "非线性流水线的调度"),
    ),
    "cpi": GraphTerm(
        "每条指令的平均时钟周期数 (CPI)",
        ("CPI", "每指令周期数"),
        re.compile(r"(?<![a-z0-9])cpi(?![a-z0-9])|每指令(?:平均)?周期数", re.I),
        category="性能指标",
        source_names=("每指令周期数",),
    ),
    "ipc": GraphTerm(
        "每个时钟周期完成的指令数 (IPC)",
        ("IPC", "每周期完成的指令数"),
        re.compile(r"(?<![a-z0-9])ipc(?![a-z0-9])|每(?:个时钟)?周期完成的指令数", re.I),
        category="性能指标",
        source_names=("每周期完成的指令数",),
    ),
    "吞吐率": GraphTerm("吞吐率", ("吞吐",), re.compile("吞吐率"), ("吞吐",), legacy_key="吞吐"),
    "加速比": GraphTerm("加速比", (), re.compile("加速比"), ("加速",), legacy_key="加速"),
}

TERMS_BY_LABEL = {term.label: (key, term) for key, term in TERMS.items()}

_DISCOURSE = re.compile(
    r"^(?:本[章节讲文]|[上下前后][章节]|本讲导航|本章提纲|本章小结|课后练习|"
    r"本节小结|什么|一条|每个|一种|三种|多少|一次|之间|如下|下列|上述)$"
)
_OUTLINE = re.compile("提纲|导航|课后练习|本讲小结|考试范围|题型与分值")
_DEFINITION = re.compile(r"教材定义|定义[:\uff1a]|是指|指的是|设计原则|的特点|的概念[:\uff1a]")
_ARCHITECTURE = re.compile(
    "超标量|超流水线|非线性流水线|指令流水线|指令级并行|多流水线调度|乱序发射|互[连联]网络"
)


def is_discourse(label: str) -> bool:
    return bool(_DISCOURSE.fullmatch(label.strip()))


def architecture_vocabulary(texts: list[str]) -> bool:
    return any(_ARCHITECTURE.search(text) for text in texts)


def add_term_mentions(text: str, tokens: Counter[str]) -> None:
    """Run only on an architecture corpus. Never infer a sense from a bare alias."""
    for key, term in TERMS.items():
        matches = term.mentions.findall(text)
        if matches:
            tokens[key] = len(matches)
        else:
            tokens.pop(key, None)


def evidence_priority(concept: str, heading: str, text: str) -> int:
    """Prefer substantive teaching pages before truncating the occurrence list."""
    if _OUTLINE.search(heading):
        return -1
    term = TERMS.get(concept)
    if term is None:
        return 0
    match = term.mentions.search(heading)
    exact = heading.casefold() in {concept.casefold(), term.label.casefold()}
    definition = bool(_DEFINITION.search(text[:500]))
    alias_heading = any(heading.startswith(alias) for alias in term.aliases)
    return (
        3 * alias_heading
        + 10 * exact
        + 5 * bool(match)
        + 3 * definition
        + bool(match and match.start() == 0)
    )
