from __future__ import annotations


def autospec_name(obj) -> str:
    return f"{obj.__module__}.{obj.__qualname__}"
