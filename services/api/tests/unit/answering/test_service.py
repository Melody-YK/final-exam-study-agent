import pytest

from study_agent.modules.answering.computation import ComputationSandbox
from study_agent.modules.answering.service import TrustedAnswerService
from study_agent.modules.answering.types import AuthorizedEvidence
from study_agent.providers.errors import ProviderError, ProviderErrorCode
from study_agent.providers.protocols import (
    ConversationContextTurn,
    EvidencePrompt,
    StructuredAnswerDraft,
)
from study_contracts import AnswerStatus, Evidence, SourceLocator


def _candidate() -> AuthorizedEvidence:
    return AuthorizedEvidence(
        evidence=Evidence(
            id="evidence-1",
            course_id="course-1",
            document_id="document-1",
            revision_id="revision-1",
            chunk_id="chunk-1",
            text="进程是资源分配的基本单位。",
            content_sha256="c" * 64,
            locator=SourceLocator(kind="page", ordinal=2),
        ),
        document_name="chapter.pdf",
        score=0.9,
        document_deletion_epoch=1,
        provenance=("pdf-native@1.0",),
    )


def _valid_payload() -> dict[str, object]:
    return {
        "status": "answered",
        "answer_markdown": "进程是资源分配的基本单位。",
        "claims": [
            {"id": "claim-1", "text": "进程是资源分配的基本单位。", "citation_ids": ["evidence-1"]}
        ],
        "citations": [
            {
                "id": "evidence-1",
                "document_id": "document-1",
                "revision_id": "revision-1",
                "chunk_id": "chunk-1",
                "document_name": "chapter.pdf",
                "locator": {"kind": "page", "ordinal": 2},
                "quote": "进程是资源分配的基本单位",
                "bounding_boxes": [],
            }
        ],
    }


class RecordingProvider:
    def __init__(self, outcome: StructuredAnswerDraft | Exception) -> None:
        self.outcome = outcome
        self.requests: list[EvidencePrompt] = []

    async def answer(self, request: EvidencePrompt) -> StructuredAnswerDraft:
        self.requests.append(request)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


async def _current() -> bool:
    return True


@pytest.mark.asyncio
async def test_no_active_index_abstains_without_resolving_or_calling_provider() -> None:
    resolutions = 0

    def provider_factory() -> RecordingProvider:
        nonlocal resolutions
        resolutions += 1
        raise AssertionError("provider must not be resolved")

    result = await TrustedAnswerService(provider_factory).answer(
        query_id="query-1",
        question="什么是进程?",
        active_index=False,
        candidates=(),
        sources_are_current=_current,
    )

    assert resolutions == 0
    assert result.answer is not None
    assert result.answer.status is AnswerStatus.ABSTAINED
    assert result.answer.refusal is not None
    assert result.answer.refusal.code == "INDEX_UNAVAILABLE"


@pytest.mark.asyncio
async def test_answer_is_returned_only_after_post_provider_source_recheck() -> None:
    provider = RecordingProvider(StructuredAnswerDraft(payload=_valid_payload(), model="test-chat"))
    checks = 0

    async def changed() -> bool:
        nonlocal checks
        checks += 1
        return False

    result = await TrustedAnswerService(lambda: provider).answer(
        query_id="query-2",
        question="什么是进程?",
        active_index=True,
        candidates=(_candidate(),),
        sources_are_current=changed,
    )

    assert len(provider.requests) == 1
    assert checks == 1
    assert result.answer is not None
    assert result.answer.status is AnswerStatus.ABSTAINED
    assert result.answer.refusal is not None
    assert result.answer.refusal.code == "SOURCE_CHANGED"


