from __future__ import annotations

import asyncio
import re
import time
from datetime import timedelta
from typing import Any

import discord
from discord.ext import commands

from bot.utils.panels import SectionConfigView, EditJsonButton, ToggleEnabledButton, ResetButton
from bot.exts.backend.menu import BackToModuleButton, HomeButton

# ---------------------------------------------------------------------------
# Registo
# ---------------------------------------------------------------------------

MENU_INFO = []

SECTION = "config_filtering_spam"
TITLE = "Filtro de Spam"
DESCRIPTION = (
    "Sistema modular de proteccao contra spam. Cada tipo possui configuracao "
    "independente com controle total sobre limites e punicoes."
)

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "active_submodule": "flood",
    "flood": {
        "enabled": True,
        "max_messages": 5,
        "interval": 5,
    },
    "mencao": {
        "enabled": True,
        "max_mentions": 5,
    },
    "texto_longo": {
        "enabled": True,
        "max_chars": 1000,
    },
    "call": {
        "enabled": True,
        "max_disconnects": 3,
        "interval": 10,
    },
    "webhook_flood": {
        "enabled": True,
        "max_messages": 10,
        "interval": 5,
    },
    "exempt_roles": [],
    "exempt_channels": [],
    "exempt_members": [],
    "log_channel_id": None,
    "punishment": "timeout",
    "timeout_duration": 300,
}

_SUB_NAMES: dict[str, str] = {
    "flood":         "Flood",
    "mencao":        "Mencao",
    "texto_longo":   "Texto Longo",
    "call":          "Call (Abuso de Voz)",
    "webhook_flood": "Webhook Flood",
}

_SUB_DESCRIPTIONS: dict[str, str] = {
    "flood":         "Bloqueia spam de mensagens em curto periodo.",
    "mencao":        "Bloqueia mensagens com pings excessivos.",
    "texto_longo":   "Bloqueia mensagens com texto excessivamente longo.",
    "call":          "Detecta abuso de desconexao em canais de voz.",
    "webhook_flood": "Bloqueia flood de mensagens enviadas por webhooks.",
}

_PUN_LABELS: dict[str, str] = {
    "delete":  "Apagar mensagem",
    "timeout": "Silenciar membro",
    "kick":    "Expulsar membro",
    "ban":     "Banir membro",
}

# Submodulos que nao geram uma mensagem associada a infracao.
# Para estes, a accao "delete" (apagar mensagem) nao se aplica.
_NO_MESSAGE_SUBMODULES: set[str] = {"call"}

# ---------------------------------------------------------------------------
# Config helpers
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
    new_view = ConfigView(view.bot, view.owner_id, view.module_slug, guild_id=interaction.guild_id)
    embed    = await build_panel(interaction.guild, view.bot, _fetch_config(view.bot, interaction.guild_id))
    await interaction.message.edit(embed=embed, view=new_view)


# ---------------------------------------------------------------------------
# Builder do embed principal
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot: Any, config: Any) -> discord.Embed:
    cfg        = _cfg(bot, guild.id)
    enabled    = cfg.get("enabled", False)
    active_sub = cfg.get("active_submodule", "flood")
    punishment = cfg.get("punishment", "timeout")
    sub_name   = _SUB_NAMES.get(active_sub, active_sub)
    pun_label  = _PUN_LABELS.get(punishment, punishment)
    n_roles    = len(cfg.get("exempt_roles", []))
    n_channels = len(cfg.get("exempt_channels", []))
    n_members  = len(cfg.get("exempt_members", []))

    log_channel_id = cfg.get("log_channel_id")
    log_ch         = guild.get_channel(log_channel_id) if log_channel_id else None
    log_text       = log_ch.mention if log_ch else "Nao configurado"

    embed = discord.Embed(title=TITLE, color=0xFFFFFF)

    embed.add_field(name="Status",          value="Ativado" if enabled else "Desativado", inline=True)
    embed.add_field(name="Submodulo activo", value=sub_name,                               inline=True)
    embed.add_field(name="Accao",           value=pun_label,                               inline=True)
    embed.add_field(name="Canal de logs",   value=log_text,                                inline=True)
    embed.add_field(name="Cargos imunes",   value=str(n_roles),                            inline=True)
    embed.add_field(name="Canais imunes",   value=str(n_channels),                         inline=True)
    embed.add_field(name="Membros imunes",  value=str(n_members),                          inline=True)
    embed.add_field(name="\u200b",          value="\u200b",                                inline=True)
    embed.add_field(name="\u200b",          value="\u200b",                                inline=True)

    # Detalhes do submodulo activo
    sub_cfg = cfg.get(active_sub, dict(DEFAULTS[active_sub]))
    if active_sub == "flood":
        detail = f"Limite: {sub_cfg.get('max_messages')} msgs em {sub_cfg.get('interval')}s"
    elif active_sub == "mencao":
        detail = f"Limite: {sub_cfg.get('max_mentions')} mencoes por mensagem"
    elif active_sub == "texto_longo":
        detail = f"Limite: {sub_cfg.get('max_chars')} caracteres por mensagem"
    elif active_sub == "call":
        detail = f"Limite: {sub_cfg.get('max_disconnects')} desconexoes em {sub_cfg.get('interval')}s"
    elif active_sub == "webhook_flood":
        detail = f"Limite: {sub_cfg.get('max_messages')} msgs em {sub_cfg.get('interval')}s"
    else:
        detail = "Sem dados"

    embed.add_field(
        name=f"Configuracao — {sub_name}",
        value=f"{detail}\n{_SUB_DESCRIPTIONS.get(active_sub, '')}",
        inline=False,
    )

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.set_footer(
        text=guild.name,
        icon_url=guild.icon.url if guild.icon else None,
    )
    return embed


