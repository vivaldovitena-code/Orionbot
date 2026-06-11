from __future__ import annotations

import asyncio
import re
from typing import Any

import discord
from discord.ext import commands

from bot.utils.panels import SectionConfigView, build_section_panel
from bot.exts.backend.menu import BackToModuleButton, HomeButton

# ---------------------------------------------------------------------------
# Registo no menu de filtragem
# Set to an empty list to avoid duplicates in menu discovery since it is
# already expanded in the main config_filtering.py.
# ---------------------------------------------------------------------------

MENU_INFO = []

SECTION = "config_filtering_invites"
TITLE = "Ant bot"
DESCRIPTION = (
    "Este módulo impede a entrada de qualquer bot não autorizado no servidor."
)

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "allowed_bots": [],  # Lista de IDs de bots autorizados (int)
    "exempt_roles": [],  # Lista de IDs de cargos permitidos a adicionar bots (int)
    "action": "remove",  # remove, kick_inviter, ban_inviter, log_only
    "log_channel_id": None,
}

# ---------------------------------------------------------------------------
# Helpers de parse e config
# ---------------------------------------------------------------------------

def _parse_id(text: str) -> int | None:
    text = text.strip()
    match = re.search(r"(\d{17,20})", text)
    return int(match.group(1)) if match else None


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


def _fetch_config(bot: Any, guild_id: int) -> Any:
    return bot.get_guild_config(guild_id)


def _perm_check(interaction: discord.Interaction, view: Any) -> bool:
    return interaction.user.id == view.owner_id


async def _refresh(interaction: discord.Interaction, view: "ConfigView") -> None:
    embed, new_view = await build_panel(
        interaction.guild,
        view.bot,
        _fetch_config(view.bot, interaction.guild_id),
        owner_id=view.owner_id,
    )
    await interaction.message.edit(embed=embed, view=new_view)

# ---------------------------------------------------------------------------
# Builder do embed do painel (retorna tuplo de Embed e View)
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, ConfigView]:
    cfg = _cfg(bot, guild.id)

    enabled = cfg.get("enabled", False)
    log_channel_id = cfg.get("log_channel_id")
    allowed_bots = cfg.get("allowed_bots", [])
    exempt_roles = cfg.get("exempt_roles", [])
    action = cfg.get("action", "remove")

    embed = discord.Embed(
        title=TITLE,
        color=0x2ECC71 if enabled else 0xE74C3C,
    )

    if owner_id:
        embed.add_field(
            name="Administrador",
            value=f"<@{owner_id}> ({owner_id})",
            inline=False,
        )

    # Informações
    status_text = "🟢 Ativado" if enabled else "🔴 Desativado"
    log_ch = guild.get_channel(log_channel_id) if log_channel_id else None
    log_text = log_ch.mention if log_ch else "Não configurado"
    
    info_text = (
        f"Status:  `{status_text}`\n"
        f"Logs:  {log_text}"
    )
    embed.add_field(name="Informações", value=info_text, inline=False)

    # Configurações extras de whitelist
    action_labels = {
        "remove": "Apenas remover bot",
        "kick_inviter": "Expulsar quem adicionou o bot",
        "ban_inviter": "Banir quem adicionou o bot",
        "log_only": "Apenas registrar no log",
    }
    
    if exempt_roles:
        roles_text = ", ".join([(guild.get_role(r).mention if guild.get_role(r) else f"`{r}`") for r in exempt_roles])
    else:
        roles_text = "Nenhum cargo configurado."

    config_text = (
        f"Ação Punitiva:  `{action_labels.get(action, action)}`\n"
        f"Bots Autorizados:  `{len(allowed_bots)}` bot(s)\n"
        f"Cargos Autorizados:  {roles_text}"
    )
    embed.add_field(name="Configurações", value=config_text, inline=False)

    # Observações
    obs_text = "Este módulo impede a entrada de qualquer bot não autorizado no servidor quando ativado."
    embed.add_field(name="Observações", value=obs_text, inline=False)

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.set_footer(
        text=guild.name,
        icon_url=guild.icon.url if guild.icon else None,
    )
    
    view = ConfigView(bot, owner_id or 0, "filtering", guild_id=guild.id)
    return embed, view

