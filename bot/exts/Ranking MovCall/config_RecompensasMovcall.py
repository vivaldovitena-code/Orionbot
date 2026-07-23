from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import discord
from discord.ext import commands, tasks

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------
#
# Este módulo lê o tempo em call acumulado pelos usuários na seção
# "config_movcall" (módulo Mov Call / rastreamento), mas guarda suas
# próprias configurações (cargos por tempo, cargo do Top1, canais, reset
# periódico) em uma seção própria.

MOVCALL_SECTION = "config_movcall"  # seção do módulo de rastreamento (movcall.py)

MENU_INFO = {
    "name": "Recompensa Mov Call",
    "description": "Dá cargos por tempo acumulado em call e um cargo exclusivo para o Top 1.",
}

SECTION = "config_movcall_rewards"
TITLE = "Mov Call"
DESCRIPTION = "Dá cargos por tempo acumulado em call e um cargo exclusivo para o Top 1."

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "reset_days": 7,        # None = "nunca"
    "role_hours": {},       # {"role_id": horas_necessarias}
    "top1_role_id": None,
    "log_channel_id": None,
    "rank_channel_id": None,
    "rank_message_id": None,
    "banner_url": None,     # imagem/gif exibido no rodapé do embed de rank ("pular" = sem banner)
    "embed_color": 0x9B59B6,  # cor do embed/container do rank (roxo por padrão)
    "last_reset": None,
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = value.copy() if isinstance(value, dict) else value
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _movcall_cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    """Acessa (sem preencher defaults) a seção do módulo de rastreamento Mov Call."""
    return bot.get_config_section(guild_id, MOVCALL_SECTION)


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _perm_check(interaction: discord.Interaction, view: Any) -> bool:
    return interaction.user.id == view.owner_id


def _channel_display(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "`Não definido.`"
    channel = guild.get_channel(channel_id)
    return channel.mention if channel else "`Canal removido.`"


def _role_display(guild: discord.Guild, role_id: int | None) -> str:
    if not role_id:
        return "`Não definido.`"
    role = guild.get_role(role_id)
    return role.mention if role else "`Cargo removido.`"


def _reset_display(reset_days: int | None) -> str:
    if reset_days is None:
        return "`Nunca`"
    return f"`a cada {reset_days} dias`"


def _format_duration(total_seconds: int) -> str:
    total_seconds = max(0, int(total_seconds))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, _seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}h{minutes:02d}m"
    return f"{minutes}m"


async def _log_action(guild: discord.Guild, bot: Any, cfg: dict[str, Any], message: str) -> None:
    channel_id = cfg.get("log_channel_id")
    if not channel_id:
        return
    channel = guild.get_channel(channel_id)
    if not channel:
        return
    embed = discord.Embed(description=message, color=0x5865F2, timestamp=datetime.now(timezone.utc))
    embed.set_footer(text="Recompensa Mov Call • Logs")
    try:
        await channel.send(embed=embed)
    except Exception:
        pass


async def _refresh_panel(bot: Any, guild: discord.Guild, message: discord.Message | None, owner_id: int) -> None:
    if message is None:
        return
    embed, view = await build_panel(guild, bot, bot.get_guild_config(guild.id), owner_id=owner_id)
    try:
        await message.edit(embed=embed, view=view)
    except discord.HTTPException:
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

    status_icon = "🟢" if enabled else "🔴"
    status_text = "Ativado" if enabled else "Desativado"

    role_hours = cfg.get("role_hours", {})
    if not role_hours:
        role_hours_text = "`Não definido.`"
    else:
        word = "cargo" if len(role_hours) == 1 else "cargos"
        role_hours_text = f"Configurado ({len(role_hours)} {word})"

    embed = discord.Embed(color=0x2ECC71 if enabled else 0xE74C3C)
    embed.set_author(
        name=f"Mov Call - {guild.name}",
        icon_url=bot.user.display_avatar.url if bot.user and bot.user.display_avatar else None,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)

    embed.add_field(
        name="<:info:1513674628629794889> Informações",
        value=(
            f"Status: {status_icon} ({status_text})\n"
            f"Reset Global: {_reset_display(cfg.get('reset_days'))}\n"
            f"Tempo por Cargo: {role_hours_text}\n"
            f"Cargo Top1: {_role_display(guild, cfg.get('top1_role_id'))}"
        ),
        inline=False,
    )

    embed.add_field(
        name="📡 Canais",
        value=(
            f"Canal de Logs: {_channel_display(guild, cfg.get('log_channel_id'))}\n"
            f"Canal de Rank: {_channel_display(guild, cfg.get('rank_channel_id'))}"
        ),
        inline=False,
    )

    embed.add_field(
        name="<:info:1513674628629794889> Observações",
        value=(
            "Aqui você pode configurar quais cargos **por X tempo em call** o usuário ganhará. "
            "Também pode configurar apenas **1 cargo para o top1**, deixando o ranking disputado!"
        ),
        inline=False,
    )

    embed.timestamp = datetime.now(timezone.utc)
    if guild.icon:
        embed.set_footer(text=guild.name, icon_url=guild.icon.url)
    else:
        embed.set_footer(text=guild.name)

    view = ConfigView(bot, owner_id or 0, "config_movcall_rewards", guild_id=guild.id)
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
        self.add_item(_ConfigurarCanaisButton())
        self.add_item(_TempoResetButton())
        self.add_item(_ConfigurarCargosButton())

        # Row 1 — top1, listagem, embed e reset
        self.add_item(_CargoTop1Button())
        self.add_item(_ListarConfigsButton())
        self.add_item(_ConfigurarEmbedButton())
        self.add_item(_CorEmbedButton())
        self.add_item(_ResetarTudoButton())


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
# Configurar Canais (modal)
# ---------------------------------------------------------------------------

