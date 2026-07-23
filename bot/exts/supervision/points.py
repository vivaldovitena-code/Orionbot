from __future__ import annotations

import time

import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Modulo de rastreamento de mensagens e tempo em call.
#
# Este cog alimenta o `bot.points`, que e consumido pela Loja de VIP
# (config_vip.py) atraves de:
#   - points.get_call_seconds(guild_id, user_id)
#   - points.get_message_count(guild_id, user_id)
#   - points.deduct_call_seconds(guild_id, user_id, seconds)
#   - points.deduct_messages(guild_id, user_id, qtd)
#
# Antes deste modulo, `bot.points` nao existia, entao a Loja sempre lia 0
# mensagens e 0 segundos em call (os `except Exception: pass` no config_vip.py
# escondiam a ausencia do atributo).
# ---------------------------------------------------------------------------

SECTION = "points_data"


def _get_user_entry(section_cfg: dict, user_id: int) -> dict:
    users = section_cfg.setdefault("users", {})
    return users.setdefault(str(user_id), {"call_seconds": 0, "message_count": 0})


async def _save(bot, guild_id: int, full_config: dict) -> None:
    """Salva a config do guild de forma compativel com diferentes assinaturas
    (mesmo padrao usado em config_vip.py)."""
    try:
        result = bot.save_guild_config(guild_id, full_config)
        if hasattr(result, "__await__"):
            await result
    except TypeError:
        try:
            result = bot.save_guild_config(guild_id)
            if hasattr(result, "__await__"):
                await result
        except TypeError:
            result = bot.save_guild_config()
            if hasattr(result, "__await__"):
                await result


class PointsManager:
    """API acessada via `bot.points`."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        # guild_id -> user_id -> timestamp (time.time()) de quando entrou em call
        self._voice_join_ts: dict[int, dict[int, float]] = {}

    # -- leitura ------------------------------------------------------
    async def get_call_seconds(self, guild_id: int, user_id: int) -> int:
        full_config = self.bot.get_guild_config(guild_id)
        section_cfg = full_config.get(SECTION, {})
        entry = section_cfg.get("users", {}).get(str(user_id), {})
        seconds = entry.get("call_seconds", 0)

        # soma o tempo da sessao de call que esta em andamento agora mesmo,
        # para o saldo aparecer atualizado mesmo sem o usuario ter saido da call
        join_ts = self._voice_join_ts.get(guild_id, {}).get(user_id)
        if join_ts is not None:
            seconds += int(time.time() - join_ts)
        return seconds

    async def get_message_count(self, guild_id: int, user_id: int) -> int:
        full_config = self.bot.get_guild_config(guild_id)
        section_cfg = full_config.get(SECTION, {})
        entry = section_cfg.get("users", {}).get(str(user_id), {})
        return entry.get("message_count", 0)

    # -- incremento (chamado pelos listeners abaixo) -------------------
    async def add_message(self, guild_id: int, user_id: int, qtd: int = 1) -> None:
        full_config = self.bot.get_guild_config(guild_id)
        section_cfg = full_config.setdefault(SECTION, {})
        entry = _get_user_entry(section_cfg, user_id)
        entry["message_count"] = entry.get("message_count", 0) + qtd
        await _save(self.bot, guild_id, full_config)

    async def add_call_seconds(self, guild_id: int, user_id: int, seconds: int) -> None:
        if seconds <= 0:
            return
        full_config = self.bot.get_guild_config(guild_id)
        section_cfg = full_config.setdefault(SECTION, {})
        entry = _get_user_entry(section_cfg, user_id)
        entry["call_seconds"] = entry.get("call_seconds", 0) + seconds
        await _save(self.bot, guild_id, full_config)

    # -- deducao (chamado pela Loja de VIP ao converter) ----------------
    async def deduct_messages(self, guild_id: int, user_id: int, qtd: int) -> None:
        full_config = self.bot.get_guild_config(guild_id)
        section_cfg = full_config.setdefault(SECTION, {})
        entry = _get_user_entry(section_cfg, user_id)
        entry["message_count"] = max(entry.get("message_count", 0) - qtd, 0)
        await _save(self.bot, guild_id, full_config)

    async def deduct_call_seconds(self, guild_id: int, user_id: int, seconds: int) -> None:
        full_config = self.bot.get_guild_config(guild_id)
        section_cfg = full_config.setdefault(SECTION, {})
        entry = _get_user_entry(section_cfg, user_id)
        entry["call_seconds"] = max(entry.get("call_seconds", 0) - seconds, 0)
        await _save(self.bot, guild_id, full_config)

    # -- controle interno de sessao de voz -------------------------------
    def _voice_join(self, guild_id: int, user_id: int) -> None:
        self._voice_join_ts.setdefault(guild_id, {})[user_id] = time.time()

    def _voice_leave(self, guild_id: int, user_id: int) -> int:
        join_ts = self._voice_join_ts.get(guild_id, {}).pop(user_id, None)
        if join_ts is None:
            return 0
        return max(int(time.time() - join_ts), 0)


class PointsCog(commands.Cog):
    """Escuta mensagens e mudancas de estado de voz para popular `bot.points`."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        if not hasattr(bot, "points"):
            bot.points = PointsManager(bot)
        self.points: PointsManager = bot.points

    # -- mensagens ------------------------------------------------------
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot:
            return
        if message.guild is None:
            return

        # ignora comandos (!comando, prefixo customizado etc.) para nao
        # inflar a contagem de mensagens com uso normal do bot
        ctx = await self.bot.get_context(message)
        if ctx.command is not None:
            return

        await self.points.add_message(message.guild.id, message.author.id, 1)

    # -- tempo em call ----------------------------------------------------
    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if member.bot:
            return

        guild_id = member.guild.id
        was_in_voice = before.channel is not None
        is_in_voice = after.channel is not None

        # entrou em uma call (nao estava em nenhuma antes)
        if not was_in_voice and is_in_voice:
            self.points._voice_join(guild_id, member.id)
            return

        # saiu de todas as calls (nao esta em nenhuma agora)
        if was_in_voice and not is_in_voice:
            seconds = self.points._voice_leave(guild_id, member.id)
            if seconds > 0:
                await self.points.add_call_seconds(guild_id, member.id, seconds)
            return

        # trocou de canal (before.channel != after.channel, ambos != None):
        # continua contando normalmente, nao faz nada aqui.

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        # ao (re)iniciar o bot, comeca a contar a partir de agora para quem
        # ja estiver em uma call, para nao perder a sessao em andamento
        for guild in self.bot.guilds:
            for vc in guild.voice_channels:
                for member in vc.members:
                    if not member.bot:
                        self.points._voice_join(guild.id, member.id)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(PointsCog(bot))
