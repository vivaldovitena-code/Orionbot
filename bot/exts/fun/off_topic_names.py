from __future__ import annotations


def build_off_topic_name(topic: str) -> str:
    cleaned = topic.strip().lower().replace(" ", "-")
    return f"off-topic-{cleaned}"[:90]
