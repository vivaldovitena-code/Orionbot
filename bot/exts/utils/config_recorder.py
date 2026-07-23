from __future__ import annotations

import asyncio
from typing import Any

import discord

from bot.bot import OrionBot
from bot.utils.panels import SectionConfigView, build_section_panel
from bot.exts.backend.menu import BackToModuleButton, HomeButton

# ── Metadados do módulo ────────────────────────────────────
MENU_INFO = {
    "name": "Gravador de Call",
    "description": "Grave áudios de chamadas de voz diretamente pelo bot.",
}

SECTION     = "call_recorder"
TITLE       = "Gravador de Call"
DESCRIPTION = "Configure o gravador de áudio das chamadas de voz."

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "channel_id": None,
    "allowed_roles": [],
    "max_time": 600,  # 10 minutos
}


def _get_section(config: Any) -> dict[str, Any]:
    raw = config.get(SECTION, {}) if config else {}
    return {**DEFAULTS, **raw}


# ── Embed principal ────────────────────────────────────────

def build_recorder_embed(
    guild: discord.Guild,
    bot: OrionBot,
    data: dict[str, Any],
) -> discord.Embed:
    icon = guild.icon.url if guild.icon else None
    
    # Canal de envio
    channel_id = data.get("channel_id")
    channel_str = f"<#{channel_id}>" if channel_id else "`Não configurado`"
    
    # Cargos autorizados
    allowed_roles = data.get("allowed_roles") or []
    if allowed_roles:
        roles_str = " ".join([f"<@&{role_id}>" for role_id in allowed_roles])
    else:
        roles_str = "`Nenhum (Apenas Admin)`"
        
    # Tempo máximo de gravação
    max_time = data.get("max_time", 600)
    if max_time >= 60:
        minutes = max_time // 60
        seconds = max_time % 60
        time_str = f"{minutes} minutos" + (f" e {seconds} segundos" if seconds else "")
    else:
        time_str = f"{max_time} segundos"

    e = discord.Embed(
        title=f"Gravador de Call - {guild.name}",
        color=0x5865F2,  # Cor Blurple
        timestamp=discord.utils.utcnow(),
    )

    # Informações
    e.add_field(
        name="🟣 Informações",
        value=(
            f"**Canal:** {channel_str}\n"
            f"**Cargos Permitidos:** {roles_str}\n"
            f"**Tempo de Gravação:** {time_str}"
        ),
        inline=False,
    )

    # Observações
    e.add_field(
        name="🟣 Observações:",
        value="Configure o canal onde o áudio será enviado. Basta usar o comando prefixo `!gravar` na chamada em que você está.",
        inline=False,
    )

    # Obter avatar do bot para o painel
    appearance = bot.get_config_section(guild.id, "appearance")
    avatar_url = appearance.get("avatar_url") or (bot.user.display_avatar.url if bot.user else None)
    if avatar_url:
        e.set_thumbnail(url=avatar_url)

    e.set_footer(text=f"{guild.name} • Gravador", icon_url=icon)
    return e


# ── Botões Customizados ────────────────────────────────────