class _ConfigurarCanaisButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Canais", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        modal = _CanaisModal(view.bot, view.owner_id, interaction.message)
        await interaction.response.send_modal(modal)


class _CanaisModal(discord.ui.Modal, title="Configuração de Canais"):
    logs_input = discord.ui.TextInput(
        label="ID do canal de logs",
        required=True,
        max_length=20,
    )
    rank_input = discord.ui.TextInput(
        label="ID do canal de ranking",
        placeholder="Ranking se atualizará sozinho neste canal!",
        required=True,
        max_length=20,
    )

    def __init__(self, bot: Any, owner_id: int, panel_message: discord.Message | None) -> None:
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id
        self.panel_message = panel_message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        errors: list[str] = []

        logs_match = re.search(r"\d{15,20}", str(self.logs_input.value))
        logs_channel = guild.get_channel(int(logs_match.group())) if logs_match else None
        if not logs_channel or not isinstance(logs_channel, discord.TextChannel):
            errors.append("Canal de logs inválido ou não encontrado.")

        rank_match = re.search(r"\d{15,20}", str(self.rank_input.value))
        rank_channel = guild.get_channel(int(rank_match.group())) if rank_match else None
        if not rank_channel or not isinstance(rank_channel, discord.TextChannel):
            errors.append("Canal de ranking inválido ou não encontrado.")

        if errors:
            embed = discord.Embed(
                title="❌ Erro", description="\n".join(f"• {e}" for e in errors), color=0xE74C3C
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        cfg = _cfg(self.bot, guild.id)
        cfg["log_channel_id"] = logs_channel.id
        cfg["rank_channel_id"] = rank_channel.id
        cfg["rank_message_id"] = None  # força o reenvio do embed de rank no novo canal
        _save(self.bot)

        await interaction.response.send_message(
            f"Canais definidos!\nLogs: {logs_channel.mention}\nRanking: {rank_channel.mention}",
            ephemeral=True,
        )
        await _refresh_panel(self.bot, guild, self.panel_message, self.owner_id)


# ---------------------------------------------------------------------------
# Tempo Reset
# ---------------------------------------------------------------------------

class _TempoResetButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Tempo Reset", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                f"{interaction.user.mention}, por favor, digite o número de dias para o reset do ranking!\n"
                "(mínimo 7 dias, máximo 60 dias) ou digite `nunca` para não resetar."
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

        if val.lower() == "nunca":
            cfg["reset_days"] = None
            _save(view.bot)
            await interaction.followup.send("Reset automático desativado.", ephemeral=True)
        elif val.isdigit() and 7 <= int(val) <= 60:
            cfg["reset_days"] = int(val)
            _save(view.bot)
            await interaction.followup.send(f"Reset automático definido para a cada `{val}` dias.", ephemeral=True)
        else:
            await interaction.followup.send("Envie um número entre `7` e `60`, ou `nunca`.", ephemeral=True)

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Configurar Cargos (por tempo em call)
# ---------------------------------------------------------------------------

class _ConfigurarCargosButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Cargos", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                "Envie no chat o (@cargo/id) do cargo desejado e **informe o tempo em call "
                "necessário na frente** da menção ou ID do cargo! __Envie apenas 1 por vez!__\n\n"
                "Ou digite `remover` e mencione o cargo na frente para remover o cargo da lista!\n\n"
                "Para cancelar a operação digite: `cancelar`\n\n"
                "**Tempo será considerado em horas!**"
            ),
            color=0x5865F2,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg: discord.Message = await view.bot.wait_for("message", check=check, timeout=90.0)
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
            await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        parts = val.split()

        if parts and parts[0].lower() == "remover":
            role_part = " ".join(parts[1:])
            match = re.search(r"\d{15,20}", role_part)
            if not match:
                await interaction.followup.send(
                    "Mencione o cargo ou envie um ID válido para remover.", ephemeral=True
                )
                return
            role_id = match.group()
            if role_id in cfg["role_hours"]:
                del cfg["role_hours"][role_id]
                _save(view.bot)
                role = interaction.guild.get_role(int(role_id))
                await interaction.followup.send(
                    f"Cargo {role.mention if role else f'`{role_id}`'} removido da lista.", ephemeral=True
                )
            else:
                await interaction.followup.send("Esse cargo não está configurado.", ephemeral=True)
            await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)
            return

        if len(parts) < 2 or not parts[-1].isdigit():
            await interaction.followup.send(
                "Formato inválido! Envie `@cargo tempo`, exemplo: `@Membro 10`.", ephemeral=True
            )
            return

        hours = int(parts[-1])
        role_part = " ".join(parts[:-1])
        match = re.search(r"\d{15,20}", role_part)
        role = interaction.guild.get_role(int(match.group())) if match else None
        if not role:
            await interaction.followup.send("Cargo não encontrado.", ephemeral=True)
            return
        if hours <= 0:
            await interaction.followup.send("O tempo precisa ser maior que 0 horas.", ephemeral=True)
            return

        cfg["role_hours"][str(role.id)] = hours
        _save(view.bot)
        await interaction.followup.send(
            f"Cargo {role.mention} configurado para `{hours}` hora(s) em call.", ephemeral=True
        )
        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Cargo Top1
