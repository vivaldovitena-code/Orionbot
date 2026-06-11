from __future__ import annotations


def wrap_python(code: str) -> str:
    return f"```py\n{code.strip()}\n```"
