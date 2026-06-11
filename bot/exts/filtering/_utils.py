from __future__ import annotations

import re

URL_RE = re.compile(r"https?://|discord\.gg/", re.IGNORECASE)


def contains_link(content: str) -> bool:
    return bool(URL_RE.search(content))