@pytest.mark.asyncio
async def test_conversation_context_remains_separate_from_current_evidence() -> None:
    provider = RecordingProvider(StructuredAnswerDraft(payload=_valid_payload(), model="test-chat"))
    context = (
        ConversationContextTurn(
            question="进程是什么?",
            answer_markdown="历史回答不能成为本轮证据。",
        ),
    )

    result = await TrustedAnswerService(lambda: provider).answer(
        query_id="query-context",
        question="它和线程有什么区别?",
        active_index=True,
        candidates=(_candidate(),),
        sources_are_current=_current,
        conversation_context=context,
        standalone_question="进程和线程有什么区别?",
    )

    assert result.answer is not None
    assert result.answer.status is AnswerStatus.ANSWERED
    assert len(provider.requests) == 1
    assert provider.requests[0].conversation_context == context
    assert provider.requests[0].standalone_question == "进程和线程有什么区别?"
    assert [passage.id for passage in provider.requests[0].passages] == ["evidence-1"]


@pytest.mark.asyncio
async def test_provider_timeout_and_invalid_payload_are_normalized_without_answer_text() -> None:
    timeout = RecordingProvider(
        ProviderError(
            ProviderErrorCode.TIMEOUT,
            provider="test-chat",
            retryable=True,
        )
    )
    invalid = RecordingProvider(
        StructuredAnswerDraft(payload={"answer_markdown": "unsupported"}, model="test-chat")
    )

    timeout_result = await TrustedAnswerService(lambda: timeout).answer(
        query_id="query-3",
        question="问题",
        active_index=True,
        candidates=(_candidate(),),
        sources_are_current=_current,
    )
    invalid_result = await TrustedAnswerService(lambda: invalid).answer(
        query_id="query-4",
        question="问题",
        active_index=True,
        candidates=(_candidate(),),
        sources_are_current=_current,
    )

    assert timeout_result.answer is None
    assert timeout_result.failure_code == "PROVIDER_TIMEOUT"
    assert invalid_result.answer is None
    assert invalid_result.failure_code == "PROVIDER_BAD_RESPONSE"


@pytest.mark.asyncio
async def test_forged_citation_metadata_is_repaired_from_authorized_evidence() -> None:
    """A forged chunk_id is server-owned data: the service assembles the real
    metadata from the referenced authorized evidence, so the citation stays
    bound to evidence the quote was verified against."""
    payload = _valid_payload()
    payload["citations"][0]["chunk_id"] = "forged"  # type: ignore[index]
    provider = RecordingProvider(StructuredAnswerDraft(payload=payload, model="test-chat"))

    result = await TrustedAnswerService(
        lambda: provider,
        max_validation_attempts=2,
    ).answer(
        query_id="query-5",
        question="问题",
        active_index=True,
        candidates=(_candidate(),),
        sources_are_current=_current,
    )

    assert result.answer is not None
    assert result.answer.status is AnswerStatus.ANSWERED
    assert result.answer.citations[0].chunk_id == "chunk-1"
    assert result.answer.citations[0].document_name == "chapter.pdf"


async def test_unknown_citation_id_exhaustion_abstains_instead_of_external() -> None:
    """An unknown citation id cannot be repaired — exhaustion must abstain
    rather than answer from external knowledge."""
    payload = _valid_payload()
    payload["citations"][0]["id"] = "evidence-unknown"  # type: ignore[index]
    payload["claims"][0]["citation_ids"] = ["evidence-unknown"]  # type: ignore[index]
    provider = RecordingProvider(StructuredAnswerDraft(payload=payload, model="test-chat"))

    result = await TrustedAnswerService(
        lambda: provider,
        max_validation_attempts=2,
    ).answer(
        query_id="query-5",
        question="问题",
        active_index=True,
        candidates=(_candidate(),),
        sources_are_current=_current,
    )

    assert len(provider.requests) == 2
    assert result.answer is not None
    assert result.answer.status is AnswerStatus.ABSTAINED
    assert result.answer.refusal is not None
    assert result.answer.refusal.code == "INVALID_CITATION"
    assert result.answer.answer_markdown == ""