# ---------------------------------------------------------------------------
# Views e Componentes
# ---------------------------------------------------------------------------

class ConfigView(SectionConfigView):
    def __init__(
        self,
        bot: Any,
        owner_id: int,
        module_slug: str,
        *,
        guild_id: int | None = None,
    ) -> None:
        super().__init__(
            bot, owner_id, module_slug,
            section=SECTION, title=TITLE, description=DESCRIPTION, defaults=DEFAULTS,
        )
        self.guild_id = guild_id

        # Remover botões herdados
        voltar_btn: discord.ui.Item | None = None
        for child in list(self.children):
            self.remove_item(child)
            if isinstance(child, BackToModuleButton):
                child.row = 0
                voltar_btn = child

        cfg = _cfg(bot, guild_id) if guild_id is not None else dict(DEFAULTS)
        enabled = cfg.get("enabled", False)

        # Row 0: Voltar e Início
        if voltar_btn is not None:
            voltar_btn.row = 0
            self.add_item(voltar_btn)
        else:
            self.add_item(BackToModuleButton(module_slug))
        self.add_item(HomeButton())

        # Row 1: Ativar/Desativar, Permitir Bots, Ação
        self.add_item(ToggleGeneralButton(enabled))
        self.add_item(SetWhitelistButton())
        self.add_item(SelectActionButton())

        # Row 2: Permitir cargo, Log, Resetar
        self.add_item(PermitirCargoButton())
        self.add_item(SetLogButton())
        self.add_item(ResetAllButton())


# Botão de Ativar/Desativar
class ToggleGeneralButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="🟢 Ativado" if active else "🔴 Desativado",
            style=discord.ButtonStyle.success if active else discord.ButtonStyle.danger,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(view.bot)
        await _refresh(interaction, view)


# Botão Permitir Bots (Configurar Whitelist)
class SetWhitelistButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Permitir Bots",
            style=discord.ButtonStyle.primary,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        embed = discord.Embed(
            title="Whitelist de Bots Autorizados",
            description=(
                "Informe os IDs dos bots permitidos no servidor.\n\n"
                "Você pode enviar:\n"
                "`123456789012345678`\n\n"
                "Ou múltiplos IDs separados por espaço:\n"
                "`123456789012345678 987654321098765432`\n\n"
                "Digite `resetar` para limpar a whitelist."
            ),
            color=0x3498DB,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado. Nenhuma alteração foi feita.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if val.lower() == "resetar":
            cfg["allowed_bots"] = []
            _save(view.bot)
            await interaction.followup.send("Whitelist de bots limpa com sucesso!", ephemeral=True)
            await _refresh(interaction, view)
            return

        parts = val.split()
        parsed_ids = []
        for p in parts:
            if p.isdigit():
                parsed_ids.append(int(p))

        if parsed_ids:
            cfg["allowed_bots"] = parsed_ids
            _save(view.bot)
            await interaction.followup.send(f"Adicionados `{len(parsed_ids)}` bot(s) à whitelist!", ephemeral=True)
            await _refresh(interaction, view)
        else:
            await interaction.followup.send("❌ Nenhum ID válido localizado.", ephemeral=True)


# Botão de Selecionar Ação
class SelectActionButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Ação",
            style=discord.ButtonStyle.secondary,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        current = cfg.get("action", "remove")

        await interaction.response.send_message(
            "Selecione a ação punitiva contra bots não autorizados:",
            view=ActionSelectionView(view.bot, view.owner_id, view.module_slug, interaction.guild_id, current, interaction.message),
            ephemeral=True,
        )


class ActionSelectionView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild_id: int, current: str, parent_message: discord.Message) -> None:
        super().__init__(timeout=60)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id
        self.parent_message = parent_message

        self.add_item(ActionOptionButton("🗑️ Apenas remover bot", "remove", current == "remove"))
        self.add_item(ActionOptionButton("👢 Expulsar inviter", "kick_inviter", current == "kick_inviter"))
        self.add_item(ActionOptionButton("🔨 Banir inviter", "ban_inviter", current == "ban_inviter"))
        self.add_item(ActionOptionButton("📜 Apenas log", "log_only", current == "log_only"))