# ---------------------------------------------------------------------------

class _CargoTop1Button(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Cargo Top1", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                "Envie no chat o (@cargo/id) do cargo que será dado ao Top 1 em call.\n"
                "Digite `resetar` para remover o cargo configurado.\n"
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
            old_role_id = cfg.get("top1_role_id")
            cfg["top1_role_id"] = None
            _save(view.bot)
            if old_role_id:
                old_role = interaction.guild.get_role(old_role_id)
                if old_role:
                    for member in old_role.members:
                        try:
                            await member.remove_roles(old_role, reason="Cargo Top1 removido da configuração")
                        except Exception:
                            pass
            await interaction.followup.send("Cargo do Top1 removido.", ephemeral=True)
        else:
            match = re.search(r"\d{15,20}", val)
            role = interaction.guild.get_role(int(match.group())) if match else None
            if not role:
                await interaction.followup.send("Cargo não encontrado.", ephemeral=True)
                await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)
                return
            cfg["top1_role_id"] = role.id
            _save(view.bot)
            await interaction.followup.send(f"Cargo do Top1 definido: {role.mention}", ephemeral=True)

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Listar Configs / Resetar Tudo
# ---------------------------------------------------------------------------

class _ListarConfigsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Listar Configs", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        guild = interaction.guild

        role_hours = cfg.get("role_hours", {})
        if role_hours:
            sorted_roles = sorted(role_hours.items(), key=lambda kv: kv[1])
            roles_text = "\n".join(
                f"• {_role_display(guild, int(rid))} — `{hrs}h`" for rid, hrs in sorted_roles
            )
        else:
            roles_text = "`Nenhum cargo configurado`"

        embed = discord.Embed(title="Configurações Atuais — Recompensa Mov Call", color=0x5865F2)
        embed.add_field(
            name="Status", value="🟢 Ativado" if cfg.get("enabled") else "🔴 Desativado", inline=False
        )
        embed.add_field(name="Reset Global", value=_reset_display(cfg.get("reset_days")), inline=False)
        embed.add_field(name="Cargos por Tempo", value=roles_text, inline=False)
        embed.add_field(name="Cargo Top1", value=_role_display(guild, cfg.get("top1_role_id")), inline=False)
        embed.add_field(name="Canal de Logs", value=_channel_display(guild, cfg.get("log_channel_id")), inline=False)
        embed.add_field(name="Canal de Rank", value=_channel_display(guild, cfg.get("rank_channel_id")), inline=False)
        embed.add_field(
            name="Banner do Rank",
            value="`Definido`" if cfg.get("banner_url") else "`Não definido.`",
            inline=False,
        )
        embed.add_field(
            name="Cor do Embed",
            value=f"`#{cfg.get('embed_color', DEFAULTS['embed_color']):06X}`",
            inline=False,
        )

        await interaction.response.send_message(embed=embed, ephemeral=True)