class _ChannelConfigButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Canal", style=discord.ButtonStyle.secondary)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: RecorderConfigView = self.view  # type: ignore[assignment]
        prompt = await interaction.channel.send(
            f"Olá, {interaction.user.mention}! Envie a menção do canal ou o ID onde os áudios das gravações serão enviados.\n"
            f"> Tens **60s** para responder. Digite `cancelar` para abortar."
        )
        await interaction.response.defer()

        def check(m: discord.Message) -> bool:
            return (
                m.author.id == interaction.user.id
                and m.channel.id == interaction.channel_id
                and bool(m.content.strip())
            )

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            await prompt.delete()
            await interaction.followup.send("Tempo esgotado. Nenhuma alteração foi feita.", ephemeral=True)
            return

        try:
            await prompt.delete()
            await msg.delete()
        except discord.HTTPException:
            pass

        content = msg.content.strip()
        if content.lower() == "cancelar":
            await interaction.followup.send("Operação cancelada.", ephemeral=True)
            return

        # Resolve o ID do canal
        channel_id = None
        if content.startswith("<#") and content.endswith(">"):
            try:
                channel_id = int(content[2:-1])
            except ValueError:
                pass
        else:
            try:
                channel_id = int(content)
            except ValueError:
                pass

        channel = interaction.guild.get_channel(channel_id) if channel_id else None  # type: ignore[union-attr]
        if not channel or not isinstance(channel, (discord.TextChannel, discord.Thread)):
            await interaction.followup.send("Canal de texto inválido. Certifique-se de que é um canal de texto/thread deste servidor.", ephemeral=True)
            return

        await view.save_field("channel_id", channel.id)
        await interaction.followup.send(f"Canal de envio configurado para {channel.mention} com sucesso!", ephemeral=True)
        await view.refresh(interaction)


class _RolesConfigButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Cargos", style=discord.ButtonStyle.secondary)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: RecorderConfigView = self.view  # type: ignore[assignment]
        prompt = await interaction.channel.send(
            f"Olá, {interaction.user.mention}! Envie a menção do(s) cargo(s) ou ID(s) com permissão para usar o comando de gravação.\n"
            f"> Pode enviar múltiplos cargos separados por espaço. Digite `todos` para permitir todos os cargos, ou `cancelar` para abortar.\n"
            f"> Tens **60s** para responder."
        )
        await interaction.response.defer()

        def check(m: discord.Message) -> bool:
            return (
                m.author.id == interaction.user.id
                and m.channel.id == interaction.channel_id
                and bool(m.content.strip())
            )

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            await prompt.delete()
            await interaction.followup.send("Tempo esgotado. Nenhuma alteração foi feita.", ephemeral=True)
            return

        try:
            await prompt.delete()
            await msg.delete()
        except discord.HTTPException:
            pass

        content = msg.content.strip()
        if content.lower() == "cancelar":
            await interaction.followup.send("Operação cancelada.", ephemeral=True)
            return

        if content.lower() == "todos":
            await view.save_field("allowed_roles", [])
            await interaction.followup.send("Cargos autorizados limpos! Apenas administradores do bot/servidor terão permissão especial.", ephemeral=True)
            await view.refresh(interaction)
            return

        # Extrair cargos
        role_ids = []
        words = content.split()
        for word in words:
            role_id = None
            if word.startswith("<@&") and word.endswith(">"):
                try:
                    role_id = int(word[3:-1])
                except ValueError:
                    pass
            else:
                try:
                    role_id = int(word)
                except ValueError:
                    pass
            if role_id:
                role = interaction.guild.get_role(role_id)  # type: ignore[union-attr]
                if role:
                    role_ids.append(role.id)

        if not role_ids:
            await interaction.followup.send("Nenhum cargo válido encontrado. Mencionou os cargos ou digitou IDs válidos deste servidor?", ephemeral=True)
            return

        await view.save_field("allowed_roles", role_ids)
        roles_mentions = " ".join([f"<@&{rid}>" for rid in role_ids])
        await interaction.followup.send(f"Cargos autorizados configurados com sucesso: {roles_mentions}", ephemeral=True)
        await view.refresh(interaction)


