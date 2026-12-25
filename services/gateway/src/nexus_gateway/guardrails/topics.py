"""Blocked-topic filter.

Each blocked topic is a phrase. A request is rejected when any phrase appears in a user or
system message as whole words, ignoring case and repeated whitespace. Matching is
deliberately simple and deterministic: an LLM must not decide policy (AGENTS.md §4), and a
substring match would reject "class" for the topic "ass".
"""

from __future__ import annotations

import re

from nexus_common.metrics import POLICY_VIOLATIONS


class TopicMatcher:
    def __init__(self, topics: tuple[str, ...] | list[str]) -> None:
        self._patterns: list[tuple[str, re.Pattern[str]]] = []
        for topic in topics:
            phrase = " ".join(topic.split())
            if not phrase:
                continue
            parts = [re.escape(part) for part in phrase.split(" ")]
            pattern = re.compile(r"(?<!\w)" + r"\s+".join(parts) + r"(?!\w)", re.IGNORECASE)
            self._patterns.append((topic, pattern))

    @property
    def topics(self) -> tuple[str, ...]:
        return tuple(topic for topic, _ in self._patterns)

    def match(self, text: str) -> str | None:
        for topic, pattern in self._patterns:
            if pattern.search(text):
                return topic
        return None


def detect_blocked_topic(texts: list[str], topics: tuple[str, ...] | list[str]) -> str | None:
    """Return the first blocked topic found in any text, else None."""
    if not topics:
        return None
    matcher = TopicMatcher(topics)
    for text in texts:
        found = matcher.match(text)
        if found is not None:
            POLICY_VIOLATIONS.labels(kind="blocked_topic").inc()
            return found
    return None
