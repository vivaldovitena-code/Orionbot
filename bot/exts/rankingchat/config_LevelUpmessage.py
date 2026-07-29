from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from typing import Any

import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Mensagem Level Up",
    "description": "Envia uma mensagem customizável sempre que um membro sobe de nível.",
}

SECTION = "config_levelup_message"
TITLE = "Mensagem Level Up"
DESCRIPTION = "Envia uma mensagem customizável sempre que um membro sobe de nível."

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "channel_id": None,
    "message": "Eii {member}, Você subiu para o level {level}!",
    "delete_after": 5,
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = value
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _channel_display(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "`Não definido`"
    channel = guild.get_channel(channel_id)
    return channel.mention if channel else "`Canal removido`"


def _perm_check(interaction: discord.Interaction, view: Any) -> bool:
    return interaction.user.id == view.owner_id


def _format_message(template: str, member: discord.Member, level: int) -> str:
    return (
        template
        .replace("{member}", member.mention)
        .replace("{username}", member.display_name)
        .replace("{level}", str(level))
    )


async def _refresh_panel(bot: Any, guild: discord.Guild, message: discord.Message | None, owner_id: int) -> None:
    if message is None:
        return
    embed, view = await build_panel(guild, bot, bot.get_guild_config(guild.id), owner_id=owner_id)
    try:
        await message.edit(embed=embed, view=view)
    except discord.HTTPException:
        pass


# ---------------------------------------------------------------------------
# Envio da mensagem de level up (chamado pelo listener do módulo de ranking)
# ---------------------------------------------------------------------------

async def _send_level_up_message(guild: discord.Guild, bot: Any, member: discord.Member, level: int) -> None:
    cfg = _cfg(bot, guild.id)
    if not cfg.get("enabled", False):
        return

    channel_id = cfg.get("channel_id")
    if not channel_id:
        return
    channel = guild.get_channel(channel_id)
    if not channel:
        return

    text = _format_message(cfg.get("message", DEFAULTS["message"]), member, level)

    try:
        sent = await channel.send(text)
    except discord.Forbidden:
        return
    except discord.HTTPException:
        return

    delete_after = cfg.get("delete_after", 5)
    if delete_after and delete_after > 0:
        try:
            await sent.delete(delay=delete_after)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Panel builder
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "ConfigView"]:
    cfg = _cfg(bot, guild.id)
    enabled = cfg.get("enabled", False)

    owner = guild.get_member(owner_id) if owner_id else None
    greeting_target = owner.mention if owner else "administrador"

    status_icon = "🟢" if enabled else "🔴"
    status_text = "Ativado" if enabled else "Desativado"

    delete_after = cfg.get("delete_after", 5)
    delete_display = f"`{delete_after} segundos`" if delete_after else "`Desativado`"

    embed = discord.Embed(
        description=(
            f"Olá, {greeting_target}\n\n"
            "Bem-vindo(a) ao sistema de Ranking!\nSegue as etapas logo abaixo:\n\n"
            "- `{member}` - Marca o usuário;\n"
            "- `{username}` - Exibe o nome do usuário;\n"
            "- `{level}` - Exibe o level que o membro conseguiu;"
        ),
        color=0x2ECC71 if enabled else 0xE74C3C,
    )

    embed.add_field(
        name="Informações",
        value=(
            f"Status: **{status_text}** {status_icon}\n"
            f"Canais: {_channel_display(guild, cfg.get('channel_id'))}\n"
            f"Tempo de exclusão: {delete_display}"
        ),
        inline=False,
    )

    embed.add_field(
        name="Mensagem",
        value=f"```\n{cfg.get('message', DEFAULTS['message'])}\n```",
        inline=False,
    )

    embed.add_field(
        name="<:info:1513674628629794889> Observações",
        value="> Se o tempo de exclusão for `0`, a mensagem não será excluída!",
        inline=False,
    )

    if guild.icon:
        embed.set_author(name=guild.name, icon_url=guild.icon.url)
    else:
        embed.set_author(name=guild.name)

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)

    embed.timestamp = datetime.now(timezone.utc)
    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    else:
        embed.set_footer(text=guild.name)

    view = ConfigView(bot, owner_id or 0, "config_ranking", guild_id=guild.id)
    return embed, view


# ---------------------------------------------------------------------------
# Config View
# ---------------------------------------------------------------------------

class ConfigView(discord.ui.View):
    def __init__(
        self,
        bot: Any,
        owner_id: int,
        module_slug: str,
        *,
        guild_id: int | None = None,
    ) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id

        cfg = _cfg(bot, guild_id) if guild_id else dict(DEFAULTS)
        enabled = cfg.get("enabled", False)

        # Row 0 — navegação e configurações principais
        self.add_item(_BackButton(module_slug))
        self.add_item(_ToggleButton(enabled))
        self.add_item(_SetChannelButton())
        self.add_item(_SetMessageButton())
        self.add_item(_SetTimeButton())

        # Row 1 — reset
        self.add_item(_ResetButton())


