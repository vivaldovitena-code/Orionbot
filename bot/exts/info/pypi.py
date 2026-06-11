from __future__ import annotations


def pypi_url(package: str) -> str:
    return f"https://pypi.org/project/{package.strip()}/"
