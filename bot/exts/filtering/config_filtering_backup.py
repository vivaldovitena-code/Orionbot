from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import discord
from discord.ext import commands, tasks

from bot.utils.panels import SectionConfigView, build_section_panel
from bot.exts.backend.menu import BackToModuleButton, HomeButton

# ---------------------------------------------------------------------------
# Registo no menu de filtragem
# Set to an empty list to avoid duplicates in menu discovery since it is
# already expanded in the main config_filtering.py.
# ---------------------------------------------------------------------------

MENU_INFO = []

SECTION = "config_filtering_backup"
TITLE = "Backup"
DESCRIPTION = (
    "Sistema de backup automatico e restauracao contra nukers."
)

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "exempt_roles": [],  # Cargos permitidos a fazer alteracoes (int)
    "reset_window": 3600,  # Intervalo de backup em segundos, ex: 3600 (1 hora)
    "log_channel_id": None,
    "last_backup_time": None,  # Timestamp float
    "backup_data": {},  # { "channels": [...], "roles": [...] }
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


def _log_base_embed(bot: Any, guild: discord.Guild, title: str, description: str) -> discord.Embed:
    embed = discord.Embed(
        title=title,
        description=description,
        color=WHITE_COLOR,
        timestamp=discord.utils.utcnow(),
    )
    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.set_footer(
        text=guild.name,
        icon_url=guild.icon.url if guild.icon else None,
    )
    return embed


# ---------------------------------------------------------------------------
# Função utilitária de backup do servidor
# ---------------------------------------------------------------------------

async def create_backup(guild: discord.Guild, bot: Any) -> dict[str, Any]:
    # Snap role details
    roles_data = []
    for r in sorted(guild.roles, key=lambda x: x.position, reverse=True):
        if r.is_default() or r.managed:
            continue
        roles_data.append({
            "id": r.id,
            "name": r.name,
            "color": r.color.value,
            "hoist": r.hoist,
            "mentionable": r.mentionable,
            "permissions": r.permissions.value,
            "position": r.position,
        })

    # Snap channel details
    channels_data = []
    for c in sorted(guild.channels, key=lambda x: x.position):
        c_type = "text"
        if isinstance(c, discord.VoiceChannel):
            c_type = "voice"
        elif isinstance(c, discord.CategoryChannel):
            c_type = "category"
        elif isinstance(c, discord.ForumChannel):
            c_type = "forum"
        elif isinstance(c, discord.StageChannel):
            c_type = "stage"

        overwrites = []
        for target, overwrite in c.overwrites.items():
            is_role = isinstance(target, discord.Role)
            target_id = target.id
            allow, deny = overwrite.pair()
            overwrites.append({
                "target_id": target_id,
                "is_role": is_role,
                "allow": allow.value,
                "deny": deny.value,
            })

        channels_data.append({
            "id": c.id,
            "name": c.name,
            "type": c_type,
            "category_id": c.category_id if hasattr(c, "category_id") else None,
            "position": c.position,
            "topic": getattr(c, "topic", None),
            "nsfw": getattr(c, "nsfw", False),
            "overwrites": overwrites,
        })

    backup_data = {
        "channels": channels_data,
        "roles": roles_data,
    }
    return backup_data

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
    reset_window = cfg.get("reset_window", 3600)
    exempt_roles = cfg.get("exempt_roles", [])
    last_backup_time = cfg.get("last_backup_time")
    backup_data = cfg.get("backup_data", {})

    embed = discord.Embed(
        title=TITLE,
        color=WHITE_COLOR,
    )

    if owner_id:
        embed.add_field(
            name="Administrador",
            value=f"<@{owner_id}> ({owner_id})",
            inline=False,
        )

    # Status e informações de backups
    status_text = "<a:38899greenloading:1513667812088873073> (Ativado)" if enabled else " <a:31830redloading:1513667612230418494> (Desativado)"
    
    if backup_data:
        channels_count = len(backup_data.get("channels", []))
        roles_count = len(backup_data.get("roles", []))
        backup_status = f"Backup disponivel ({channels_count} canais, {roles_count} cargos)"
    else:
        backup_status = "Nenhum backup encontrado"

    log_ch = guild.get_channel(log_channel_id) if log_channel_id else None
    log_text = log_ch.mention if log_ch else "Não definido."

    if reset_window > 0:
        if reset_window >= 3600:
            hours = int(reset_window / 3600)
            interval_text = f"{hours} hora(s)"
        else:
            minutes = int(reset_window / 60)
            interval_text = f"{minutes} minuto(s)"
    else:
        interval_text = "Desativado"

    if exempt_roles:
        roles_list = [(guild.get_role(r).mention if guild.get_role(r) else f"`{r}`") for r in exempt_roles]
        roles_text = ", ".join(roles_list)
    else:
        roles_text = "Não definido"

    if last_backup_time:
        last_backup_str = time.strftime("%d/%m/%Y %H:%M", time.localtime(last_backup_time))
    else:
        last_backup_str = "Nenhum backup foi feito."

    info_text = (
        f"Status:  {status_text}\n"
        f"Backup:  {backup_status}\n"
        f"Canal de Logs:  {log_text}\n"
        f"Backup a cada:  {interval_text}\n"
        f"Cargos Permitidos:  {roles_text}\n"
        f"Último Backup:  {last_backup_str}"
    )
    embed.add_field(name="<:info:1513674628629794889> Informações", value=info_text, inline=False)

    # Observações
    obs_text = "O sistema fará backups automáticos do servidor no intervalo configurado e poderá restaurar canais/cargos excluídos por usuários não autorizados."
    embed.add_field(name="<:info:1513674628629794889> Observações", value=obs_text, inline=False)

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

        # Row 1: Voltar, Ativar/Desativar, Definir Cargos, Definir Intervalo, Definir Logs
        if voltar_btn is not None:
            voltar_btn.row = 1
            voltar_btn.style = discord.ButtonStyle.primary
            self.add_item(voltar_btn)
        else:
            btn = BackToModuleButton(module_slug)
            btn.row = 1
            btn.style = discord.ButtonStyle.primary
            self.add_item(btn)

        self.add_item(ToggleGeneralButton(enabled))
        self.add_item(ConfigureCargosButton())
        self.add_item(ConfigureIntervalButton())
        self.add_item(ConfigureLogsButton())

        # Row 2: Resetar Configurações
        self.add_item(ResetAllButton())