class _TimeConfigButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar Tempo", style=discord.ButtonStyle.secondary)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: RecorderConfigView = self.view  # type: ignore[assignment]
        prompt = await interaction.channel.send(
            f"Olá, {interaction.user.mention}! Digite o tempo máximo de gravação em segundos (entre 5 e 600 segundos).\n"
            f"> Exemplo: `15` para 15 segundos, `600` para 10 minutos.\n"
            f"> Tens **60s** para responder. Digite `cancelar` para abortar."
        )
        await interaction.response.defer()

        def check(m: discord.Message) -> bool:
            return (
                m.author.id == interaction.user.id
                and m.channel.id == interaction.channel_id
                and bool(m.content.strip())
            )

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=60)
        except asyncio.TimeoutError:
            await prompt.delete()
            await interaction.followup.send("Tempo esgotado. Nenhuma alteração foi feita.", ephemeral=True)
            return

        try:
            await prompt.delete()
            await msg.delete()
        except discord.HTTPException:
            pass

        content = msg.content.strip()
        if content.lower() == "cancelar":
            await interaction.followup.send("Operação cancelada.", ephemeral=True)
            return

        try:
            seconds = int(content)
        except ValueError:
            await interaction.followup.send("Por favor, digite um número inteiro válido.", ephemeral=True)
            return

        if not (5 <= seconds <= 600):
            await interaction.followup.send("O tempo máximo de gravação deve ser de pelo menos 5 segundos e no máximo 600 segundos (10 minutos).", ephemeral=True)
            return

        await view.save_field("max_time", seconds)
        await interaction.followup.send(f"Tempo máximo de gravação configurado para {seconds} segundos com sucesso!", ephemeral=True)
        await view.refresh(interaction)


class _ResetConfigButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar Configurações", style=discord.ButtonStyle.danger)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: RecorderConfigView = self.view  # type: ignore[assignment]
        view.bot.update_guild_config(view.guild.id, SECTION, dict(DEFAULTS))
        await interaction.response.send_message("Configurações resetadas com sucesso!", ephemeral=True)
        await view.refresh(interaction)


# ── View Principal ─────────────────────────────────────────

class RecorderConfigView(SectionConfigView):
    def __init__(
        self,
        bot: Any,
        owner_id: int,
        module_slug: str,
        guild: discord.Guild,
        config: Any,
    ) -> None:
        super().__init__(
            bot,
            owner_id,
            module_slug,
            section=SECTION,
            title=TITLE,
            description=DESCRIPTION,
            defaults=DEFAULTS,
        )
        self.guild   = guild
        self._config = config
        self._build_buttons()

    def _build_buttons(self) -> None:
        self.clear_items()
        
        # Voltar
        back_btn = BackToModuleButton(self.module_slug)
        back_btn.style = discord.ButtonStyle.primary  # Botão azul/blurple como o do print
        back_btn.row = 0
        self.add_item(back_btn)

        # Configurar Canal, Configurar Cargos, Configurar Tempo, Resetar Configurações
        self.add_item(_ChannelConfigButton())
        self.add_item(_RolesConfigButton())
        self.add_item(_TimeConfigButton())
        self.add_item(_ResetConfigButton())

    async def refresh(self, interaction: discord.Interaction) -> None:
        self._config = self.bot.get_guild_config(self.guild.id)
        data  = _get_section(self._config)
        embed = build_recorder_embed(self.guild, self.bot, data)
        self._build_buttons()
        await interaction.followup.edit_message(message_id=interaction.message.id, embed=embed, view=self)  # type: ignore[union-attr]

    async def save_field(self, key: str, value: Any) -> None:
        cfg = self.bot.get_guild_config(self.guild.id)
        current = {**DEFAULTS, **cfg.get(SECTION, {})}
        current[key] = value
        self.bot.update_guild_config(self.guild.id, SECTION, current)


# ── Entry-points exigidos pelo menu central ────────────────

async def build_panel(
    guild: discord.Guild,
    bot: OrionBot,
    config: Any,
) -> tuple[discord.Embed, RecorderConfigView]:
    data  = _get_section(config)
    embed = build_recorder_embed(guild, bot, data)
    view  = RecorderConfigView(bot, guild.owner_id or 0, "utils", guild, config)
    return embed, view


class ConfigView(RecorderConfigView):
    """Alias exigido pelo menu central."""

    def __init__(self, bot: Any, owner_id: int, module_slug: str) -> None:
        super().__init__(
            bot,
            owner_id,
            module_slug,
            guild=None,  # type: ignore[arg-type]
            config=None,
        )
