from __future__ import annotations

import asyncio
import re
import time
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

SECTION = "config_filtering_bans"
TITLE = "Limite de Banimentos"
DESCRIPTION = (
    "Gerencie o sistema de limite de banimentos para cargos específicos."
)

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "roles_config": {},  # {str(role_id): {"limit": int}}
    "reset_window": 0,  # 0 significa reset desativado, caso contrário tempo em segundos
    "log_channel_id": None,
}

WHITE_COLOR = 0xFFFFFF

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


def _white_embed(title: str, description: str) -> discord.Embed:
    return discord.Embed(title=title, description=description, color=WHITE_COLOR)


def _format_window(reset_window: int) -> str:
    if reset_window <= 0:
        return "Sem reset automático"
    if reset_window >= 3600:
        hours = reset_window / 3600
        return f"{hours:.1f} hora(s)" if hours % 1 != 0 else f"{int(hours)} hora(s)"
    minutes = reset_window / 60
    return f"{minutes:.1f} minuto(s)" if minutes % 1 != 0 else f"{int(minutes)} minuto(s)"

# ---------------------------------------------------------------------------
# Builder do embed do painel (retorna tuplo de Embed e View)
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "ConfigView"]:
    cfg = _cfg(bot, guild.id)

    enabled = cfg.get("enabled", False)
    roles_config = cfg.get("roles_config", {})
    reset_window = cfg.get("reset_window", 0)

    embed = discord.Embed(
        title=TITLE,
        color=WHITE_COLOR,
    )

    # Status do sistema
    status_text = (
        "<a:38899greenloading:1513667812088873073> Ativado"
        if enabled
        else "<a:31830redloading:1513667612230418494> Desativado"
    )
    embed.description = f"**Status do Sistema:** {status_text}"

    # Administrador
    if owner_id is not None:
        embed.add_field(
            name="Administrador",
            value=f"<@{owner_id}> (`{owner_id}`)",
            inline=False,
        )

    # Cargos configurados
    if roles_config:
        lines = []
        for r_id, r_info in roles_config.items():
            role = guild.get_role(int(r_id))
            r_mention = role.mention if role else f"ID: `{r_id}`"
            limit = r_info.get("limit", 5)
            lines.append(f"{r_mention} — máx. {limit} ban(s)")
        roles_text = "\n".join(lines)
    else:
        roles_text = "Nenhum cargo configurado."

    embed.add_field(
        name="Cargos Configurados",
        value=roles_text,
        inline=False,
    )

    # Reset automático
    if reset_window > 0:
        if reset_window >= 3600:
            hours = reset_window / 3600
            time_text = (
                f"A cada {hours:.1f} hora(s)"
                if hours % 1 != 0
                else f"A cada {int(hours)} hora(s)"
            )
        else:
            minutes = reset_window / 60
            time_text = (
                f"A cada {minutes:.1f} minuto(s)"
                if minutes % 1 != 0
                else f"A cada {int(minutes)} minuto(s)"
            )
    else:
        time_text = "Não configurado"

    embed.add_field(
        name="Reset Automático",
        value=time_text,
        inline=False,
    )

    # Canal de log
    log_channel_id = cfg.get("log_channel_id")
    log_ch = guild.get_channel(log_channel_id) if log_channel_id else None
    log_text = log_ch.mention if log_ch else "Não configurado"

    embed.add_field(
        name="Canal de Log",
        value=log_text,
        inline=False,
    )

    # Observações
    obs_text = (
        "Cada cargo configurado possui um limite máximo de banimentos."
        "Ao atingir o limite, o moderador perde todos os seus cargos automaticamente."
        "Se houver Reset Automático, a contagem de bans zera a cada intervalo definido."
        "Sem Reset Automático, o limite é vitalício até ser resetado manualmente."
        "Apenas o dono do servidor está isento deste sistema de proteção."
    )
    embed.add_field(
        name="<:info:1513674628629794889> Observações",
        value=obs_text,
        inline=False,
    )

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
                child.row = 1
                voltar_btn = child

        cfg = _cfg(bot, guild_id) if guild_id is not None else dict(DEFAULTS)
        enabled = cfg.get("enabled", False)

        # Row 0: Voltar, Ativar/Desativar, Configurar Cargo, Configurar Tempo
        if voltar_btn is not None:
            voltar_btn.row = 0
            voltar_btn.style = discord.ButtonStyle.primary
            self.add_item(voltar_btn)
        else:
            btn = BackToModuleButton(module_slug)
            btn.row = 0
            btn.style = discord.ButtonStyle.primary
            self.add_item(btn)

        self.add_item(ToggleGeneralButton(enabled))
        self.add_item(ConfigureCargoButton())
        self.add_item(ConfigureTimeButton())

        # Row 1: Configurar Log, Resetar
        self.add_item(ConfigureLogButton())
        self.add_item(ResetAllButton())


