"""Recover reviewed relations only when the frozen evidence explicitly states them."""

from __future__ import annotations

import re
import unicodedata

from study_agent.modules.knowledge_dictionary.evidence import DictionaryEvidenceBundle
from study_agent.modules.knowledge_graph.terminology import TERMS

# Accept an equation (possibly with a spelled-out middle operand), not two nearby acronyms.
_RECIPROCAL = re.compile(
    r"(?<![a-z0-9_])(?:IPC\s*=\s*(?:每(?:个时钟)?周期完成的指令数\s*=\s*)?1\s*/\s*CPI"
    r"|CPI\s*=\s*1\s*/\s*IPC)(?![a-z0-9_])",
    re.I,
)
_SCHEDULING = re.compile(
    r"非线性流水线(?:任务启动|的)?调度[\s,]*(?:就是|是指)[^。!?;\n]{3,150}[。.]"
)


def reviewed_relation(bundle: DictionaryEvidenceBundle) -> tuple[str, str, str] | None:
    """Return the target label, explanatory text and current source handle."""
    if bundle.concept_label == TERMS["cpi"].label:
        for chunk in bundle.chunks:
            equation = _RECIPROCAL.search(unicodedata.normalize("NFKC", chunk.text))
            if equation:
                return TERMS["ipc"].label, equation.group(), chunk.handle
    if bundle.concept_label == "非线性流水线任务启动调度":
        for chunk in bundle.chunks:
            statement = _SCHEDULING.search(unicodedata.normalize("NFKC", chunk.text))
            if statement:
                return "流水线", statement.group(), chunk.handle
    return None
