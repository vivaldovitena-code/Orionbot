from __future__ import annotations

import unittest

from bot.utils.prefix_help import (
    HELP_CATEGORY_ORDER,
    _category_from_command,
    collect_commands_by_category,
)


class DummyCog:
    def __init__(self, module: str) -> None:
        self.__module__ = module


class DummyCommand:
    def __init__(
        self,
        name: str,
        *,
        module: str = "bot.exts.moderation.config_ban",
        hidden: bool = False,
        enabled: bool = True,
        extras: dict | None = None,
    ) -> None:
        self.name = name
        self.qualified_name = name
        self.hidden = hidden
        self.enabled = enabled
        self.extras = extras or {}
        self.callback = object()
        self.cog = DummyCog(module)


class DummyBot:
    def walk_commands(self):
        return [
            DummyCommand("ban"),
            DummyCommand("menu", module="bot.exts.backend.menu"),
            DummyCommand("afk", module="bot.exts.moderation.config_diversao"),
            DummyCommand("tempocall", module="bot.exts.Ranking MovCall.config_movcall"),
            DummyCommand("pd", module="bot.exts.vd.config_primeira_dama"),
        ]


class PrefixHelpTests(unittest.TestCase):
    def test_category_from_module_rules(self) -> None:
        cmd = DummyCommand("ban")
        self.assertEqual(_category_from_command(cmd), "Moderação")

        cmd = DummyCommand("afk", module="bot.exts.moderation.config_diversao")
        self.assertEqual(_category_from_command(cmd), "Usuário")

    def test_category_override(self) -> None:
        cmd = DummyCommand("ajuda", module="bot.exts.backend.ajuda")
        self.assertEqual(_category_from_command(cmd), "Usuário")

    def test_collect_commands_by_category(self) -> None:
        grouped = collect_commands_by_category(DummyBot())
        self.assertIn("ban", grouped["Moderação"])
        self.assertIn("menu", grouped["Principal"])
        self.assertIn("afk", grouped["Usuário"])
        self.assertIn("tempocall", grouped["Tempo em call"])
        self.assertIn("pd", grouped["Primeira Dama"])

    def test_category_order_is_stable(self) -> None:
        self.assertIn("Principal", HELP_CATEGORY_ORDER)
        self.assertIn("Usuário", HELP_CATEGORY_ORDER)


if __name__ == "__main__":
    unittest.main()
