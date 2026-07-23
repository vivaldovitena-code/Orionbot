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

SECTION = "config_filtering_offensive"
TITLE = "Anti Fake"
DESCRIPTION = (
    "Sistema de proteccao focado em impedir a entrada de contas suspeitas, contas recem-criadas, "
    "alts, trolls e utilizadores criados apenas para raids ou spam dentro do servidor."
)

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "min_days": 3,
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
    min_days = cfg.get("min_days", 3)
    log_channel_id = cfg.get("log_channel_id")

    embed = discord.Embed(
        title=TITLE,
        description=DESCRIPTION,
        color=0xFFFFFF,
    )

    if owner_id:
        embed.add_field(
            name="Administrador",
            value=f"<@{owner_id}> ({owner_id})",
            inline=False,
        )

    # Informacoes do status
    embed.add_field(name="Status da Proteccao", value="Ativa" if enabled else "Inativa", inline=True)
    embed.add_field(name="Idade Minima da Conta", value=f"`{min_days}` dia(s)", inline=True)

    log_ch = guild.get_channel(log_channel_id) if log_channel_id else None
    embed.add_field(name="Canal de Logs", value=log_ch.mention if log_ch else "Nao configurado", inline=True)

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

        # Remover botoes herdados
        voltar_btn: discord.ui.Item | None = None
        for child in list(self.children):
            self.remove_item(child)
            if isinstance(child, BackToModuleButton):
                child.row = 2
                voltar_btn = child

        cfg = _cfg(bot, guild_id) if guild_id is not None else dict(DEFAULTS)
        enabled = cfg.get("enabled", False)

        # Row 0: Ativar/Desativar e Definir Dias
        self.add_item(ToggleGeneralButton(enabled))
        self.add_item(SetDaysButton())

        # Row 1: Log e Resetar
        self.add_item(SetLogButton())
        self.add_item(ResetAllButton())

        # Row 2: Voltar e Inicio
        if voltar_btn is not None:
            self.add_item(voltar_btn)
        else:
            self.add_item(BackToModuleButton(module_slug))
        self.add_item(HomeButton())


# Botao de Ativar/Desativar
class ToggleGeneralButton(discord.ui.Button):
    def __init__(self, active: bool) -> None:
        super().__init__(
            label="Ativado" if active else "Desativado",
            style=discord.ButtonStyle.success if active else discord.ButtonStyle.danger,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(view.bot)
        await _refresh(interaction, view)


# Botao para definir quantidade de dias
class SetDaysButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Definir Dias",
            style=discord.ButtonStyle.primary,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        embed = discord.Embed(
            title="Definir Idade Minima",
            description=(
                "Informe quantos dias de criacao minimas a conta do usuario devera ter para poder entrar no servidor.\n\n"
                "**EXEMPLO:**\n"
                "Se for no minimo 3 dias, voce devera digitar apenas `3` para eu coletar."
            ),
            color=0xFFFFFF,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send(
                embed=discord.Embed(title="Tempo Esgotado", description="Nenhuma alteracao foi feita.", color=0xFFFFFF),
                ephemeral=True,
            )
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        if val.isdigit():
            dias = int(val)
            if dias >= 0:
                cfg = _cfg(view.bot, interaction.guild_id)
                cfg["min_days"] = dias
                _save(view.bot)
                await interaction.followup.send(
                    embed=discord.Embed(
                        title="Idade Minima Atualizada",
                        description=f"Idade minima da conta atualizada para `{dias}` dia(s).",
                        color=0xFFFFFF,
                    ),
                    ephemeral=True,
                )
                await _refresh(interaction, view)
            else:
                await interaction.followup.send(
                    embed=discord.Embed(title="Valor Invalido", description="Por favor, envie um numero inteiro positivo.", color=0xFFFFFF),
                    ephemeral=True,
                )
        else:
            await interaction.followup.send(
                embed=discord.Embed(title="Valor Invalido", description="Valor invalido. Envie apenas um numero inteiro.", color=0xFFFFFF),
                ephemeral=True,
            )


# Botao para definir canal de Log
class SetLogButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Log",
            style=discord.ButtonStyle.secondary,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        await interaction.response.send_modal(
            LogsModal(view.bot, view.owner_id, view.module_slug, interaction.guild_id, interaction.message)
        )


class LogsModal(discord.ui.Modal, title="Definir Canal de Logs"):
    canal = discord.ui.TextInput(
        label="Canal de logs do Anti-Fake",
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
                embed=discord.Embed(title="Erro", description="Canal invalido.", color=0xFFFFFF),
                ephemeral=True,
            )
            return
        channel = interaction.guild.get_channel(parsed_id)
        if channel is None:
            await interaction.followup.send(
                embed=discord.Embed(title="Erro", description=f"Canal com ID {parsed_id} nao encontrado.", color=0xFFFFFF),
                ephemeral=True,
            )
            return

        cfg = _cfg(self.bot, self.guild_id)
        cfg["log_channel_id"] = parsed_id
        _save(self.bot)

        embed, new_view = await build_panel(interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id), owner_id=self.owner_id)
        await self.parent_message.edit(embed=embed, view=new_view)


# Botao de Resetar
class ResetAllButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Resetar",
            style=discord.ButtonStyle.danger,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        await interaction.response.defer()
        view.bot.update_guild_config(interaction.guild.id, SECTION, dict(DEFAULTS))

        embed, new_view = await build_panel(interaction.guild, view.bot, _fetch_config(view.bot, interaction.guild_id), owner_id=view.owner_id)
        await interaction.message.edit(embed=embed, view=new_view)

# ---------------------------------------------------------------------------
# Listener Cog de Eventos (Proteccao Anti-Fake real)
# ---------------------------------------------------------------------------

class AntiFakeListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        guild = member.guild
        cfg = _cfg(self.bot, guild.id)
        if not cfg.get("enabled", False):
            return

        min_days = cfg.get("min_days", 3)
        created_at = member.created_at
        now = discord.utils.utcnow()
        account_age_days = (now - created_at).days

        if account_age_days < min_days:
            reason = f"Anti-Fake: Conta criada ha {account_age_days} dias (minimo exigido: {min_days} dias)"
            try:
                await member.kick(reason=reason)
            except discord.Forbidden:
                pass

            # Registar no canal de Logs
            log_channel_id = cfg.get("log_channel_id")
            if log_channel_id:
                log_ch = guild.get_channel(log_channel_id)
                if log_ch and isinstance(log_ch, discord.TextChannel):
                    embed = discord.Embed(
                        title="Anti-Fake — Entrada Bloqueada",
                        color=0xFFFFFF,
                        timestamp=now,
                    )
                    embed.add_field(name="Usuario", value=f"{member.mention} ({member} / ID: {member.id})", inline=False)
                    embed.add_field(name="Idade da Conta", value=f"`{account_age_days}` dia(s) (Criada em: {created_at.strftime('%d/%m/%Y %H:%M')})", inline=True)
                    embed.add_field(name="Minimo Exigido", value=f"`{min_days}` dia(s)", inline=True)
                    embed.add_field(name="Acao Executada", value="`Expulso (Kick)`", inline=True)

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
    await bot.add_cog(AntiFakeListener(bot))