class _ConfigurarEmbedButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Embed", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                f"{interaction.user.mention}, qual vai ser o **banner** do embed do rank?\n\n"
                "Envie uma **imagem/gif** (como anexo) ou o **link direto** da imagem.\n"
                "Digite `pular` para o embed ser enviado sem banner."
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

        content = msg.content.strip()
        attachment_url = msg.attachments[0].url if msg.attachments else None
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if content.lower() == "pular" and not attachment_url:
            cfg["banner_url"] = None
            _save(view.bot)
            await interaction.followup.send("O embed de rank será enviado sem banner.", ephemeral=True)
        elif attachment_url:
            cfg["banner_url"] = attachment_url
            cfg["rank_message_id"] = None  # o banner só entra recriando a mensagem
            _save(view.bot)
            await interaction.followup.send("Banner do embed de rank atualizado!", ephemeral=True)
        elif content.startswith("http://") or content.startswith("https://"):
            cfg["banner_url"] = content
            cfg["rank_message_id"] = None
            _save(view.bot)
            await interaction.followup.send("Banner do embed de rank atualizado!", ephemeral=True)
        else:
            await interaction.followup.send(
                "Envie uma imagem/gif, um link válido, ou digite `pular`.", ephemeral=True
            )
            return

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


class _CorEmbedButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Cor do Embed", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            description=(
                f"{interaction.user.mention}, qual vai ser a **cor** do embed do rank?\n\n"
                "Envie um código hexadecimal, exemplo: `#9B59B6` ou `9B59B6`.\n"
                "Digite `resetar` para voltar à cor padrão (roxo)."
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

        if val.lower() == "resetar":
            cfg["embed_color"] = DEFAULTS["embed_color"]
            _save(view.bot)
            await interaction.followup.send("Cor do embed resetada para o padrão.", ephemeral=True)
        else:
            hex_val = val.lstrip("#")
            if not re.fullmatch(r"[0-9A-Fa-f]{6}", hex_val):
                await interaction.followup.send(
                    "Código de cor inválido! Envie no formato `#RRGGBB`, exemplo: `#9B59B6`.", ephemeral=True
                )
                return
            cfg["embed_color"] = int(hex_val, 16)
            _save(view.bot)
            await interaction.followup.send(f"Cor do embed definida para `#{hex_val.upper()}`.", ephemeral=True)

        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


class _ResetarTudoButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Tudo", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["enabled"] = DEFAULTS["enabled"]
        cfg["reset_days"] = DEFAULTS["reset_days"]
        cfg["role_hours"] = {}
        cfg["top1_role_id"] = None
        cfg["log_channel_id"] = None
        cfg["rank_channel_id"] = None
        cfg["rank_message_id"] = None
        cfg["banner_url"] = None
        cfg["embed_color"] = DEFAULTS["embed_color"]
        _save(view.bot)
        await _refresh_panel(view.bot, interaction.guild, interaction.message, view.owner_id)


# ---------------------------------------------------------------------------
# Construção do embed de rank (Components V2 — Container)
# ---------------------------------------------------------------------------
#
# O rank usa a API de "Components V2" do Discord (Container/Section/
# TextDisplay/Thumbnail/MediaGallery), equivalente ao ContainerBuilder do
# discord.js. Isso é o que permite colocar o banner dentro do próprio
# "embed" (na prática, uma mensagem de componentes) e mostrar o avatar do
# Top1 no canto superior direito via um Section com Thumbnail de acessório.
#
# Suporte a isso depende de uma versão recente da discord.py (LayoutView,
# discord.ui.Container, discord.ui.Section, discord.ui.TextDisplay,
# discord.ui.Thumbnail, discord.ui.MediaGallery, discord.MediaGalleryItem).
# Se a versão instalada não tiver esses atributos, o código cai
# automaticamente para um embed clássico equivalente (ver _build_rank_fallback_embed).

