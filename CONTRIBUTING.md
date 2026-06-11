# Contributing

1. Create a feature branch.
2. Run `uv sync --extra dev`.
3. Run `uv run ruff check .`, `uv run ruff format .`, and `uv run pytest`.
4. Keep new modules plug-and-play by adding configuration panels as `config_*.py`.