# ---------------------------------------------------------------------------
# View principal
#
# Row 0: [ Ativar/Desativar ] [ Imunes ] [ Configurar ] [ Canal de Logs ]
# Row 1: [ Listar Configuracoes ] [ Accao ] [ Inicio ] [ Voltar ]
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

        back_btn: discord.ui.Button | None = None
        home_btn: discord.ui.Button | None = None
        for child in list(self.children):
            if isinstance(child, BackToModuleButton):
                back_btn = child
            elif isinstance(child, HomeButton):
                home_btn = child
            self.remove_item(child)

        cfg     = _cfg(bot, guild_id) if guild_id is not None else dict(DEFAULTS)
        enabled = cfg.get("enabled", False)

        # Row 0 — dropdown de submodulo + accoes principais
        self.add_item(SubmoduleSelect(cfg.get("active_submodule", "flood")))  # row=0

        # Row 1 — toggles e configuracao
        self.add_item(ToggleButton(enabled))    # row=1
        self.add_item(ImunesButton())           # row=1
        self.add_item(ConfigurarButton())       # row=1
        self.add_item(CanalLogsButton())        # row=1

        # Row 2 — listagem, accao e navegacao
        self.add_item(ListarConfigButton())     # row=2
        self.add_item(AccaoButton())            # row=2

        if home_btn is not None:
            home_btn.row = 2
            self.add_item(home_btn)
        if back_btn is not None:
            back_btn.row = 2
            self.add_item(back_btn)


# ---------------------------------------------------------------------------
# Row 0 — Dropdown submodulo
# ---------------------------------------------------------------------------

