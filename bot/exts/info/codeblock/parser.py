from __future__ import annotations


def strip_codeblock(content: str) -> str:
    content = content.strip()
    if content.startswith("```") and content.endswith("```"):
        return "\n".join(content.splitlines()[1:-1])
    return content
