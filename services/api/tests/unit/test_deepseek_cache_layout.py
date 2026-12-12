"""Cache-layout contract tests for the DeepSeek evidence request payload."""

from __future__ import annotations

import json

from pydantic import SecretStr

from study_agent.providers.deepseek import DeepSeekChatProvider
from study_agent.providers.protocols import (
    ConversationContextTurn,
    EvidencePrompt,
    LearnerMemoryContext,
    Passage,
)

_EXPECTED_FIELD_ORDER = (
    "response_schema_version",
    "conversation_context",
    "learner_memories",
    "passages",
    "computation_results",
    "conversation_summary",
    "standalone_question",
    "query",
)


def _provider() -> DeepSeekChatProvider:
    return DeepSeekChatProvider(api_key=SecretStr("test-key"))


def _passage(chunk_id: str, text: str) -> Passage:
    return Passage(id=chunk_id, text=text, metadata={"chunk_id": chunk_id})


def _memory(content: str) -> LearnerMemoryContext:
    return LearnerMemoryContext(memory_type="preference", content=content)


def _prompt(
    *,
    query: str,
    context: tuple[ConversationContextTurn, ...] = (),
    passages: tuple[Passage, ...],
    memories: tuple[LearnerMemoryContext, ...] = (),
) -> EvidencePrompt:
    return EvidencePrompt(
        query=query,
        passages=passages,
        conversation_context=context,
        learner_memories=memories,
    )


def _user_content(provider: DeepSeekChatProvider, prompt: EvidencePrompt) -> str:
    payload = provider._request_payload(prompt)
    messages = payload["messages"]
    assert isinstance(messages, list) and len(messages) == 2
    assert messages[0]["role"] == "system"
    user_message = messages[1]
    assert user_message["role"] == "user"
    return str(user_message["content"])


def test_request_fields_follow_the_cache_contract_order() -> None:
    provider = _provider()
    prompt = _prompt(
        query="死锁的四个必要条件是什么？",  # noqa: RUF001
        passages=(_passage("chunk-1", "死锁的四个必要条件。"),),
    )
    payload = provider._request_payload(prompt)
    evidence = json.loads(str(payload["messages"][1]["content"]))
    assert tuple(evidence.keys()) == _EXPECTED_FIELD_ORDER


def test_memories_are_serialized_in_hash_order_regardless_of_input_order() -> None:
    provider = _provider()
    passages = (_passage("chunk-1", "证据"),)
    memories_a = (_memory("偏好先讲概念"), _memory("偏好多做例题"))
    memories_b = (_memory("偏好多做例题"), _memory("偏好先讲概念"))

    first = _user_content(provider, _prompt(query="问1", passages=passages, memories=memories_a))
    second = _user_content(provider, _prompt(query="问1", passages=passages, memories=memories_b))

    assert first == second


def test_shared_history_is_a_byte_prefix_of_later_turns() -> None:
    provider = _provider()
    memories = (_memory("偏好先讲概念"),)
    _user_content(
        provider,
        _prompt(
            query="什么是死锁？",  # noqa: RUF001
            passages=(_passage("chunk-a", "死锁定义。"),),
            memories=memories,
        ),
    )
    turn_two = _user_content(
        provider,
        _prompt(
            query="死锁的必要条件？",  # noqa: RUF001
            context=(
                ConversationContextTurn(
                    question="什么是死锁？",  # noqa: RUF001
                    answer_markdown="死锁是僵局。",
                ),
            ),
            passages=(_passage("chunk-b", "必要条件。"),),
            memories=memories,
        ),
    )
    turn_three = _user_content(
        provider,
        _prompt(
            query="怎么预防死锁？",  # noqa: RUF001
            context=(
                ConversationContextTurn(
                    question="什么是死锁？",  # noqa: RUF001
                    answer_markdown="死锁是僵局。",
                ),
                ConversationContextTurn(
                    question="死锁的必要条件？",  # noqa: RUF001
                    answer_markdown="互斥、请求和保持、不剥夺、循环等待。",
                ),
            ),
            passages=(_passage("chunk-c", "预防方法。"),),
            memories=memories,
        ),
    )

    # Turn 2 shares only the schema head with turn 1 (cold start: the context
    # array grows, so the byte streams diverge right after it opens).
    shared_head = '{"response_schema_version":"1.0","conversation_context":['
    assert turn_two.startswith(shared_head)

    # Turn 3 replays turn 2's history byte-identically up to the end of the
    # shared context entries; divergence starts where turn 3 appends the new
    # turn inside the context array.
    turn_two_shared = turn_two[: turn_two.index('],"learner_memories"')]
    assert turn_three.startswith(turn_two_shared)
    assert not turn_three.startswith(turn_two)
