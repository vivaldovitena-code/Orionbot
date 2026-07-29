from __future__ import annotations

import importlib.util
import json
import logging
import os
from pathlib import Path
from typing import Any

import discord
from discord.ext import commands

from bot import constants
from bot.context import OrionContext
from bot.utils.appearance import apply_guild_embed_color, apply_guild_embed_colors, get_guild_prefix
from bot.utils.bot_permissions import BotPermissionError

log = logging.getLogger(__name__)


async def get_prefix(bot: "OrionBot", message: discord.Message) -> list[str]:
    default = constants.DEFAULT_PREFIX
    if message.guild is None:
        prefix = default
    else:
        prefix = get_guild_prefix(bot, message.guild.id)

    return commands.when_mentioned_or(prefix)(bot, message)


class OrionBot(commands.Bot):
    """Bot principal com extensoes dinamicas e configuracao por servidor."""

    guild_config: dict[str, dict[str, Any]]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.guild_config = {}
        self.config_path  = Path(os.getenv("GUILD_CONFIG_PATH", constants.GUILD_CONFIG_PATH))
        self.synced_tree  = False
        self._webhook_cache: dict[str, dict[str, str]] = {}

    # ── Setup ──────────────────────────────────────────────

    async def setup_hook(self) -> None:
        self.load_guild_config()
        await self.load_discovered_extensions()
        await self.sync_command_tree()

    async def get_context(
        self,
        message: discord.Message,
        *,
        cls: type[commands.Context[Any]] = OrionContext,
    ) -> commands.Context[Any]:
        return await super().get_context(message, cls=cls)

    async def on_ready(self) -> None:
        if self.user is None:
            return
        log.info("Conectado como %s (%s)", self.user, self.user.id)
        if not self.synced_tree:
            await self.sync_command_tree()

    async def sync_command_tree(self) -> None:
        try:
            synced = await self.tree.sync()
        except discord.HTTPException:
            log.exception("Falha ao sincronizar slash commands")
            return

        self.synced_tree = True
        log.info("Slash commands sincronizados: %s", len(synced))

    # ── Carregamento de extensoes ──────────────────────────

    async def load_discovered_extensions(self) -> None:
        base = constants.EXTENSIONS_PATH
        for file in sorted(base.rglob("*.py")):
            if not self._is_loadable_extension_file(file):
                continue

            module_name = self._module_name_from_path(file)
            if importlib.util.find_spec(module_name) is None:
                continue

            try:
                await self.load_extension(module_name)
            except commands.ExtensionAlreadyLoaded:
                continue
            except commands.NoEntryPointError:
                log.debug("Ignorando extensao sem setup(): %s", module_name)
            except Exception:
                log.exception("Falha ao carregar extensao %s", module_name)
            else:
                log.info("Extensao carregada: %s", module_name)

    def _is_loadable_extension_file(self, file: Path) -> bool:
        ignored_parts = {"__pycache__"}
        if ignored_parts.intersection(file.parts):
            return False
        if file.name == "__init__.py":
            return False
        # Ficheiros que comecam com "_" ou "." sao ignorados.
        # Ficheiros "config_*" sao carregados normalmente — os que nao tiverem
        # setup() sao descartados silenciosamente pelo NoEntryPointError acima.
        if file.name.startswith(("_", ".")):
            return False
        return True

    @staticmethod
    def _module_name_from_path(file: Path) -> str:
        relative = file.with_suffix("").relative_to(constants.PROJECT_ROOT)
        return ".".join(relative.parts)

    # ── Config por servidor ────────────────────────────────

    def get_guild_config(self, guild_id: int | str) -> dict[str, Any]:
        key = str(guild_id)
        return self.guild_config.setdefault(key, {})

    def update_guild_config(self, guild_id: int | str, key: str, value: Any) -> dict[str, Any]:
        config = self.get_guild_config(guild_id)
        config[key] = value
        self.save_guild_config()
        return config

    def get_config_section(self, guild_id: int | str, section: str) -> dict[str, Any]:
        config = self.get_guild_config(guild_id)
        value  = config.setdefault(section, {})
        if not isinstance(value, dict):
            value = {}
            config[section] = value
        return value

    def update_config_section(self, guild_id: int | str, section: str, values: dict[str, Any]) -> None:
        current = self.get_config_section(guild_id, section)
        current.update(values)
        self.save_guild_config()

    def load_guild_config(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.config_path.exists():
            self.guild_config = {}
            self.save_guild_config()
            return

        try:
            with self.config_path.open("r", encoding="utf-8") as fp:
                data = json.load(fp)
        except (OSError, json.JSONDecodeError):
            log.exception("Nao foi possivel ler %s; usando configuracao vazia", self.config_path)
            data = {}

        self.guild_config = data if isinstance(data, dict) else {}

    def save_guild_config(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.config_path.with_suffix(".tmp")
        with tmp_path.open("w", encoding="utf-8") as fp:
            json.dump(self.guild_config, fp, indent=2, sort_keys=True)
        tmp_path.replace(self.config_path)

    # ── Sistema central de envio com identidade por servidor ──────────────────
    #
    #  Todos os modulos devem usar:
    #      await bot.guild_send(channel, content="...", embed=embed)
    #  em vez de:
    #      await channel.send(content="...", embed=embed)
    #
    #  Se o servidor tiver avatar_url ou nickname configurado em
    #  "appearance", a mensagem e enviada via webhook com essa
    #  identidade visual. Caso contrario comporta-se como channel.send() normal.
    # ─────────────────────────────────────────────────────────────────────────

    async def guild_send(
        self,
        channel: discord.TextChannel | discord.Thread,
        *,
        content: str | None = None,
        embed: discord.Embed | None = None,
        embeds: list[discord.Embed] | None = None,
        **kwargs: Any,
    ) -> discord.Message:
        guild = getattr(channel, "guild", None)
        if guild is None:
            return await channel.send(content=content, embed=embed, embeds=embeds or [], **kwargs)

        appearance = self.get_config_section(guild.id, "appearance")
        avatar_url = appearance.get("avatar_url")
        nickname   = appearance.get("nickname") or (self.user.display_name if self.user else None)

        apply_guild_embed_color(self, guild, embed)
        apply_guild_embed_colors(self, guild, embeds)

        if not avatar_url:
            return await channel.send(content=content, embed=embed, embeds=embeds or [], **kwargs)

        try:
            webhook = await self._get_or_create_webhook(channel)
            send_kwargs: dict[str, Any] = {
                "username":   nickname,
                "avatar_url": avatar_url,
                **kwargs,
            }
            if content:
                send_kwargs["content"] = content
            if embed:
                send_kwargs["embed"] = embed
            if embeds:
                send_kwargs["embeds"] = embeds
            return await webhook.send(wait=True, **send_kwargs)
        except Exception:
            log.warning(
                "Falha ao enviar via webhook em %s/%s — a usar channel.send()",
                guild.name, channel,
            )
            return await channel.send(content=content, embed=embed, embeds=embeds or [], **kwargs)

    async def _get_or_create_webhook(
        self,
        channel: discord.TextChannel | discord.Thread,
    ) -> discord.Webhook:
        text_channel = channel.parent if isinstance(channel, discord.Thread) else channel  # type: ignore[union-attr]
        guild_key    = str(text_channel.guild.id)
        channel_key  = str(text_channel.id)

        cached_url = self._webhook_cache.get(guild_key, {}).get(channel_key)
        if cached_url:
            return discord.Webhook.from_url(cached_url, session=self.http._HTTPClient__session)  # type: ignore[attr-defined]

        try:
            existing = await text_channel.webhooks()
            for wh in existing:
                if wh.user and self.user and wh.user.id == self.user.id:
                    self._webhook_cache.setdefault(guild_key, {})[channel_key] = wh.url
                    return wh
        except discord.Forbidden:
            raise

        wh = await text_channel.create_webhook(name=self.user.display_name if self.user else "Bot")
        self._webhook_cache.setdefault(guild_key, {})[channel_key] = wh.url
        return wh

    # ── Erros de comandos ──────────────────────────────────

    async def on_command_error(self, ctx: commands.Context[OrionBot], error: commands.CommandError) -> None:
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, (commands.MissingPermissions, BotPermissionError)):
            try:
                if ctx.interaction:
                    await ctx.send("Voce nao tem permissao para usar este comando.", ephemeral=True)
                else:
                    await ctx.send("Voce nao tem permissao para usar este comando.")
            except discord.NotFound:
                log.warning("Interacao expirada ao responder erro de permissao.")
            return
        log.exception("Erro em comando %s", ctx.command, exc_info=error)
        try:
            await ctx.send("Ocorreu um erro ao executar o comando.")
        except discord.NotFound:
            log.warning("Interacao expirada ao responder erro do comando %s.", ctx.command)