# Botão Ativar / Desativar
class ToggleGeneralButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Desativar" if active else "Ativar",
            style=discord.ButtonStyle.danger if active else discord.ButtonStyle.success,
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
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        
        # Forçar backup inicial imediato se ativado
        if cfg["enabled"] and not cfg.get("backup_data"):
            try:
                cfg["backup_data"] = await create_backup(interaction.guild, view.bot)
                cfg["last_backup_time"] = time.time()
            except Exception:
                pass

        _save(view.bot)
        await _refresh(interaction, view)


# Botão Definir Cargos
class ConfigureCargosButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Definir Cargos",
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

        await interaction.response.send_modal(
            ExemptRolesModal(view.bot, view.owner_id, view.module_slug, interaction.guild_id, interaction.message)
        )


class ExemptRolesModal(discord.ui.Modal, title="Definir Cargos Permitidos"):
    cargos = discord.ui.TextInput(
        label="Cargos permitidos a fazer alteracoes",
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
        val = self.cargos.value.strip()

        cfg = _cfg(self.bot, self.guild_id)

        if val.lower() == "resetar":
            cfg["exempt_roles"] = []
            _save(self.bot)
            await interaction.followup.send(
                embed=_white_embed("Lista limpa", "Lista de cargos permitidos limpa com sucesso!"),
                ephemeral=True,
            )
            embed, new_view = await build_panel(interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id), owner_id=self.owner_id)
            await self.parent_message.edit(embed=embed, view=new_view)
            return

        parsed_id = _parse_id(val)
        if parsed_id is None:
            await interaction.followup.send(
                embed=_white_embed("Erro", "Cargo inválido. Use menção ou ID numérico."),
                ephemeral=True,
            )
            return

        role = interaction.guild.get_role(parsed_id)
        if role is None:
            await interaction.followup.send(
                embed=_white_embed("Erro", "Cargo não encontrado no servidor."),
                ephemeral=True,
            )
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
        await interaction.followup.send(
            embed=_white_embed("Lista atualizada", msg),
            ephemeral=True,
        )

        embed, new_view = await build_panel(interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id), owner_id=self.owner_id)
        await self.parent_message.edit(embed=embed, view=new_view)