# Botão Ativar / Desativar
class ToggleGeneralButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Desativar" if active else "Ativar",
            style=discord.ButtonStyle.danger if active else discord.ButtonStyle.success,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message(
                embed=_white_embed("Acesso negado", "Sem permissão."),
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(view.bot)
        await _refresh(interaction, view)


# Botão Configurar Cargo
class ConfigureCargoButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Configurar Cargo",
            style=discord.ButtonStyle.secondary,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message(
                embed=_white_embed("Acesso negado", "Sem permissão."),
                ephemeral=True,
            )
            return

        embed = _white_embed(
            "Configurar Cargo - Limite",
            (
                "Informe o cargo (menção ou ID) e o limite de banimentos permitido!\n\n"
                "Exemplo:\n"
                "@Moderador 5\n\n"
                "Para remover o limite de um cargo, envie:\n"
                "@Moderador 0  ou  @Moderador resetar"
            ),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send(
                embed=_white_embed("Tempo esgotado", "Nenhuma alteração foi feita."),
                ephemeral=True,
            )
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)
        roles_config = dict(cfg.get("roles_config", {}))

        # Encontrar ID do cargo
        parsed_id = _parse_id(val)
        if parsed_id is None:
            await interaction.followup.send(
                embed=_white_embed("Erro", "Cargo inválido. Mencione o cargo ou envie o ID."),
                ephemeral=True,
            )
            return

        role = interaction.guild.get_role(parsed_id)
        if role is None:
            await interaction.followup.send(
                embed=_white_embed("Erro", "Cargo não encontrado neste servidor."),
                ephemeral=True,
            )
            return

        # Encontrar o limite
        parts = val.split()
        limit_val = parts[-1] if len(parts) > 1 else ""

        if limit_val.lower() in ("0", "resetar", "remover"):
            if str(parsed_id) in roles_config:
                del roles_config[str(parsed_id)]
                cfg["roles_config"] = roles_config
                _save(view.bot)
                await interaction.followup.send(
                    embed=_white_embed("Cargo removido", f"Configuração do cargo {role.name} removida!"),
                    ephemeral=True,
                )
            else:
                await interaction.followup.send(
                    embed=_white_embed("Erro", "Este cargo não possui limite configurado."),
                    ephemeral=True,
                )
                return
        elif limit_val.isdigit():
            limit = int(limit_val)
            if limit > 0:
                roles_config[str(parsed_id)] = {"limit": limit}
                cfg["roles_config"] = roles_config
                _save(view.bot)
                await interaction.followup.send(
                    embed=_white_embed("Cargo configurado", f"Limite do cargo {role.name} definido para {limit} ban(s)!"),
                    ephemeral=True,
                )
            else:
                await interaction.followup.send(
                    embed=_white_embed("Erro", "O limite deve ser maior que 0. Envie 0 para remover."),
                    ephemeral=True,
                )
                return
        else:
            await interaction.followup.send(
                embed=_white_embed("Erro", "Formato inválido. Exemplo: @Moderador 5"),
                ephemeral=True,
            )
            return

        await _refresh(interaction, view)


# Botão Configurar Tempo
class ConfigureTimeButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Configurar Tempo",
            style=discord.ButtonStyle.secondary,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message(
                embed=_white_embed("Acesso negado", "Sem permissão."),
                ephemeral=True,
            )
            return

        embed = _white_embed(
            "Configurar Tempo - Reset",
            (
                "Informe o tempo para o reset automático dos limites!\n\n"
                "Você pode enviar:\n"
                "3600 (em segundos)\n"
                "30m (em minutos)\n"
                "12h (em horas)\n\n"
                "Digite resetar ou 0 para desativar o reset."
            ),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send(
                embed=_white_embed("Tempo esgotado", "Nenhuma alteração foi feita."),
                ephemeral=True,
            )
            return

        val = msg.content.strip().lower()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if val in ("0", "resetar", "desativar", "nenhum"):
            cfg["reset_window"] = 0
            _save(view.bot)
            await interaction.followup.send(
                embed=_white_embed("Reset desativado", "Reset automático desativado!"),
                ephemeral=True,
            )
        else:
            # Parse tempo
            seconds = 0
            match = re.match(r"^(\d+)([hms]?)$", val)
            if match:
                amount = int(match.group(1))
                unit = match.group(2)
                if unit == "h":
                    seconds = amount * 3600
                elif unit == "m":
                    seconds = amount * 60
                else:
                    seconds = amount

                if seconds > 0:
                    cfg["reset_window"] = seconds
                    _save(view.bot)
                    await interaction.followup.send(
                        embed=_white_embed("Tempo configurado", f"Tempo de reset automático definido para {seconds} segundos!"),
                        ephemeral=True,
                    )
                else:
                    await interaction.followup.send(
                        embed=_white_embed("Erro", "Tempo inválido."),
                        ephemeral=True,
                    )
                    return
            else:
                await interaction.followup.send(
                    embed=_white_embed("Erro", "Formato inválido. Exemplo: 12h ou 30m."),
                    ephemeral=True,
                )
                return

        await _refresh(interaction, view)


# Botão Configurar Log
class ConfigureLogButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Configurar Log",
            style=discord.ButtonStyle.secondary,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message(
                embed=_white_embed("Acesso negado", "Sem permissão."),
                ephemeral=True,
            )
            return

        embed = _white_embed(
            "Configurar Canal de Log",
            (
                "Mencione o canal ou envie o ID do canal que vai receber os logs deste módulo.\n\n"
                "Exemplo:\n"
                "#mod-logs  ou  123456789012345678\n\n"
                "Digite resetar para remover o canal de log configurado."
            ),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send(
                embed=_white_embed("Tempo esgotado", "Nenhuma alteração foi feita."),
                ephemeral=True,
            )
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(view.bot, interaction.guild_id)

        if val.lower() == "resetar":
            cfg["log_channel_id"] = None
            _save(view.bot)
            await interaction.followup.send(
                embed=_white_embed("Log removido", "Canal de log removido com sucesso!"),
                ephemeral=True,
            )
            await _refresh(interaction, view)
            return

        parsed_id = _parse_id(val)
        if parsed_id is None:
            await interaction.followup.send(
                embed=_white_embed("Erro", "Canal inválido. Mencione o canal ou envie o ID."),
                ephemeral=True,
            )
            return

        channel = interaction.guild.get_channel(parsed_id)
        if channel is None or not isinstance(channel, discord.TextChannel):
            await interaction.followup.send(
                embed=_white_embed("Erro", "Canal de texto não encontrado neste servidor."),
                ephemeral=True,
            )
            return

        cfg["log_channel_id"] = parsed_id
        _save(view.bot)
        await interaction.followup.send(
            embed=_white_embed("Log configurado", f"Canal de log definido para {channel.mention}!"),
            ephemeral=True,
        )
        await _refresh(interaction, view)


# Botão Resetar Configurações
class ResetAllButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Resetar Configurações",
            style=discord.ButtonStyle.danger,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message(
                embed=_white_embed("Acesso negado", "Sem permissão."),
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        view.bot.update_guild_config(interaction.guild.id, SECTION, dict(DEFAULTS))

        await _refresh(interaction, view)

# ---------------------------------------------------------------------------
# Listener Cog de Eventos (Proteção Limite de Banimentos)
# ---------------------------------------------------------------------------

class BanLimitListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.ban_records: dict[tuple[int, int], list[float]] = {}

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User | discord.Member) -> None:
        cfg = _cfg(self.bot, guild.id)
        if not cfg.get("enabled", False):
            return

        # Identificar quem baniu (executor)
        executor = None
        try:
            async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.ban):
                if entry.target.id == user.id:
                    executor = entry.user
                    break
        except Exception:
            pass

        if not executor or executor.bot:
            return

        # Donos do servidor ignoram limites de segurança
        if executor.id == guild.owner_id:
            return

        # Verificar se o executor tem algum dos cargos configurados
        roles_config = cfg.get("roles_config", {})
        executor_roles = [role for role in executor.roles if str(role.id) in roles_config]
        if not executor_roles:
            return

        # Usar o limite mais restrito (menor) entre os cargos configurados do executor
        target_role = min(
            executor_roles,
            key=lambda r: roles_config[str(r.id)].get("limit", 5),
        )
        role_cfg = roles_config[str(target_role.id)]
        limit = role_cfg.get("limit", 5)
        reset_window = cfg.get("reset_window", 0)

        now = time.time()
        key = (guild.id, executor.id)

        if key not in self.ban_records:
            self.ban_records[key] = []

        # Filtrar registros antigos (fora do reset_window se configurado)
        if reset_window > 0:
            self.ban_records[key] = [t for t in self.ban_records[key] if now - t < reset_window]

        # Adicionar o ban atual
        self.ban_records[key].append(now)

        # Verificar se ultrapassou o limite
        if len(self.ban_records[key]) > limit:
            # Ultrapassou o limite! Executar ação punitiva
            action_performed = "Cargos de moderação removidos"
            try:
                # Remove todos os cargos do moderador (exceto cargo padrão ou cargos acima do bot)
                roles_to_remove = [r for r in executor.roles if not r.is_default() and r < guild.me.top_role]
                if roles_to_remove:
                    await executor.remove_roles(*roles_to_remove, reason="Limite de Banimentos excedido.")
                    action_performed = "Cargos removidos com sucesso"
                else:
                    action_performed = "Nenhum cargo removido (Permissão insuficiente)"
            except discord.Forbidden:
                action_performed = "Falha ao remover cargos (Permissão insuficiente)"

            # Enviar Log para canal configurado (ou fallback em outro módulo)
            log_channel_id = cfg.get("log_channel_id")
            if not log_channel_id:
                # Fallback inteligente para canal de logs de outros módulos
                for slug in ["config_filtering_invites", "config_filtering_offensive", "config_filtering_spam"]:
                    sec = self.bot.get_config_section(guild.id, slug)
                    if sec.get("log_channel_id"):
                        log_channel_id = sec["log_channel_id"]
                        break

            if log_channel_id:
                log_ch = guild.get_channel(log_channel_id)
                if log_ch and isinstance(log_ch, discord.TextChannel):
                    embed = discord.Embed(
                        title="Alerta: Limite de Banimentos Excedido",
                        description=f"O moderador {executor.mention} atingiu o limite máximo de banimentos configurado.",
                        color=WHITE_COLOR,
                        timestamp=discord.utils.utcnow(),
                    )
                    embed.add_field(
                        name="Moderador:",
                        value=f"└─ {executor.name} ({executor.id})",
                        inline=False,
                    )
                    embed.add_field(
                        name="Cargo Monitorado:",
                        value=f"└─ {target_role.name}",
                        inline=False,
                    )
                    embed.add_field(
                        name="Limite Configurado:",
                        value=f"└─ {limit} banimento(s)",
                        inline=False,
                    )
                    embed.add_field(
                        name="Total de Bans:",
                        value=f"└─ {len(self.ban_records[key])} banimento(s)",
                        inline=False,
                    )
                    embed.add_field(
                        name="Janela de Tempo:",
                        value=f"└─ {_format_window(reset_window)}",
                        inline=False,
                    )
                    embed.add_field(
                        name="Ação Executada:",
                        value=f"└─ {action_performed}",
                        inline=False,
                    )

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
    await bot.add_cog(BanLimitListener(bot))