from bot.exts.utils import config_farmcall


def test_auth_header_candidates_include_bot_prefix_for_raw_tokens() -> None:
    assert list(config_farmcall._iter_auth_header_values("abc123")) == ["abc123", "Bot abc123"]


def test_auth_header_candidates_keep_existing_prefix() -> None:
    assert list(config_farmcall._iter_auth_header_values("Bot abc123")) == ["Bot abc123"]