# Botão Definir Intervalo
class ConfigureIntervalButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Definir Intervalo",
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
            "Definir Intervalo de Backup",
            (
                "Informe o intervalo de tempo para os backups automáticos!\n\n"
                "Você pode enviar:\n"
                "3600 (em segundos)\n"
                "30m (em minutos)\n"
                "1h (em horas)\n\n"
                "Digite resetar ou 0 para desativar o backup automático."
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
                embed=_white_embed("Backup desativado", "Backup automático desativado!"),
                ephemeral=True,
            )
        else:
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
                        embed=_white_embed("Intervalo configurado", f"Intervalo de backup automático definido para {seconds} segundos!"),
                        ephemeral=True,
                    )
                else:
                    await interaction.followup.send(
                        embed=_white_embed("Erro", "Intervalo inválido."),
                        ephemeral=True,
                    )
                    return
            else:
                await interaction.followup.send(
                    embed=_white_embed("Erro", "Formato inválido. Exemplo: 1h ou 30m."),
                    ephemeral=True,
                )
                return

        await _refresh(interaction, view)


# Botão Definir Logs
class ConfigureLogsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Definir Logs",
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

        await interaction.response.send_modal(
            LogsModal(view.bot, view.owner_id, view.module_slug, interaction.guild_id, interaction.message)
        )


class LogsModal(discord.ui.Modal, title="Definir Canal de Logs"):
    canal = discord.ui.TextInput(
        label="Canal de logs do Backup",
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
            await interaction.followup.send(
                embed=_white_embed("Erro", "Canal inválido."),
                ephemeral=True,
            )
            return
        channel = interaction.guild.get_channel(parsed_id)
        if channel is None:
            await interaction.followup.send(
                embed=_white_embed("Erro", f"Canal com ID {parsed_id} não encontrado."),
                ephemeral=True,
            )
            return

        cfg = _cfg(self.bot, self.guild_id)
        cfg["log_channel_id"] = parsed_id
        _save(self.bot)

        embed, new_view = await build_panel(interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id), owner_id=self.owner_id)
        await self.parent_message.edit(embed=embed, view=new_view)


# Botão Resetar Configurações
class ResetAllButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Resetar Configurações",
            style=discord.ButtonStyle.danger,
            row=2,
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
# Listener e Loop Cog de Eventos (Proteção Backup e Anti-Nuke)
# ---------------------------------------------------------------------------

class BackupListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.auto_backup_loop.start()

    def cog_unload(self) -> None:
        self.auto_backup_loop.cancel()

    @tasks.loop(seconds=60.0)
    async def auto_backup_loop(self) -> None:
        await self.bot.wait_until_ready()
        for guild in self.bot.guilds:
            try:
                cfg = _cfg(self.bot, guild.id)
                if not cfg.get("enabled", False):
                    continue

                reset_window = cfg.get("reset_window", 3600)
                if reset_window <= 0:
                    continue

                last_backup = cfg.get("last_backup_time")
                now = time.time()

                if last_backup is None or now - last_backup >= reset_window:
                    backup_data = await create_backup(guild, self.bot)
                    cfg["backup_data"] = backup_data
                    cfg["last_backup_time"] = now
                    _save(self.bot)
            except Exception:
                pass

    async def _resolve_log_channel(self, guild: discord.Guild, cfg: dict[str, Any]) -> discord.TextChannel | None:
        log_channel_id = cfg.get("log_channel_id")
        if not log_channel_id:
            for slug in ["config_filtering_invites", "config_filtering_offensive", "config_filtering_spam", "config_filtering_bans"]:
                sec = self.bot.get_config_section(guild.id, slug)
                if sec.get("log_channel_id"):
                    log_channel_id = sec["log_channel_id"]
                    break

        if not log_channel_id:
            return None

        log_ch = guild.get_channel(log_channel_id)
        if log_ch and isinstance(log_ch, discord.TextChannel):
            return log_ch
        return None

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        guild = channel.guild
        cfg = _cfg(self.bot, guild.id)
        if not cfg.get("enabled", False):
            return

        # Identificar executor da deleção
        deleter = None
        try:
            async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.channel_delete):
                if entry.target.id == channel.id:
                    deleter = entry.user
                    break
        except Exception:
            pass

        if not deleter or deleter.bot:
            return

        # Donos do servidor ignoram restrições
        is_authorized = False
        punishment_performed = "Nenhuma ação necessária (usuário autorizado)"

        if deleter.id == guild.owner_id:
            is_authorized = True
        else:
            exempt_roles = cfg.get("exempt_roles", [])
            if any(role.id in exempt_roles for role in deleter.roles):
                is_authorized = True

        if not is_authorized:
            # Canal deletado sem autorização! Executar punição ao nuker
            punishment_performed = "Cargos de moderação removidos"
            try:
                roles_to_remove = [r for r in deleter.roles if not r.is_default() and r < guild.me.top_role]
                if roles_to_remove:
                    await deleter.remove_roles(*roles_to_remove, reason="Deletou canal sem autorização.")
                    punishment_performed = "Cargos removidos com sucesso"
                else:
                    punishment_performed = "Nenhum cargo removido (Permissão insuficiente)"
            except discord.Forbidden:
                punishment_performed = "Falha ao remover cargos (Permissão insuficiente)"

        # Tentar restaurar o canal do último backup
        backup_data = cfg.get("backup_data", {})
        channels = backup_data.get("channels", [])

        chan_data = None
        for c in channels:
            if c.get("id") == channel.id:
                chan_data = c
                break

        restore_status = "Nenhum backup encontrado para este canal"

        if chan_data:
            restore_status = "Falha ao restaurar"
            try:
                c_type = chan_data.get("type", "text")
                c_name = chan_data.get("name", "restaurado")
                category_id = chan_data.get("category_id")

                category = guild.get_channel(category_id) if category_id else None
                new_channel = None

                if c_type == "text":
                    new_channel = await guild.create_text_channel(
                        name=c_name,
                        category=category,
                        topic=chan_data.get("topic"),
                        nsfw=chan_data.get("nsfw", False),
                        reason="Restauração automática: Canal deletado por usuário não autorizado."
                    )
                elif c_type == "voice":
                    new_channel = await guild.create_voice_channel(
                        name=c_name,
                        category=category,
                        reason="Restauração automática: Canal deletado por usuário não autorizado."
                    )
                elif c_type == "category":
                    new_channel = await guild.create_category(
                        name=c_name,
                        reason="Restauração automática: Categoria deletada por usuário não autorizado."
                    )

                if new_channel:
                    # Re-adicionar permissões (overwrites)
                    overwrites_data = chan_data.get("overwrites", [])
                    actual_overwrites = {}
                    for ow in overwrites_data:
                        target_id = ow.get("target_id")
                        is_role = ow.get("is_role", True)
                        allow_val = ow.get("allow", 0)
                        deny_val = ow.get("deny", 0)

                        target = guild.get_role(target_id) if is_role else guild.get_member(target_id)
                        if target:
                            actual_overwrites[target] = discord.PermissionOverwrite.from_pair(
                                discord.Permissions(allow_val),
                                discord.Permissions(deny_val)
                            )
                    if actual_overwrites:
                        await new_channel.edit(overwrites=actual_overwrites)

                    try:
                        await new_channel.edit(position=chan_data.get("position", 0))
                    except Exception:
                        pass

                    restore_status = "Canal restaurado com sucesso a partir do backup"
            except Exception as e:
                restore_status = f"Falha ao restaurar: {str(e)}"

        # Enviar Log
        log_ch = await self._resolve_log_channel(guild, cfg)
        if log_ch:
            embed = _log_base_embed(
                self.bot,
                guild,
                "Alerta: Canal Deletado",
                f"O canal `{channel.name}` foi deletado por {deleter.mention}.",
            )
            embed.add_field(name="Usuário:", value=f"{deleter.name} ({deleter.id})", inline=False)
            embed.add_field(name="ID do Usuário:", value=str(deleter.id), inline=False)
            embed.add_field(name="Ação Detectada:", value="Channel Delete", inline=False)
            embed.add_field(name="Autorizado:", value="Sim" if is_authorized else "Não", inline=False)
            embed.add_field(name="Punição Aplicada:", value=punishment_performed, inline=False)
            embed.add_field(name="Restauração do Backup:", value=restore_status, inline=False)
            try:
                await log_ch.send(embed=embed)
            except Exception:
                pass

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role) -> None:
        guild = role.guild
        cfg = _cfg(self.bot, guild.id)
        if not cfg.get("enabled", False):
            return

        # Identificar executor da deleção
        deleter = None
        try:
            async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.role_delete):
                if entry.target.id == role.id:
                    deleter = entry.user
                    break
        except Exception:
            pass

        if not deleter or deleter.bot:
            return

        is_authorized = False
        punishment_performed = "Nenhuma ação necessária (usuário autorizado)"

        if deleter.id == guild.owner_id:
            is_authorized = True
        else:
            exempt_roles = cfg.get("exempt_roles", [])
            if any(r.id in exempt_roles for r in deleter.roles):
                is_authorized = True

        if not is_authorized:
            punishment_performed = "Cargos de moderação removidos"
            try:
                roles_to_remove = [r for r in deleter.roles if not r.is_default() and r < guild.me.top_role]
                if roles_to_remove:
                    await deleter.remove_roles(*roles_to_remove, reason="Deletou cargo sem autorização.")
                    punishment_performed = "Cargos removidos com sucesso"
                else:
                    punishment_performed = "Nenhum cargo removido (Permissão insuficiente)"
            except discord.Forbidden:
                punishment_performed = "Falha ao remover cargos (Permissão insuficiente)"

        backup_data = cfg.get("backup_data", {})
        roles = backup_data.get("roles", [])

        role_data = None
        for r in roles:
            if r.get("id") == role.id:
                role_data = r
                break

        restore_status = "Nenhum backup encontrado para este cargo"

        if role_data:
            restore_status = "Falha ao restaurar"
            try:
                new_role = await guild.create_role(
                    name=role_data.get("name", "cargo-restaurado"),
                    color=discord.Color(role_data.get("color", 0)),
                    hoist=role_data.get("hoist", False),
                    mentionable=role_data.get("mentionable", False),
                    permissions=discord.Permissions(role_data.get("permissions", 0)),
                    reason="Restauração automática: Cargo deletado por usuário não autorizado."
                )

                try:
                    await new_role.edit(position=role_data.get("position", 1))
                except Exception:
                    pass

                restore_status = "Cargo restaurado com sucesso a partir do backup"
            except Exception as e:
                restore_status = f"Falha ao restaurar: {str(e)}"

        # Enviar Log
        log_ch = await self._resolve_log_channel(guild, cfg)
        if log_ch:
            embed = _log_base_embed(
                self.bot,
                guild,
                "Alerta: Cargo Deletado",
                f"O cargo `{role.name}` foi deletado por {deleter.mention}.",
            )
            embed.add_field(name="Usuário:", value=f"{deleter.name} ({deleter.id})", inline=False)
            embed.add_field(name="ID do Usuário:", value=str(deleter.id), inline=False)
            embed.add_field(name="Ação Detectada:", value="Role Delete", inline=False)
            embed.add_field(name="Autorizado:", value="Sim" if is_authorized else "Não", inline=False)
            embed.add_field(name="Punição Aplicada:", value=punishment_performed, inline=False)
            embed.add_field(name="Restauração do Backup:", value=restore_status, inline=False)
            try:
                await log_ch.send(embed=embed)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(BackupListener(bot))