MEDALS = ["<:Gemini_Generated_Image_h7ne4wh7n:1525834308244471889> ", "<:Gemini_Generated_Image_4ebbi14eb:1525834353672720656> ", "<:Gemini_Generated_Image_gthzyggth:1525834399113805945>"]


def _rank_lines(guild: discord.Guild, totals: dict[str, int], limit: int = 10) -> tuple[list[str], discord.Member | None]:
    ranking = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)

    lines: list[str] = []
    for idx, (uid, total_seconds) in enumerate(ranking[:limit]):
        member = guild.get_member(int(uid))
        name = member.display_name if member else f"ID {uid}"
        total_seconds = max(0, int(total_seconds))
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        if idx < 3:
            prefix = MEDALS[idx]
        else:
            prefix = f"**{idx + 1}#**"
        lines.append(f"{prefix} {name} <:fullstop1:1527655315284431080> {hours} h, {minutes} m, {seconds} s")

    top1_member = None
    if ranking:
        top1_member = guild.get_member(int(ranking[0][0]))

    return lines, top1_member


def _build_rank_view(guild: discord.Guild, cfg: dict[str, Any], totals: dict[str, int]) -> "discord.ui.LayoutView":
    lines, top1_member = _rank_lines(guild, totals, limit=10)

    body = "## <:phone:1527649902136660000> **Ranking Top 10 — Mov. Call**\n\n"
    body += "\n".join(lines) if lines else "Ninguém possui tempo em call registrado ainda."

    thumbnail_url = None
    if top1_member and top1_member.display_avatar:
        thumbnail_url = top1_member.display_avatar.url
    elif guild.icon:
        thumbnail_url = guild.icon.url

    children: list[Any] = []

    if thumbnail_url:
        header = discord.ui.Section(
            discord.ui.TextDisplay(body),
            accessory=discord.ui.Thumbnail(media=thumbnail_url),
        )
    else:
        header = discord.ui.TextDisplay(body)
    children.append(header)

    banner_url = cfg.get("banner_url")
    if banner_url:
        children.append(discord.ui.Separator())
        children.append(discord.ui.MediaGallery(discord.MediaGalleryItem(media=banner_url)))

    container = discord.ui.Container(
        *children, accent_colour=discord.Colour(cfg.get("embed_color", DEFAULTS["embed_color"]))
    )

    layout = discord.ui.LayoutView()
    layout.add_item(container)
    return layout


def _build_rank_fallback_embed(guild: discord.Guild, cfg: dict[str, Any], totals: dict[str, int]) -> discord.Embed:
    """Usado apenas se a versão da discord.py instalada não suportar Components V2."""
    lines, top1_member = _rank_lines(guild, totals, limit=10)

    embed = discord.Embed(
        title="<:phone:1527649902136660000> Ranking Top 10 — Mov. Call",
        description="\n".join(lines) if lines else "Ninguém possui tempo em call registrado ainda.",
        color=discord.Colour(cfg.get("embed_color", DEFAULTS["embed_color"])),
    )
    if top1_member and top1_member.display_avatar:
        embed.set_thumbnail(url=top1_member.display_avatar.url)

    banner_url = cfg.get("banner_url")
    if banner_url:
        embed.set_image(url=banner_url)

    return embed


# ---------------------------------------------------------------------------
# Listener Cog — aplica recompensas e atualiza o ranking periodicamente
# ---------------------------------------------------------------------------

class MovCallRewardsListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.update_loop.start()

    def cog_unload(self) -> None:
        self.update_loop.cancel()

    @tasks.loop(minutes=5)
    async def update_loop(self) -> None:
        for guild in self.bot.guilds:
            try:
                await self._process_guild(guild)
            except Exception:
                continue

    @update_loop.before_loop
    async def before_update_loop(self) -> None:
        await self.bot.wait_until_ready()

    async def _process_guild(self, guild: discord.Guild) -> None:
        cfg = _cfg(self.bot, guild.id)
        if not cfg.get("enabled", False):
            return

        movcall_cfg = _movcall_cfg(self.bot, guild.id)
        users = movcall_cfg.get("users", {})

        # Total atual por usuário, incluindo o tempo da sessão em andamento
        totals: dict[str, int] = {}
        for uid, data in users.items():
            total = data.get("total_seconds", 0)
            session_start = data.get("session_start")
            if session_start:
                start = _parse_iso(session_start)
                if start:
                    total += int((datetime.now(timezone.utc) - start).total_seconds())
            totals[uid] = total

        await self._check_global_reset(guild, cfg, movcall_cfg)
        await self._apply_role_rewards(guild, cfg, totals)
        await self._apply_top1_role(guild, cfg, totals)
        await self._update_rank_message(guild, cfg, totals)

    async def _check_global_reset(
        self, guild: discord.Guild, cfg: dict[str, Any], movcall_cfg: dict[str, Any]
    ) -> None:
        reset_days = cfg.get("reset_days")
        if reset_days is None:
            return

        last_reset = _parse_iso(cfg.get("last_reset"))
        if last_reset is None:
            cfg["last_reset"] = _now_iso()
            _save(self.bot)
            return

        if datetime.now(timezone.utc) - last_reset >= timedelta(days=reset_days):
            users = movcall_cfg.setdefault("users", {})
            for data in users.values():
                data["total_seconds"] = 0
            cfg["last_reset"] = _now_iso()
            _save(self.bot)
            await _log_action(guild, self.bot, cfg, "🔄 Ranking de tempo em call resetado automaticamente (reset periódico).")

    async def _apply_role_rewards(self, guild: discord.Guild, cfg: dict[str, Any], totals: dict[str, int]) -> None:
        role_hours = cfg.get("role_hours", {})
        if not role_hours:
            return

        for uid, total_seconds in totals.items():
            member = guild.get_member(int(uid))
            if not member:
                continue
            total_hours = total_seconds / 3600

            to_add = []
            for role_id_str, hours_required in role_hours.items():
                if total_hours < hours_required:
                    continue
                role = guild.get_role(int(role_id_str))
                if role and role not in member.roles:
                    to_add.append(role)

            if to_add:
                try:
                    await member.add_roles(*to_add, reason="Recompensa Mov Call — tempo em call atingido")
                    role_names = ", ".join(r.mention for r in to_add)
                    await _log_action(guild, self.bot, cfg, f"🏅 {member.mention} recebeu: {role_names}")
                except discord.Forbidden:
                    pass

    async def _apply_top1_role(self, guild: discord.Guild, cfg: dict[str, Any], totals: dict[str, int]) -> None:
        top1_role_id = cfg.get("top1_role_id")
        if not top1_role_id or not totals:
            return
        top1_role = guild.get_role(top1_role_id)
        if not top1_role:
            return

        leader_uid = max(totals, key=lambda uid: totals[uid])
        if totals[leader_uid] <= 0:
            return
        leader = guild.get_member(int(leader_uid))
        if not leader:
            return

        current_holders = [m for m in top1_role.members if m.id != leader.id]
        try:
            if top1_role not in leader.roles:
                await leader.add_roles(top1_role, reason="Recompensa Mov Call — Top 1 em call")
                await _log_action(
                    guild, self.bot, cfg,
                    f"👑 {leader.mention} agora é o Top 1 em call e recebeu {top1_role.mention}!",
                )
            for member in current_holders:
                await member.remove_roles(top1_role, reason="Recompensa Mov Call — perdeu o Top 1")
        except discord.Forbidden:
            pass

    async def _update_rank_message(self, guild: discord.Guild, cfg: dict[str, Any], totals: dict[str, int]) -> None:
        channel_id = cfg.get("rank_channel_id")
        if not channel_id:
            return
        channel = guild.get_channel(channel_id)
        if not channel:
            return

        # Apaga a mensagem de rank anterior — a cada atualização (a cada 10
        # minutos) o embed antigo é removido e um novo é enviado já com os
        # dados atualizados (quem ficou mais tempo em call sobe no ranking,
        # os tempos aumentam, etc.).
        message_id = cfg.get("rank_message_id")
        if message_id:
            try:
                old_message = await channel.fetch_message(message_id)
                await old_message.delete()
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
            cfg["rank_message_id"] = None
            _save(self.bot)

        try:
            layout = _build_rank_view(guild, cfg, totals)
            new_message = await channel.send(view=layout)
        except AttributeError:
            # discord.py instalada não tem Components V2 (LayoutView/Container/etc.) — usa embed clássico.
            embed = _build_rank_fallback_embed(guild, cfg, totals)
            try:
                new_message = await channel.send(embed=embed)
            except discord.HTTPException:
                return
        except discord.HTTPException:
            return

        cfg["rank_message_id"] = new_message.id
        _save(self.bot)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(MovCallRewardsListener(bot))