class _BackButton(discord.ui.Button):
    def __init__(self, module_slug: str) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=0)
        self.module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        from bot.exts.backend.menu import go_back_to_module
        await go_back_to_module(interaction, self.module_slug)


class _ToggleButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Desativar" if active else "Ativar",
            style=discord.ButtonStyle.danger if active else discord.ButtonStyle.success,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(view.bot)
        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Setar Canal
# ---------------------------------------------------------------------------

class _SetChannelButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Setar Canal", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                f"{interaction.user.mention}, envie no chat o (#canal/id) do canal desejado.\n"
                "Digite `resetar` para remover o canal configurado.\n"
                "Para cancelar a operação digite: `cancelar`"
            ),
            color=0x5865F2,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg: discord.Message = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if val.lower() == "cancelar":
            await interaction.followup.send("Operação cancelada.", ephemeral=True)
        elif val.lower() == "resetar":
            cfg["channel_id"] = None
            _save(view.bot)
            await interaction.followup.send("Canal removido.", ephemeral=True)
        else:
            match = re.search(r"\d{15,20}", val)
            if match:
                channel_id = int(match.group())
                channel = interaction.guild.get_channel(channel_id)
                if channel and isinstance(channel, discord.TextChannel):
                    cfg["channel_id"] = channel_id
                    _save(view.bot)
                    await interaction.followup.send(f"Canal definido: {channel.mention}", ephemeral=True)
                else:
                    await interaction.followup.send("Canal de texto não encontrado.", ephemeral=True)
            else:
                await interaction.followup.send("Mencione o canal ou envie um ID válido.", ephemeral=True)

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Setar Mensagem
# ---------------------------------------------------------------------------

class _SetMessageButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Setar Mensagem", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                f"{interaction.user.mention}, informe a mensagem que será enviada "
                "quando alguém subir de level!\n\n"
                "Você pode usar:\n"
                "`{member}` - Marca o usuário;\n"
                "`{username}` - Exibe o nome do usuário;\n"
                "`{level}` - Exibe o level que o membro conseguiu;\n\n"
                "Digite `resetar` para voltar à mensagem padrão!\n"
                "Para cancelar a operação digite: `cancelar`"
            ),
            color=0x5865F2,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg: discord.Message = await view.bot.wait_for("message", check=check, timeout=120.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)
        stripped = val.strip()

        if stripped.lower() == "cancelar":
            await interaction.followup.send("Operação cancelada.", ephemeral=True)
        elif stripped.lower() == "resetar":
            cfg["message"] = DEFAULTS["message"]
            _save(view.bot)
            await interaction.followup.send("Mensagem resetada para o padrão.", ephemeral=True)
        elif not stripped:
            await interaction.followup.send("A mensagem não pode ficar vazia.", ephemeral=True)
        else:
            cfg["message"] = val
            _save(view.bot)
            await interaction.followup.send("Mensagem de level up atualizada!", ephemeral=True)

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Setar Tempo
# ---------------------------------------------------------------------------

class _SetTimeButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Setar Tempo", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                f"{interaction.user.mention}, informe o tempo em que será deletado a mensagem, "
                "tempo será calculado em segundos!\n"
                "Digite `0` para a mensagem nunca ser excluída.\n"
                "Ou digite `resetar` para voltar ao padrão (5 segundos)!\n"
                "Para cancelar a operação digite: `cancelar`"
            ),
            color=0x5865F2,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg: discord.Message = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if val.lower() == "cancelar":
            await interaction.followup.send("Operação cancelada.", ephemeral=True)
        elif val.lower() == "resetar":
            cfg["delete_after"] = DEFAULTS["delete_after"]
            _save(view.bot)
            await interaction.followup.send("Tempo resetado para `5` segundos.", ephemeral=True)
        elif val.isdigit():
            cfg["delete_after"] = int(val)
            _save(view.bot)
            await interaction.followup.send(
                f"Tempo de exclusão definido para `{val}` segundos."
                if int(val) else "A mensagem não será mais excluída.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send("Envie apenas um número (em segundos).", ephemeral=True)

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Resetar Tudo
# ---------------------------------------------------------------------------

class _ResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        for key, value in DEFAULTS.items():
            cfg[key] = value
        _save(view.bot)
        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Listener Cog — escuta o level up disparado pelo módulo de ranking
# ---------------------------------------------------------------------------

class LevelUpMessageListener(commands.Cog):
    """
    Este cog escuta o evento customizado "member_level_up", disparado pelo
    módulo de ranking (ranking.py) sempre que um membro sobe de nível:

        self.bot.dispatch("member_level_up", guild, member, new_level)

    Isso mantém os dois módulos desacoplados: o de ranking só cuida da
    contagem de mensagens/level/cargos, e este aqui só cuida do envio da
    mensagem de level up.
    """

    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener("on_member_level_up")
    async def on_member_level_up(self, guild: discord.Guild, member: discord.Member, level: int) -> None:
        await _send_level_up_message(guild, self.bot, member, level)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(LevelUpMessageListener(bot))