class ActionOptionButton(discord.ui.Button):
    def __init__(self, label: str, value: str, active: bool) -> None:
        self.value = value
        super().__init__(
            label=label,
            style=discord.ButtonStyle.success if active else discord.ButtonStyle.secondary,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ActionSelectionView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        await interaction.response.defer()
        cfg = _cfg(view.bot, view.guild_id)
        cfg["action"] = self.value
        _save(view.bot)

        await interaction.delete_original_response()

        embed, new_view = await build_panel(interaction.guild, view.bot, _fetch_config(view.bot, view.guild_id), owner_id=view.owner_id)
        await view.parent_message.edit(embed=embed, view=new_view)


# Botão Permitir cargo
class PermitirCargoButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Permitir cargo",
            style=discord.ButtonStyle.secondary,
            row=2,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        await interaction.response.send_modal(
            ExemptRoleModal(view.bot, view.owner_id, view.module_slug, interaction.guild_id, interaction.message)
        )


class ExemptRoleModal(discord.ui.Modal, title="Permitir Cargo"):
    cargo = discord.ui.TextInput(
        label="Cargo a permitir / isentar",
        placeholder="Mencione o cargo, cole o ID ou escreva 'resetar' para limpar.",
        required=True,
        max_length=150,
    )

    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild_id: int, parent_message: discord.Message) -> None:
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id
        self.parent_message = parent_message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        val = self.cargo.value.strip()

        cfg = _cfg(self.bot, self.guild_id)

        if val.lower() == "resetar":
            cfg["exempt_roles"] = []
            _save(self.bot)
            await interaction.followup.send("Cargos isentos limpos com sucesso!", ephemeral=True)
            embed, new_view = await build_panel(interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id), owner_id=self.owner_id)
            await self.parent_message.edit(embed=embed, view=new_view)
            return

        parsed_id = _parse_id(val)
        if parsed_id is None:
            await interaction.followup.send("Cargo inválido.", ephemeral=True)
            return

        role = interaction.guild.get_role(parsed_id)
        if role is None:
            await interaction.followup.send(f"Cargo com ID {parsed_id} não encontrado.", ephemeral=True)
            return

        exempt_roles = list(cfg.get("exempt_roles", []))
        if parsed_id in exempt_roles:
            exempt_roles.remove(parsed_id)
            msg = f"Cargo {role.name} removido da lista de permitidos!"
        else:
            exempt_roles.append(parsed_id)
            msg = f"Cargo {role.name} adicionado à lista de permitidos!"

        cfg["exempt_roles"] = exempt_roles
        _save(self.bot)
        await interaction.followup.send(msg, ephemeral=True)

        embed, new_view = await build_panel(interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id), owner_id=self.owner_id)
        await self.parent_message.edit(embed=embed, view=new_view)


# Botão para definir canal de Log
class SetLogButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Log",
            style=discord.ButtonStyle.secondary,
            row=2,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        await interaction.response.send_modal(
            LogsModal(view.bot, view.owner_id, view.module_slug, interaction.guild_id, interaction.message)
        )


class LogsModal(discord.ui.Modal, title="Definir Canal de Logs"):
    canal = discord.ui.TextInput(
        label="Canal de logs do Anti-Bot",
        placeholder="Mencione o canal ou cole o ID  ex: #mod-logs / 123456789",
        required=True,
        max_length=100,
    )

    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild_id: int, parent_message: discord.Message) -> None:
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id
        self.parent_message = parent_message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        parsed_id = _parse_id(self.canal.value)
        if parsed_id is None:
            await interaction.followup.send("Canal inválido.", ephemeral=True)
            return
        channel = interaction.guild.get_channel(parsed_id)
        if channel is None:
            await interaction.followup.send(f"Canal com ID {parsed_id} não encontrado.", ephemeral=True)
            return

        cfg = _cfg(self.bot, self.guild_id)
        cfg["log_channel_id"] = parsed_id
        _save(self.bot)

        embed, new_view = await build_panel(interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id), owner_id=self.owner_id)
        await self.parent_message.edit(embed=embed, view=new_view)


