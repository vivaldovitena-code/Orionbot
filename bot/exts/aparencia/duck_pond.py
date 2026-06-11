from __future__ import annotations


def appearance_status(config: dict) -> str:
    return "ativo" if config.get("enabled", True) else "inativo"
