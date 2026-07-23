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
#
# IMPORTANTE: este módulo NÃO tem uma seção de config própria — ele lê e
# escreve diretamente na seção "config_ranking" usada pelo módulo de
# Ranking (ranking.py), já que a intenção é editar o level dos usuários que
# já existem lá. Por isso o SECTION e o DEFAULTS abaixo são uma cópia fiel
# dos usados em ranking.py. Se os defaults de lá mudarem, atualize aqui também.

MENU_INFO = {
    "name": "Gerenciar Levels",
    "description": "Adiciona, remove ou define manualmente o level de um membro no ranking.",
}

SECTION = "config_ranking"
TITLE = "Gerenciar Levels"
DESCRIPTION = "Adiciona, remove ou define manualmente o level de um membro no ranking."

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "count_channels": [],
    "log_channel_id": None,
    "messages_per_level": 100,
    "level_roles": {},
    "users": {},
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = value.copy() if isinstance(value, (dict, list)) else value
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _perm_check(interaction: discord.Interaction, view: Any) -> bool:
    return interaction.user.id == view.owner_id


async def _log_action(guild: discord.Guild, bot: Any, message: str) -> None:
    cfg = _cfg(bot, guild.id)
    channel_id = cfg.get("log_channel_id")
    if not channel_id:
        return
    channel = guild.get_channel(channel_id)
    if not channel:
        return
    embed = discord.Embed(description=message, color=0x5865F2, timestamp=datetime.now(timezone.utc))
    embed.set_footer(text="Central de Ranking • Logs")
    try:
        await channel.send(embed=embed)
    except Exception:
        pass


async def _sync_level_roles(guild: discord.Guild, bot: Any, member: discord.Member, cfg: dict[str, Any], level: int) -> None:
    """Garante que o membro tenha apenas o cargo correspondente ao level atual
    (dentre os cargos configurados no módulo de Ranking), removendo os demais."""
    level_roles = cfg.get("level_roles", {})
    if not level_roles:
        return

    eligible = [(int(lvl), rid) for lvl, rid in level_roles.items() if int(lvl) <= level]
    target_role_id = None
    if eligible:
        eligible.sort(key=lambda x: x[0], reverse=True)
        target_role_id = eligible[0][1]

    to_add: list[discord.Role] = []
    to_remove: list[discord.Role] = []
    for rid in set(level_roles.values()):
        role = guild.get_role(rid)
        if not role:
            continue
        has_role = role in member.roles
        if rid == target_role_id and not has_role:
            to_add.append(role)
        elif rid != target_role_id and has_role:
            to_remove.append(role)

    try:
        if to_add:
            await member.add_roles(*to_add, reason="Ranking — level ajustado manualmente")
        if to_remove:
            await member.remove_roles(*to_remove, reason="Ranking — level ajustado manualmente")
    except discord.Forbidden:
        pass


async def _refresh_panel(bot: Any, guild: discord.Guild, message: discord.Message | None, owner_id: int) -> None:
    if message is None:
        return
    embed, view = await build_panel(guild, bot, bot.get_guild_config(guild.id), owner_id=owner_id)
    try:
        await message.edit(embed=embed, view=view)
    except discord.HTTPException:
        pass


