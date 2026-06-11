from __future__ import annotations


def create_nomination(member_id: int, author_id: int, reason: str) -> dict:
    return {"member_id": member_id, "author_id": author_id, "reason": reason, "votes": []}