@pytest.mark.asyncio
async def test_provider_factory_error_is_normalized() -> None:
    def not_configured() -> RecordingProvider:
        raise ProviderError(
            ProviderErrorCode.NOT_CONFIGURED,
            provider="chat",
            retryable=False,
        )

    result = await TrustedAnswerService(not_configured).answer(
        query_id="query-6",
        question="问题",
        active_index=True,
        candidates=(_candidate(),),
        sources_are_current=_current,
    )

    assert result.answer is None
    assert result.failure_code == "PROVIDER_NOT_CONFIGURED"


def _answered_draft() -> StructuredAnswerDraft:
    return StructuredAnswerDraft(payload=_valid_payload(), model="test-chat")


class QueueProvider:
    """Return a pre-planned draft per call so multi-round flows are testable."""

    def __init__(self, outcomes: list[StructuredAnswerDraft]) -> None:
        self.outcomes = list(outcomes)
        self.requests: list[EvidencePrompt] = []

    async def answer(self, request: EvidencePrompt) -> StructuredAnswerDraft:
        self.requests.append(request)
        return self.outcomes.pop(0)


def _needs_computation(code: str) -> StructuredAnswerDraft:
    return StructuredAnswerDraft(
        payload={"kind": "needs_computation", "reason": "需要计算", "code": code},
        model="test-chat",
    )


@pytest.mark.asyncio
async def test_computation_result_is_fed_into_the_next_prompt(tmp_path) -> None:
    stdout_value = "RECOMPUTED_VALUE_42"
    provider = QueueProvider(
        [
            _needs_computation(f'print("{stdout_value}")'),
            _answered_draft(),
        ]
    )
    service = TrustedAnswerService(
        lambda: provider,
        computation=ComputationSandbox(work_root=tmp_path),
    )

    result = await service.answer(
        query_id="query-7",
        question="求最大文件大小",
        active_index=True,
        candidates=(_candidate(),),
        sources_are_current=_current,
    )

    assert len(provider.requests) == 2
    assert result.answer is not None
    assert result.answer.status is AnswerStatus.ANSWERED
    second_request = str(provider.requests[1].computation_results)
    assert stdout_value in second_request


@pytest.mark.asyncio
async def test_computation_budget_exhaustion_converges_on_an_answer(tmp_path) -> None:
    provider = QueueProvider(
        [
            _needs_computation("print(1)"),
            _needs_computation("print(2)"),
            _answered_draft(),
        ]
    )
    service = TrustedAnswerService(
        lambda: provider,
        computation=ComputationSandbox(work_root=tmp_path),
        max_computation_rounds=1,
    )

    result = await service.answer(
        query_id="query-8",
        question="求最大文件大小",
        active_index=True,
        candidates=(_candidate(),),
        sources_are_current=_current,
    )

    assert len(provider.requests) == 3
    exhausted_note = str(provider.requests[2].computation_results)
    assert "budget exhausted" in exhausted_note
    assert result.answer is not None
    assert result.answer.status is AnswerStatus.ANSWERED


@pytest.mark.asyncio
async def test_sandbox_error_is_fed_back_for_a_repair_round(tmp_path) -> None:
    provider = QueueProvider(
        [
            _needs_computation("print("),
            _answered_draft(),
        ]
    )
    service = TrustedAnswerService(
        lambda: provider,
        computation=ComputationSandbox(work_root=tmp_path),
    )

    result = await service.answer(
        query_id="query-9",
        question="求最大文件大小",
        active_index=True,
        candidates=(_candidate(),),
        sources_are_current=_current,
    )

    assert len(provider.requests) == 2
    assert "computation exited with code" in str(provider.requests[1].computation_results)
    assert result.answer is not None


@pytest.mark.asyncio
async def test_needs_computation_without_a_sandbox_converges_immediately() -> None:
    provider = QueueProvider([_needs_computation("print(1)"), _answered_draft()])
    service = TrustedAnswerService(lambda: provider)

    result = await service.answer(
        query_id="query-10",
        question="求最大文件大小",
        active_index=True,
        candidates=(_candidate(),),
        sources_are_current=_current,
    )

    assert len(provider.requests) == 2
    assert "computation budget exhausted" in str(provider.requests[1].computation_results)
    assert result.answer is not None
