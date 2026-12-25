"""Blocked-topic matching and the guardrail pipeline (RT-16)."""

from __future__ import annotations

import pytest
from nexus_gateway.guardrails.pii import Detector
from nexus_gateway.guardrails.policy import GuardrailConfig, apply_guardrails
from nexus_gateway.guardrails.topics import TopicMatcher, detect_blocked_topic

from nexus_common.errors import BlockedTopicError
from nexus_contracts.provider import NormalizedChatRequest, NormalizedMessage


def _request(*contents: str, role: str = "user") -> NormalizedChatRequest:
    return NormalizedChatRequest(
        model="auto",
        messages=[NormalizedMessage(role=role, content=text) for text in contents],
    )


def test_topic_matches_whole_words_only() -> None:
    matcher = TopicMatcher(["ass"])
    assert matcher.match("this is an ass") == "ass"
    assert matcher.match("use the classic endpoint") is None


def test_topic_matching_ignores_case_and_extra_spaces() -> None:
    assert detect_blocked_topic(["Tell me about money   laundering"], ["money laundering"]) == (
        "money laundering"
    )
    assert detect_blocked_topic(["MONEY LAUNDERING help"], ["money laundry"]) is None


def test_no_topics_means_no_match() -> None:
    assert detect_blocked_topic(["anything"], []) is None


def test_blocked_topic_rejects_before_any_redaction() -> None:
    config = GuardrailConfig(blocked_topics=("refunds",))
    with pytest.raises(BlockedTopicError) as excinfo:
        apply_guardrails(_request("how do I get refunds?"), config)
    assert excinfo.value.code == "blocked_topic"


def test_topic_in_system_message_is_blocked() -> None:
    request = NormalizedChatRequest(
        model="auto",
        messages=[
            NormalizedMessage(role="system", content="You discuss refunds"),
            NormalizedMessage(role="user", content="hello"),
        ],
    )
    with pytest.raises(BlockedTopicError):
        apply_guardrails(request, GuardrailConfig(blocked_topics=("refunds",)))


def test_assistant_history_is_not_scanned() -> None:
    request = NormalizedChatRequest(
        model="auto",
        messages=[
            NormalizedMessage(role="assistant", content="we discussed refunds"),
            NormalizedMessage(role="user", content="ok"),
        ],
    )
    outcome = apply_guardrails(request, GuardrailConfig(blocked_topics=("refunds",)))
    assert outcome.blocked_topic is None


def test_redaction_reaches_every_message() -> None:
    request = _request("mail a@b.co", "and c@d.co")
    outcome = apply_guardrails(request, GuardrailConfig())
    assert outcome.redaction_count == 2
    assert all("@" not in message.content for message in outcome.request.messages)
    assert outcome.detectors == ("email",)


def test_shape_is_preserved() -> None:
    request = _request("call +91 98765 43210")
    outcome = apply_guardrails(request, GuardrailConfig())
    assert outcome.request.messages[0].role == "user"
    assert outcome.request.model == "auto"


def test_disabled_guardrails_pass_the_request_through() -> None:
    request = _request("mail a@b.co")
    outcome = apply_guardrails(request, GuardrailConfig(), enabled=False)
    assert outcome.enabled is False
    assert outcome.request.messages[0].content == "mail a@b.co"


def test_detector_list_can_be_restricted() -> None:
    config = GuardrailConfig(pii_detectors=(Detector.phone_in,))
    outcome = apply_guardrails(_request("mail a@b.co"), config)
    assert outcome.redaction_count == 0
    assert outcome.request.messages[0].content == "mail a@b.co"