# Botão de Resetar
class ResetAllButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Resetar",
            style=discord.ButtonStyle.danger,
            row=2,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissão.", ephemeral=True)
            return

        await interaction.response.defer()
        view.bot.update_guild_config(interaction.guild.id, SECTION, dict(DEFAULTS))

        embed, new_view = await build_panel(interaction.guild, view.bot, _fetch_config(view.bot, interaction.guild_id), owner_id=view.owner_id)
        await interaction.message.edit(embed=embed, view=new_view)

# ---------------------------------------------------------------------------
# Listener Cog de Eventos (Proteção Anti-Bot real)
# ---------------------------------------------------------------------------

class AntiBotListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if not member.bot:
            return

        guild = member.guild
        cfg = _cfg(self.bot, guild.id)
        if not cfg.get("enabled", False):
            return

        allowed_bots = cfg.get("allowed_bots", [])
        if member.id in allowed_bots:
            return  # Autorizado!

        # Identificar quem adicionou o bot
        inviter = None
        try:
            async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.bot_add):
                if entry.target.id == member.id:
                    inviter = entry.user
                    break
        except Exception:
            pass

        # Verificar se o adicionador possui permissão administrativa ou cargo isento
        if inviter:
            if inviter.guild_permissions.administrator or inviter.guild_permissions.manage_guild:
                return  # Autorizado de fábrica (Admin/Staff)
            
            exempt_roles = cfg.get("exempt_roles", [])
            if any(role.id in exempt_roles for role in inviter.roles):
                return  # Autorizado por whitelist de cargos

        # Bot não autorizado detectado! Executar ação punitiva
        action = cfg.get("action", "remove")
        action_performed = "Nenhuma"

        if action == "remove":
            try:
                await member.kick(reason="Anti-Bot: Bot não autorizado.")
                action_performed = "Bot removido automaticamente"
            except discord.Forbidden:
                action_performed = "Falha ao remover o bot (Permissão insuficiente)"

        elif action == "kick_inviter":
            try:
                await member.kick(reason="Anti-Bot: Bot não autorizado.")
            except Exception:
                pass
            if inviter:
                try:
                    await inviter.kick(reason=f"Anti-Bot: Adicionou bot não autorizado ({member.name})")
                    action_performed = "Bot removido & adicionador expulso"
                except discord.Forbidden:
                    action_performed = "Bot removido & falha ao expulsar adicionador"
            else:
                action_performed = "Bot removido (Adicionador não localizado)"

        elif action == "ban_inviter":
            try:
                await member.kick(reason="Anti-Bot: Bot não autorizado.")
            except Exception:
                pass
            if inviter:
                try:
                    await inviter.ban(reason=f"Anti-Bot: Adicionou bot não autorizado ({member.name})", delete_message_days=0)
                    action_performed = "Bot removido & adicionador banido"
                except discord.Forbidden:
                    action_performed = "Bot removido & falha ao banir adicionador"
            else:
                action_performed = "Bot removido (Adicionador não localizado)"

        elif action == "log_only":
            action_performed = "Apenas registrado no log"

        # Enviar Log
        log_channel_id = cfg.get("log_channel_id")
        if log_channel_id:
            log_ch = guild.get_channel(log_channel_id)
            if log_ch and isinstance(log_ch, discord.TextChannel):
                embed = discord.Embed(
                    title="🤖 Bot Suspeito Detectado",
                    color=0xE74C3C,
                    timestamp=discord.utils.utcnow(),
                )
                embed.add_field(name="Bot:", value=member.name, inline=False)
                embed.add_field(name="ID:", value=str(member.id), inline=False)
                embed.add_field(name="Adicionado por:", value=inviter.mention if inviter else "Não localizado", inline=False)
                embed.add_field(name="Status:", value="❌ Não autorizado", inline=False)
                embed.add_field(name="Ação:", value=action_performed, inline=False)

                if self.bot.user and self.bot.user.display_avatar:
                    embed.set_thumbnail(url=self.bot.user.display_avatar.url)
                embed.set_footer(
                    text=guild.name,
                    icon_url=guild.icon.url if guild.icon else None,
                )
                try:
                    await log_ch.send(embed=embed)
                except Exception:
                    pass


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(AntiBotListener(bot))