class SubmoduleSelect(discord.ui.Select):
    def __init__(self, active: str) -> None:
        options = [
            discord.SelectOption(label="Flood",               value="flood",         description="Mensagens rapidas no chat",               default=(active == "flood")),
            discord.SelectOption(label="Mencao",              value="mencao",        description="Pings em excesso",                        default=(active == "mencao")),
            discord.SelectOption(label="Texto Longo",         value="texto_longo",   description="Mensagens excessivamente grandes",         default=(active == "texto_longo")),
            discord.SelectOption(label="Call (Abuso de Voz)", value="call",          description="Desconexoes forcadas em excesso",          default=(active == "call")),
            discord.SelectOption(label="Webhook Flood",       value="webhook_flood", description="Mensagens rapidas de webhooks",            default=(active == "webhook_flood")),
        ]
        super().__init__(
            placeholder="Selecione o submodulo a configurar...",
            min_values=1, max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["active_submodule"] = self.values[0]
        _save(view.bot)
        await _refresh(interaction, view)


# ---------------------------------------------------------------------------
# Row 1 — Ativar / Desativar
# ---------------------------------------------------------------------------

class ToggleButton(discord.ui.Button):
    def __init__(self, enabled: bool) -> None:
        super().__init__(
            label="Desativar" if enabled else "Ativar",
            style=discord.ButtonStyle.success if enabled else discord.ButtonStyle.danger,
            row=1,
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


# ---------------------------------------------------------------------------
# Row 1 — Imunes
# ---------------------------------------------------------------------------

class ImunesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Imunes", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        embed = discord.Embed(
            title="Setar Imunes",
            description=(
                "Mencione ou envie o ID do cargo, canal ou membro que nao deve ser "
                "afectado pelo filtro de spam.\n\n"
                "Para remover, escreva `remover` seguido da mencao ou ID.\n\n"
                "**Exemplos:**\n"
                "`@Moderador` — adiciona o cargo\n"
                "`remover @Moderador` — remove o cargo\n"
                "`#geral` — adiciona o canal\n"
                "`remover 123456789012345678` — remove pelo ID\n\n"
                "Aguardo a sua mensagem..."
            ),
            color=0xFFFFFF,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await interaction.client.wait_for("message", timeout=60.0, check=check)
        except asyncio.TimeoutError:
            await interaction.followup.send(
                embed=discord.Embed(title="Tempo esgotado", description="Nenhuma resposta recebida. Tente novamente.", color=0xFFFFFF),
                ephemeral=True,
            )
            return

        content = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        removing = False
        if content.lower().startswith("remover "):
            removing = True
            content = content[8:].strip()

        parsed_id = _parse_id(content)
        if parsed_id is None:
            await interaction.followup.send(
                embed=discord.Embed(title="Erro", description="ID invalido. Use uma mencao ou um ID numerico.", color=0xFFFFFF),
                ephemeral=True,
            )
            return

        guild  = interaction.guild
        role   = guild.get_role(parsed_id)
        ch     = guild.get_channel(parsed_id)
        member = guild.get_member(parsed_id)

        if role:
            key, tipo_nome = "exempt_roles", f"cargo **{role.name}**"
        elif ch:
            key, tipo_nome = "exempt_channels", f"canal {ch.mention}"
        elif member:
            key, tipo_nome = "exempt_members", f"membro **{member.display_name}**"
        else:
            await interaction.followup.send(
                embed=discord.Embed(
                    title="Nao encontrado",
                    description=f"Nenhum cargo, canal ou membro com ID `{parsed_id}` encontrado.",
                    color=0xFFFFFF,
                ),
                ephemeral=True,
            )
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        lista: list[int] = list(cfg.get(key, []))

        if removing:
            if parsed_id in lista:
                lista.remove(parsed_id)
                msg_text = f"O {tipo_nome} foi removido das isencoes."
            else:
                msg_text = f"O {tipo_nome} nao estava na lista."
        else:
            if parsed_id not in lista:
                lista.append(parsed_id)
                msg_text = f"O {tipo_nome} foi adicionado como isento."
            else:
                msg_text = f"O {tipo_nome} ja esta na lista."

        cfg[key] = lista
        _save(view.bot)

        await interaction.followup.send(
            embed=discord.Embed(title="Imunes actualizados", description=msg_text, color=0xFFFFFF),
            ephemeral=True,
        )
        try:
            await _refresh(interaction, view)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Row 1 — Configurar submodulo activo
# ---------------------------------------------------------------------------

class ConfigurarButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar", style=discord.ButtonStyle.primary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        cfg        = _cfg(view.bot, interaction.guild_id)
        active_sub = cfg.get("active_submodule", "flood")
        sub_name   = _SUB_NAMES.get(active_sub, active_sub)

        prompts: dict[str, str] = {
            "flood":         (
                "Envie o limite de mensagens e o intervalo em segundos.\n"
                "**Formato:** `5 5` (5 mensagens em 5 segundos)\n"
                "Ou escreva `resetar` para repor o padrao."
            ),
            "mencao":        (
                "Envie o numero maximo de mencoes permitidas por mensagem.\n"
                "**Exemplo:** `5`\n"
                "Ou escreva `resetar` para repor o padrao."
            ),
            "texto_longo":   (
                "Envie o numero maximo de caracteres permitidos por mensagem.\n"
                "**Exemplo:** `1000`\n"
                "Ou escreva `resetar` para repor o padrao."
            ),
            "call":          (
                "Envie o limite de desconexoes e o intervalo em segundos.\n"
                "**Formato:** `3 10` (3 desconexoes em 10 segundos)\n"
                "Ou escreva `resetar` para repor o padrao."
            ),
            "webhook_flood": (
                "Envie o limite de mensagens e o intervalo em segundos.\n"
                "**Formato:** `10 5` (10 mensagens em 5 segundos)\n"
                "Ou escreva `resetar` para repor o padrao."
            ),
        }

        embed = discord.Embed(
            title=f"Configurar — {sub_name}",
            description=prompts.get(active_sub, "Submodulo desconhecido."),
            color=0xFFFFFF,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await interaction.client.wait_for("message", timeout=60.0, check=check)
        except asyncio.TimeoutError:
            await interaction.followup.send(
                embed=discord.Embed(title="Tempo esgotado", description="Nenhuma resposta recebida. Tente novamente.", color=0xFFFFFF),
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
            cfg[active_sub] = dict(DEFAULTS[active_sub])
            _save(view.bot)
            await interaction.followup.send(
                embed=discord.Embed(
                    title="Reposto",
                    description=f"O submodulo `{sub_name}` foi reposto para os valores padrao.",
                    color=0xFFFFFF,
                ),
                ephemeral=True,
            )
            try:
                await _refresh(interaction, view)
            except Exception:
                pass
            return

        success   = False
        error_msg = ""

        if active_sub in ("flood", "webhook_flood"):
            parts = val.split()
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                v1, v2 = int(parts[0]), int(parts[1])
                if v1 > 0 and v2 > 0:
                    cfg[active_sub]["max_messages"] = v1
                    cfg[active_sub]["interval"]     = v2
                    success = True
                else:
                    error_msg = "Os valores devem ser maiores que 0."
            else:
                error_msg = "Formato invalido. Use dois numeros separados por espaco. Exemplo: `5 5`"

        elif active_sub == "call":
            parts = val.split()
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                v1, v2 = int(parts[0]), int(parts[1])
                if v1 > 0 and v2 > 0:
                    cfg["call"]["max_disconnects"] = v1
                    cfg["call"]["interval"]        = v2
                    success = True
                else:
                    error_msg = "Os valores devem ser maiores que 0."
            else:
                error_msg = "Formato invalido. Use dois numeros separados por espaco. Exemplo: `3 10`"

        elif active_sub == "mencao":
            if val.isdigit() and int(val) > 0:
                cfg["mencao"]["max_mentions"] = int(val)
                success = True
            else:
                error_msg = "Envie um numero inteiro maior que 0."

        elif active_sub == "texto_longo":
            if val.isdigit() and int(val) > 0:
                cfg["texto_longo"]["max_chars"] = int(val)
                success = True
            else:
                error_msg = "Envie um numero inteiro maior que 0."

        if success:
            _save(view.bot)
            await interaction.followup.send(
                embed=discord.Embed(
                    title="Configuracao actualizada",
                    description=f"O submodulo `{sub_name}` foi actualizado com sucesso.",
                    color=0xFFFFFF,
                ),
                ephemeral=True,
            )
            try:
                await _refresh(interaction, view)
            except Exception:
                pass
        else:
            await interaction.followup.send(
                embed=discord.Embed(title="Valor invalido", description=error_msg, color=0xFFFFFF),
                ephemeral=True,
            )


# ---------------------------------------------------------------------------
# Row 1 — Canal de Logs
# ---------------------------------------------------------------------------

class CanalLogsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Canal de Logs", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        embed = discord.Embed(
            title="Canal de Logs",
            description=(
                "Mencione o canal onde serao registados os logs do anti-spam "
                "ou envie o seu ID.\n\n"
                "**Exemplo:** `#mod-logs` ou `123456789012345678`\n\n"
                "Aguardo a sua mensagem..."
            ),
            color=0xFFFFFF,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

        try:
            msg = await interaction.client.wait_for("message", timeout=60.0, check=check)
        except asyncio.TimeoutError:
            await interaction.followup.send(
                embed=discord.Embed(title="Tempo esgotado", description="Nenhuma resposta recebida. Tente novamente.", color=0xFFFFFF),
                ephemeral=True,
            )
            return

        parsed_id = _parse_id(msg.content)
        try:
            await msg.delete()
        except Exception:
            pass

        if parsed_id is None:
            await interaction.followup.send(
                embed=discord.Embed(title="Erro", description="Canal invalido. Use uma mencao ou um ID numerico.", color=0xFFFFFF),
                ephemeral=True,
            )
            return

        channel = interaction.guild.get_channel(parsed_id)
        if channel is None:
            await interaction.followup.send(
                embed=discord.Embed(title="Erro", description=f"Canal com ID `{parsed_id}` nao encontrado neste servidor.", color=0xFFFFFF),
                ephemeral=True,
            )
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["log_channel_id"] = parsed_id
        _save(view.bot)

        await interaction.followup.send(
            embed=discord.Embed(
                title="Canal de Logs Definido",
                description=f"O canal de logs foi definido para {channel.mention}.",
                color=0xFFFFFF,
            ),
            ephemeral=True,
        )
        try:
            await _refresh(interaction, view)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Row 2 — Listar Configuracoes
# ---------------------------------------------------------------------------

class ListarConfigButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Listar Configuracoes", style=discord.ButtonStyle.secondary, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)

        cfg   = _cfg(view.bot, interaction.guild_id)
        guild = interaction.guild

        active_sub = cfg.get("active_submodule", "flood")
        geral_status = "Ativado" if cfg.get("enabled", False) else "Desativado"
        pun_label = _PUN_LABELS.get(cfg.get("punishment", "timeout"), cfg.get("punishment", "timeout"))

        embed = discord.Embed(
            title="Configuracoes Actuais — Anti-Spam",
            description=(
                f"**Estado geral:** {geral_status}\n"
                f"**Submodulo activo:** {_SUB_NAMES.get(active_sub, active_sub)}\n"
                f"**Accao ao detectar spam:** {pun_label}"
            ),
            color=0xFFFFFF,
        )

        # Linha de separacao visual entre o resumo geral e o detalhe por submodulo
        embed.add_field(name="\u200b", value="**Submodulos**", inline=False)

        for sub_key, sub_label in _SUB_NAMES.items():
            sub_cfg   = cfg.get(sub_key, DEFAULTS[sub_key])
            is_active = sub_cfg.get("enabled", True)
            is_current = sub_key == active_sub

            if sub_key == "flood":
                detail = f"{sub_cfg.get('max_messages')} msgs / {sub_cfg.get('interval')}s"
            elif sub_key == "mencao":
                detail = f"{sub_cfg.get('max_mentions')} mencoes / msg"
            elif sub_key == "texto_longo":
                detail = f"{sub_cfg.get('max_chars')} caracteres / msg"
            elif sub_key == "call":
                detail = f"{sub_cfg.get('max_disconnects')} desc. / {sub_cfg.get('interval')}s"
            elif sub_key == "webhook_flood":
                detail = f"{sub_cfg.get('max_messages')} msgs / {sub_cfg.get('interval')}s"
            else:
                detail = "-"

            label = sub_label + (" (activo)" if is_current else "")
            status_text = "Ligado" if is_active else "Desligado"

            embed.add_field(
                name=label,
                value=f"Estado: {status_text}\nLimite: {detail}",
                inline=True,
            )

        # Preenchimento para alinhar a grelha quando o numero de submodulos nao e multiplo de 3
        resto = len(_SUB_NAMES) % 3
        if resto != 0:
            for _ in range(3 - resto):
                embed.add_field(name="\u200b", value="\u200b", inline=True)

        embed.add_field(name="\u200b", value="**Isencoes e Logs**", inline=False)

        roles  = cfg.get("exempt_roles", [])
        chans  = cfg.get("exempt_channels", [])
        mems   = cfg.get("exempt_members", [])
        log_id = cfg.get("log_channel_id")

        roles_str = ", ".join([(guild.get_role(r).name if guild.get_role(r) else f"ID {r}") for r in roles]) if roles else "Nenhum"
        chans_str = ", ".join([(guild.get_channel(c).mention if guild.get_channel(c) else f"ID {c}") for c in chans]) if chans else "Nenhum"
        mems_str  = ", ".join([(guild.get_member(m).display_name if guild.get_member(m) else f"ID {m}") for m in mems]) if mems else "Nenhum"
        log_str   = f"<#{log_id}>" if log_id and guild.get_channel(log_id) else "Nao configurado"

        embed.add_field(name="Cargos imunes",  value=roles_str, inline=False)
        embed.add_field(name="Canais imunes",  value=chans_str, inline=False)
        embed.add_field(name="Membros imunes", value=mems_str,  inline=False)
        embed.add_field(name="Canal de logs",  value=log_str,   inline=False)

        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)
        embed.set_footer(text=f"{guild.name} — Anti-Spam")

        await interaction.followup.send(embed=embed, ephemeral=True)


# ---------------------------------------------------------------------------
# Row 2 — Accao (dropdown)
# ---------------------------------------------------------------------------

class AccaoButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Accao", style=discord.ButtonStyle.primary, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        cfg     = _cfg(view.bot, interaction.guild_id)
        current = cfg.get("punishment", "timeout")

        embed = discord.Embed(
            title="Selecionar Accao",
            description=(
                "Escolha a accao que o bot deve executar ao detectar spam. "
                "Esta accao aplica-se a todos os submodulos.\n\n"
                "Nota: como o submodulo **Call (Abuso de Voz)** nao gera uma mensagem, "
                "se a accao escolhida for **Apagar mensagem**, nesse caso especifico o bot "
                "aplica **Silenciar membro** automaticamente."
            ),
            color=0xFFFFFF,
        )
        await interaction.response.send_message(
            embed=embed,
            view=AccaoSelectView(view.bot, view.owner_id, view.module_slug, interaction.guild_id, current),
            ephemeral=True,
        )


class AccaoSelectView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild_id: int, current: str) -> None:
        super().__init__(timeout=60)
        self.bot         = bot
        self.owner_id    = owner_id
        self.module_slug = module_slug
        self.guild_id    = guild_id
        self.add_item(AccaoSelect(current))


class AccaoSelect(discord.ui.Select):
    """
    A accao e uma configuracao global, aplicada a todos os submodulos
    (Flood, Mencao, Texto Longo, Webhook Flood e Call). Por isso as 4
    opcoes ficam sempre disponiveis aqui, independente do submodulo que
    estiver activo no momento no painel principal.

    A unica excepcao e em tempo de execucao: quando a infracao vem do
    submodulo Call (que nao tem mensagem associada) e a accao configurada
    e "Apagar mensagem", o listener aplica timeout automaticamente como
    salvaguarda (ver _execute_punishment).
    """

    def __init__(self, current: str) -> None:
        all_options = [
            ("delete",  "Apagar mensagem",  "Remove a mensagem sem punir o membro."),
            ("timeout", "Silenciar membro", "Silencia temporariamente o membro."),
            ("kick",    "Expulsar membro",  "Expulsa o membro do servidor."),
            ("ban",     "Banir membro",     "Bane o membro permanentemente."),
        ]

        options = [
            discord.SelectOption(label=label, value=value, description=desc, default=(current == value))
            for value, label, desc in all_options
        ]

        super().__init__(
            placeholder="Selecione a accao...",
            min_values=1, max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: AccaoSelectView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)

        cfg = _cfg(view.bot, view.guild_id)
        cfg["punishment"] = self.values[0]
        _save(view.bot)

        await interaction.followup.send(
            embed=discord.Embed(
                title="Accao Actualizada",
                description=f"A accao foi definida para **{_PUN_LABELS.get(self.values[0], self.values[0])}**.",
                color=0xFFFFFF,
            ),
            ephemeral=True,
        )

        try:
            parent_view = ConfigView(view.bot, view.owner_id, view.module_slug, guild_id=view.guild_id)
            panel_embed = await build_panel(interaction.guild, view.bot, _fetch_config(view.bot, view.guild_id))
            await interaction.message.edit(embed=panel_embed, view=parent_view)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Listener — proteccao anti-spam real
# Sem bypass automatico para admins: apenas imunes configurados sao ignorados.
# Todas as accoes disparadas em paralelo para maxima velocidade.
# ---------------------------------------------------------------------------

class AntiSpamListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.flood_cache:            dict[tuple[int, int], list[float]] = {}
        self.webhook_cache:          dict[tuple[int, int], list[float]] = {}
        self.voice_disconnect_cache: dict[tuple[int, int], list[float]] = {}

    async def _execute_punishment(
        self,
        guild: discord.Guild,
        member: discord.Member,
        reason_type: str,
        reason_detail: str,
        message: discord.Message | None = None,
    ) -> None:
        cfg              = _cfg(self.bot, guild.id)
        punishment       = cfg.get("punishment", "timeout")
        timeout_duration = cfg.get("timeout_duration", 300)

        # Apagar mensagem imediatamente (sempre, independente da punicao, se existir mensagem)
        if message:
            asyncio.ensure_future(self._delete_msg(message))

        # Se a accao configurada for "delete" mas nao houver mensagem associada
        # (ex: infracao vinda do submodulo Call), nao ha nada para apagar nem
        # para avisar. Aplica-se timeout como salvaguarda, ja que esta situacao
        # so deveria ocorrer em configuracoes legadas (o painel agora impede
        # seleccionar "delete" para submodulos sem mensagem).
        if punishment == "delete" and message is None:
            punishment = "timeout"

        # Aplicar punicao adicional em paralelo
        if punishment == "delete":
            if message:
                asyncio.ensure_future(self._warn(message.channel, member, reason_type))

        elif punishment == "timeout":
            asyncio.ensure_future(self._timeout(guild, member, timeout_duration, reason_type, reason_detail, message))

        elif punishment == "kick":
            asyncio.ensure_future(self._kick(guild, member, reason_type, reason_detail, message))

        elif punishment == "ban":
            asyncio.ensure_future(self._ban(guild, member, reason_type, reason_detail, message))

        # Log em paralelo
        log_channel_id = cfg.get("log_channel_id")
        if log_channel_id:
            asyncio.ensure_future(
                self._send_log(guild, member, reason_type, reason_detail, punishment, message, log_channel_id)
            )

    @staticmethod
    async def _delete_msg(message: discord.Message) -> None:
        try:
            await message.delete()
        except (discord.Forbidden, discord.NotFound):
            pass

    @staticmethod
    async def _warn(channel: discord.abc.Messageable, member: discord.Member, reason_type: str) -> None:
        try:
            embed = discord.Embed(
                description=f"{member.mention}, a tua mensagem foi removida por **{reason_type}**.",
                color=0xFFFFFF,
            )
            await channel.send(embed=embed, delete_after=2)
        except discord.Forbidden:
            pass

    @staticmethod
    async def _timeout(
        guild: discord.Guild,
        member: discord.Member,
        duration: int,
        reason_type: str,
        reason_detail: str,
        message: discord.Message | None,
    ) -> None:
        try:
            warn_embed = discord.Embed(
                description=f"{member.mention} foi silenciado por {duration}s por **{reason_type}**.",
                color=0xFFFFFF,
            )
            await asyncio.gather(
                member.timeout(timedelta(seconds=duration), reason=f"Anti-Spam: {reason_type} — {reason_detail}"),
                *(
                    [message.channel.send(embed=warn_embed, delete_after=2)]
                    if message else []
                ),
            )
        except (discord.Forbidden, discord.HTTPException):
            pass

    @staticmethod
    async def _kick(
        guild: discord.Guild,
        member: discord.Member,
        reason_type: str,
        reason_detail: str,
        message: discord.Message | None,
    ) -> None:
        try:
            warn_embed = discord.Embed(
                description=f"{member.mention} foi expulso do servidor por **{reason_type}**.",
                color=0xFFFFFF,
            )
            await asyncio.gather(
                member.kick(reason=f"Anti-Spam: {reason_type} — {reason_detail}"),
                *(
                    [message.channel.send(embed=warn_embed, delete_after=2)]
                    if message else []
                ),
            )
        except (discord.Forbidden, discord.HTTPException):
            pass

    @staticmethod
    async def _ban(
        guild: discord.Guild,
        member: discord.Member,
        reason_type: str,
        reason_detail: str,
        message: discord.Message | None,
    ) -> None:
        try:
            warn_embed = discord.Embed(
                description=f"{member.mention} foi banido do servidor por **{reason_type}**.",
                color=0xFFFFFF,
            )
            await asyncio.gather(
                member.ban(reason=f"Anti-Spam: {reason_type} — {reason_detail}", delete_message_days=1),
                *(
                    [message.channel.send(embed=warn_embed, delete_after=2)]
                    if message else []
                ),
            )
        except (discord.Forbidden, discord.HTTPException):
            pass

    @staticmethod
    async def _send_log(
        guild: discord.Guild,
        member: discord.Member,
        reason_type: str,
        reason_detail: str,
        punishment: str,
        message: discord.Message | None,
        log_channel_id: int,
    ) -> None:
        log_ch = guild.get_channel(log_channel_id)
        if not log_ch or not isinstance(log_ch, discord.TextChannel):
            return

        embed = discord.Embed(
            title="Anti-Spam — Violacao Detectada",
            color=0xFFFFFF,
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Membro",   value=f"{member} ({member.id})",                        inline=True)
        embed.add_field(name="Infracao", value=reason_type,                                       inline=True)
        embed.add_field(name="Detalhe",  value=reason_detail,                                     inline=True)
        embed.add_field(name="Accao",    value=_PUN_LABELS.get(punishment, punishment),            inline=True)
        if message:
            embed.add_field(name="Canal",    value=message.channel.mention,                       inline=True)
            embed.add_field(name="Conteudo", value=message.content[:500] or "(vazio)",            inline=False)
        if guild.me and guild.me.display_avatar:
            embed.set_thumbnail(url=guild.me.display_avatar.url)
        embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else None)

        try:
            await log_ch.send(embed=embed)
        except discord.Forbidden:
            pass

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None:
            return

        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return

        # Webhook Flood — tratado separadamente antes de verificar o autor
        if message.webhook_id is not None:
            webhook_cfg = cfg.get("webhook_flood", DEFAULTS["webhook_flood"])
            if webhook_cfg.get("enabled", True):
                now         = time.time()
                max_msgs    = webhook_cfg.get("max_messages", 10)
                interval    = webhook_cfg.get("interval", 5)
                webhook_key = (message.guild.id, message.webhook_id)
                timestamps  = self.webhook_cache.setdefault(webhook_key, [])
                timestamps.append(now)
                timestamps[:] = [t for t in timestamps if now - t <= interval]

                if len(timestamps) > max_msgs:
                    asyncio.ensure_future(self._delete_msg(message))
                    try:
                        webhook = await self.bot.fetch_webhook(message.webhook_id)
                        asyncio.ensure_future(webhook.delete(reason="Webhook Flood detectado pelo Anti-Spam"))
                    except Exception:
                        pass

                    log_channel_id = cfg.get("log_channel_id")
                    if log_channel_id:
                        log_ch = message.guild.get_channel(log_channel_id)
                        if log_ch and isinstance(log_ch, discord.TextChannel):
                            embed = discord.Embed(
                                title="Anti-Spam — Webhook Eliminado",
                                description=(
                                    f"Webhook ID `{message.webhook_id}` eliminado por exceder o limite "
                                    f"({len(timestamps)} mensagens em {interval}s)."
                                ),
                                color=0xFFFFFF,
                                timestamp=discord.utils.utcnow(),
                            )
                            asyncio.ensure_future(log_ch.send(embed=embed))
            return

        if message.author.bot:
            return

        member = message.author
        if not isinstance(member, discord.Member):
            return

        # Apenas imunes configurados manualmente sao ignorados
        if {role.id for role in member.roles} & set(cfg.get("exempt_roles", [])):
            return
        if message.channel.id in cfg.get("exempt_channels", []):
            return
        if member.id in cfg.get("exempt_members", []):
            return

        now = time.time()

        # Flood
        flood_cfg = cfg.get("flood", DEFAULTS["flood"])
        if flood_cfg.get("enabled", True):
            max_msgs   = flood_cfg.get("max_messages", 5)
            interval   = flood_cfg.get("interval", 5)
            user_key   = (message.guild.id, member.id)
            timestamps = self.flood_cache.setdefault(user_key, [])
            timestamps.append(now)
            timestamps[:] = [t for t in timestamps if now - t <= interval]

            if len(timestamps) > max_msgs:
                await self._execute_punishment(
                    message.guild, member,
                    "Flood", f"{len(timestamps)} mensagens em {interval}s",
                    message,
                )
                return

        # Texto Longo
        texto_cfg = cfg.get("texto_longo", DEFAULTS["texto_longo"])
        if texto_cfg.get("enabled", True):
            max_chars = texto_cfg.get("max_chars", 1000)
            if len(message.content) > max_chars:
                await self._execute_punishment(
                    message.guild, member,
                    "Texto Longo", f"{len(message.content)} caracteres (limite: {max_chars})",
                    message,
                )
                return

        # Mencoes excessivas
        mencao_cfg = cfg.get("mencao", DEFAULTS["mencao"])
        if mencao_cfg.get("enabled", True):
            max_mentions = mencao_cfg.get("max_mentions", 5)
            num_mentions = len(message.mentions) + len(message.role_mentions)
            if num_mentions > max_mentions:
                await self._execute_punishment(
                    message.guild, member,
                    "Mencoes Excessivas", f"{num_mentions} mencoes (limite: {max_mentions})",
                    message,
                )
                return

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        # Apenas interessa quando alguem e desconectado (sai sem entrar noutro canal)
        if before.channel is None or after.channel is not None:
            return

        guild = member.guild
        cfg   = _cfg(self.bot, guild.id)
        if not cfg.get("enabled", False):
            return

        call_cfg = cfg.get("call", DEFAULTS["call"])
        if not call_cfg.get("enabled", True):
            return

        try:
            async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.member_disconnect):
                if entry.target.id != member.id:
                    continue
                if (discord.utils.utcnow() - entry.created_at).total_seconds() > 5:
                    continue

                moderator = entry.user

                # Bot nao pune a si proprio
                if moderator.id == self.bot.user.id or moderator.bot:
                    continue

                # Imunes
                if {role.id for role in moderator.roles} & set(cfg.get("exempt_roles", [])):
                    continue
                if moderator.id in cfg.get("exempt_members", []):
                    continue

                now             = time.time()
                max_disconnects = call_cfg.get("max_disconnects", 3)
                interval        = call_cfg.get("interval", 10)
                user_key        = (guild.id, moderator.id)
                timestamps      = self.voice_disconnect_cache.setdefault(user_key, [])
                timestamps.append(now)
                timestamps[:] = [t for t in timestamps if now - t <= interval]

                if len(timestamps) > max_disconnects:
                    mod_member = guild.get_member(moderator.id)
                    if mod_member:
                        await self._execute_punishment(
                            guild, mod_member,
                            "Abuso de Desconexao em Call",
                            f"{len(timestamps)} desconexoes em {interval}s",
                            None,
                        )
                break
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(AntiSpamListener(bot))