async def _apply_level_change(
    interaction: discord.Interaction,
    bot: Any,
    panel_message: discord.Message | None,
    owner_id: int,
    user_raw: str,
    amount_raw: str,
    mode: str,  # "add" | "remove" | "set"
) -> None:
    guild = interaction.guild
    errors: list[str] = []

    user_match = re.search(r"\d{15,20}", user_raw)
    member = guild.get_member(int(user_match.group())) if user_match else None
    if not member:
        errors.append("Usuário inválido ou não encontrado no servidor.")

    amount_clean = amount_raw.strip()
    if not amount_clean.lstrip("-").isdigit():
        errors.append("Quantidade inválida — envie apenas um número.")

    if errors:
        embed = discord.Embed(
            title="❌ Erro",
            description="\n".join(f"• {e}" for e in errors),
            color=0xE74C3C,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return

    amount = int(amount_clean)
    await interaction.response.defer(ephemeral=True)

    cfg = _cfg(bot, guild.id)
    users = cfg.setdefault("users", {})
    user_data = users.setdefault(str(member.id), {"messages": 0, "level": 0})
    current_level = user_data.get("level", 0)

    if mode == "add":
        new_level = max(0, current_level + amount)
    elif mode == "remove":
        new_level = max(0, current_level - amount)
    else:  # "set"
        new_level = max(0, amount)

    messages_per_level = max(1, cfg.get("messages_per_level", 100))
    user_data["level"] = new_level
    # Mantém a contagem de mensagens coerente com o novo level, evitando que
    # a próxima mensagem do usuário recalcule (e "desfaça") o ajuste manual.
    user_data["messages"] = new_level * messages_per_level
    _save(bot)

    await _sync_level_roles(guild, bot, member, cfg, new_level)

    if new_level > current_level:
        # Dispara o mesmo evento usado pelo módulo de Ranking, para que o
        # módulo de Mensagem Level Up também reaja a um level up manual.
        bot.dispatch("member_level_up", guild, member, new_level)

    action_label = {"add": "adicionado", "remove": "removido", "set": "definido"}[mode]
    await _log_action(
        guild, bot,
        f"🛠️ Level {action_label} manualmente — {member.mention}: `{current_level}` → `{new_level}` "
        f"(por {interaction.user.mention})",
    )

    await interaction.followup.send(
        f"Level de {member.mention} atualizado: `{current_level}` → `{new_level}`.", ephemeral=True
    )
    await _refresh_panel(bot, guild, panel_message, owner_id)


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

    owner = guild.get_member(owner_id) if owner_id else None
    greeting_target = owner.mention if owner else "administrador"

    users = cfg.get("users", {})
    total_users = len(users)

    top_line = "`Nenhum`"
    if users:
        top_uid, top_data = max(users.items(), key=lambda kv: kv[1].get("level", 0))
        top_member = guild.get_member(int(top_uid))
        top_name = top_member.mention if top_member else f"ID {top_uid}"
        top_line = f"{top_name} — Level `{top_data.get('level', 0)}`"

    embed = discord.Embed(
        description=(
            f"Olá, {greeting_target}\n\n"
            "Bem-vindo(a) ao gerenciador de Levels!\n"
            "Use os botões abaixo para adicionar, remover ou definir o level de um membro manualmente."
        ),
        color=0x5865F2,
    )

    embed.add_field(
        name="Informações",
        value=(
            f"Usuários no ranking: `{total_users}`\n"
            f"Mensagens por Level: `{cfg.get('messages_per_level', 100)}`\n"
            f"Maior level: {top_line}"
        ),
        inline=False,
    )

    embed.add_field(
        name="<:info:1513674628629794889> Observações",
        value=(
            "> Alterar o level de um membro também ajusta a contagem de mensagens "
            "e os cargos automáticos configurados no módulo de Ranking!"
        ),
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

        # Row 0 — navegação e ações principais
        self.add_item(_BackButton(module_slug))
        self.add_item(_AddLevelButton())
        self.add_item(_RemoveLevelButton())
        self.add_item(_SetLevelButton())
        self.add_item(_CheckLevelButton())

        # Row 1 — reset individual
        self.add_item(_ResetUserButton())


class _BackButton(discord.ui.Button):
    def __init__(self, module_slug: str) -> None:
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=0)
        self.module_slug = module_slug

    async def callback(self, interaction: discord.Interaction) -> None:
        from bot.exts.backend.menu import go_back_to_module
        await go_back_to_module(interaction, self.module_slug)


# ---------------------------------------------------------------------------
# Adicionar / Remover / Definir Level (modais)
# ---------------------------------------------------------------------------

class _AddLevelButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Adicionar Level", style=discord.ButtonStyle.success, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        modal = _AddLevelModal(view.bot, view.owner_id, interaction.message)
        await interaction.response.send_modal(modal)


class _RemoveLevelButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Remover Level", style=discord.ButtonStyle.danger, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        modal = _RemoveLevelModal(view.bot, view.owner_id, interaction.message)
        await interaction.response.send_modal(modal)


class _SetLevelButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Definir Level", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        modal = _SetLevelModal(view.bot, view.owner_id, interaction.message)
        await interaction.response.send_modal(modal)


class _AddLevelModal(discord.ui.Modal, title="Adicionar Level"):
    user_id_input = discord.ui.TextInput(
        label="ID do Usuário",
        placeholder="Ex: 1044966193808801812",
        required=True,
        max_length=20,
    )
    amount_input = discord.ui.TextInput(
        label="Quantidade de Levels a Adicionar",
        placeholder="Ex: 1",
        required=True,
        max_length=5,
    )

    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await _apply_level_change(
            interaction, self.bot, self.panel_message, self.owner_id,
            str(self.user_id_input.value), str(self.amount_input.value), "add",
        )


class _RemoveLevelModal(discord.ui.Modal, title="Remover Level"):
    user_id_input = discord.ui.TextInput(
        label="ID do Usuário",
        placeholder="Ex: 1044966193808801812",
        required=True,
        max_length=20,
    )
    amount_input = discord.ui.TextInput(
        label="Quantidade de Levels a Remover",
        placeholder="Ex: 1",
        required=True,
        max_length=5,
    )

    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await _apply_level_change(
            interaction, self.bot, self.panel_message, self.owner_id,
            str(self.user_id_input.value), str(self.amount_input.value), "remove",
        )


class _SetLevelModal(discord.ui.Modal, title="Definir Level"):
    user_id_input = discord.ui.TextInput(
        label="ID do Usuário",
        placeholder="Ex: 1044966193808801812",
        required=True,
        max_length=20,
    )
    level_input = discord.ui.TextInput(
        label="Level Desejado",
        placeholder="Ex: 5",
        required=True,
        max_length=5,
    )

    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await _apply_level_change(
            interaction, self.bot, self.panel_message, self.owner_id,
            str(self.user_id_input.value), str(self.level_input.value), "set",
        )


# ---------------------------------------------------------------------------
# Ver Level
# ---------------------------------------------------------------------------

class _CheckLevelButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Ver Level", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                f"{interaction.user.mention}, envie o ID ou marque o usuário que deseja consultar.\n"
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

        if val.lower() == "cancelar":
            await interaction.followup.send("Operação cancelada.", ephemeral=True)
            return

        match = re.search(r"\d{15,20}", val)
        member = interaction.guild.get_member(int(match.group())) if match else None
        if not member:
            await interaction.followup.send("Usuário não encontrado.", ephemeral=True)
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        users = cfg.get("users", {})
        user_data = users.get(str(member.id), {"messages": 0, "level": 0})

        ranking = sorted(users.items(), key=lambda kv: kv[1].get("messages", 0), reverse=True)
        position = next((i + 1 for i, (uid, _) in enumerate(ranking) if uid == str(member.id)), None)

        embed = discord.Embed(title=f"📊 Rank de {member.display_name}", color=0x5865F2)
        embed.add_field(name="Level", value=f"`{user_data.get('level', 0)}`", inline=True)
        embed.add_field(name="Mensagens", value=f"`{user_data.get('messages', 0)}`", inline=True)
        embed.add_field(name="Posição", value=f"`#{position}`" if position else "`Sem posição`", inline=True)
        if member.display_avatar:
            embed.set_thumbnail(url=member.display_avatar.url)

        await interaction.followup.send(embed=embed, ephemeral=True)


# ---------------------------------------------------------------------------
# Resetar Usuário
# ---------------------------------------------------------------------------

class _ResetUserButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Usuário", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                f"{interaction.user.mention}, envie o ID ou marque o usuário que deseja resetar "
                "(mensagens e level voltam para `0`).\n"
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

        if val.lower() == "cancelar":
            await interaction.followup.send("Operação cancelada.", ephemeral=True)
            return

        match = re.search(r"\d{15,20}", val)
        member = interaction.guild.get_member(int(match.group())) if match else None
        if not member:
            await interaction.followup.send("Usuário não encontrado.", ephemeral=True)
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        users = cfg.setdefault("users", {})
        users[str(member.id)] = {"messages": 0, "level": 0}
        _save(view.bot)

        await _sync_level_roles(interaction.guild, view.bot, member, cfg, 0)
        await _log_action(
            interaction.guild, view.bot,
            f"🔄 Progresso de {member.mention} resetado por {interaction.user.mention}",
        )

        await interaction.followup.send(f"Progresso de {member.mention} resetado.", ephemeral=True)
        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------
# Este módulo não possui listeners próprios — ele apenas expõe build_panel()
# para o sistema de menu e reage a interações dos seus próprios componentes.

async def setup(bot: Any) -> None:
    pass
