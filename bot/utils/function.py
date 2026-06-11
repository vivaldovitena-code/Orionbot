from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any


def bound_arguments(func: Callable[..., Any], *args: Any, **kwargs: Any) -> dict[str, Any]:
    signature = inspect.signature(func)
    bound = signature.bind_partial(*args, **kwargs)
    bound.apply_defaults()
    return dict(bound.arguments)
