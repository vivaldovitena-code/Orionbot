from __future__ import annotations


def add_vote(nomination: dict, voter_id: int) -> bool:
    votes = nomination.setdefault("votes", [])
    if voter_id in votes:
        return False
    votes.append(voter_id)
    return True
