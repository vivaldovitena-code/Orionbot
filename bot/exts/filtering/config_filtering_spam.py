from __future__ import annotations

import asyncio
import re
import time
from datetime import timedelta
from typing import Any

import discord
from discord.ext import commands

from bot.utils.panels import SectionConfigView, build_section_panel
from bot.exts.backend.menu import BackToModuleButton, HomeButton

# ---------------------------------------------------------------------------
# Registo no menu de filtragem
# ---------------------------------------------------------------------------

MENU_INFO = []

SECTION = "config_filtering_spam"
TITLE = "Filtro de Spam"
DESCRIPTION = (
    "Sistema modular inteligente de protecao. Cada tipo de spam possui a sua "
    "propria configuracao independente, permitindo controle total sobre o comportamento do sistema."
)

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "active_submodule": "flood",

    # Submodulos independentes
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

    # Configuracoes globais
    "exempt_roles": [],
    "exempt_channels": [],
    "log_channel_id": None,
    "punishment": "delete",
    "timeout_duration": 300,

    # Compatibilidade
    "max_messages_per_interval": 5,
    "interval_seconds": 5,
    "max_repeated_chars": 10,
    "block_caps": True,
    "caps_threshold": 70,
    "block_repeated_messages": True,
    "punishment_duration": 300,
}

# ---------------------------------------------------------------------------
# Mapeamentos de display
# ---------------------------------------------------------------------------

_SUB_NAMES: dict[str, str] = {
    "flood":         "Flood",
    "mencao":        "Mencao",
    "texto_longo":   "Texto Longo",
    "call":          "Call (Abuso de Voz)",
    "webhook_flood": "Webhook Flood",
}

_SUB_DESCRIPTIONS: dict[str, str] = {
    "flood": (
        "Bloqueia spam de mensagens em curto periodo. Use Configurar "
        "para definir o limite (mensagens/tempo) e Acao para definir o que acontecera ao detectar."
    ),
    "mencao": (
        "Bloqueia mensagens com pings excessivos. Use Configurar para definir "
        "o limite de mencoes permitidas por mensagem e Acao para a punicao aplicada."
    ),
    "texto_longo": (
        "Bloqueia mensagens com texto excessivamente longo. Use Configurar para "
        "definir o limite maximo de caracteres permitido por mensagem."
    ),
    "call": (
        "Detecta abuso de desconexao em canais de voz. Use Configurar para definir "
        "o limite de desconexoes forcadas permitidas num intervalo de tempo."
    ),
    "webhook_flood": (
        "Bloqueia flood de mensagens enviadas por webhooks e elimina automaticamente "
        "o webhook infrator. Use Configurar para definir o limite de mensagens por intervalo."
    ),
}

_PUN_LABELS: dict[str, str] = {
    "delete":  "apagar",
    "timeout": "mutar",
    "kick":    "expulsar",
    "ban":     "banir",
}

_PUN_FULL_LABELS: dict[str, str] = {
    "delete":  "Apagar Mensagem",
    "timeout": "Silenciar (Timeout)",
    "kick":    "Expulsar Membro",
    "ban":     "Banir Membro",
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
# Builder do embed
#
# Estrutura fiel ao layout da imagem de referencia:
#
#   Configurando: **{SubName}**
#   Use o menu abaixo para trocar de sistema.
#
#   Informacoes
#     Status:  `Ativado / Desativado`
#     Logs:    #canal  ou  `Nao definido.`
#
#   • {SubName}
#     Valor / Limite:  `X`
#     Tempo:           `Y segundo(s)`     (quando aplicavel)
#     Acao:            `punicao`
#     Ignorar Cargos:  `n`
#     Ignorar Canais:  `n`
#
#   Observacoes
#     Descricao do que o submodulo faz.
#
#   [Footer: icone + nome do servidor]
#   [Thumbnail: avatar do bot]
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "ConfigView"]:
    cfg        = _cfg(bot, guild.id)
    enabled    = cfg.get("enabled", False)
    active_sub = cfg.get("active_submodule", "flood")
    punishment = cfg.get("punishment", "delete")
    sub_name   = _SUB_NAMES.get(active_sub, active_sub)
    pun_label  = _PUN_LABELS.get(punishment, punishment)
    n_roles    = len(cfg.get("exempt_roles", []))
    n_channels = len(cfg.get("exempt_channels", []))

    log_channel_id = cfg.get("log_channel_id")
    log_ch         = guild.get_channel(log_channel_id) if log_channel_id else None
    log_text       = log_ch.mention if log_ch else "`Nao definido.`"

    # ------------------------------------------------------------------
    embed = discord.Embed(
        title=TITLE,
        description=(
            f"Configurando: **{sub_name}**\n"
            "Use o menu abaixo para trocar de sistema."
        ),
        color=0x2ECC71 if enabled else 0xE74C3C,
    )

    # Campo: Informacoes
    embed.add_field(
        name="Informacoes",
        value=(
            f"Status:  `{'Ativado' if enabled else 'Desativado'}`\n"
            f"Logs:  {log_text}"
        ),
        inline=False,
    )

    # Campo: submodulo activo com valores configurados
    sub_cfg      = cfg.get(active_sub, dict(DEFAULTS[active_sub]))
    detail_lines: list[str] = []

    if active_sub == "flood":
        detail_lines = [
            f"Valor:  `{sub_cfg.get('max_messages')} mensagem(ns)`",
            f"Tempo:  `{sub_cfg.get('interval')} segundo(s)`",
            f"Acao:  `{pun_label}`",
            f"Ignorar Cargos:  `{n_roles}`",
            f"Ignorar Canais:  `{n_channels}`",
        ]
    elif active_sub == "mencao":
        detail_lines = [
            f"Limite:  `{sub_cfg.get('max_mentions')} mencao(oes)`",
            f"Acao:  `{pun_label}`",
            f"Ignorar Cargos:  `{n_roles}`",
            f"Ignorar Canais:  `{n_channels}`",
        ]
    elif active_sub == "texto_longo":
        detail_lines = [
            f"Limite:  `{sub_cfg.get('max_chars')} caracter(es)`",
            f"Acao:  `{pun_label}`",
            f"Ignorar Cargos:  `{n_roles}`",
            f"Ignorar Canais:  `{n_channels}`",
        ]
    elif active_sub == "call":
        detail_lines = [
            f"Limite:  `{sub_cfg.get('max_disconnects')} desconexao(oes)`",
            f"Intervalo:  `{sub_cfg.get('interval')} segundo(s)`",
            f"Acao:  `{pun_label}`",
            f"Ignorar Cargos:  `{n_roles}`",
            f"Ignorar Canais:  `{n_channels}`",
        ]
    elif active_sub == "webhook_flood":
        detail_lines = [
            f"Valor:  `{sub_cfg.get('max_messages')} mensagem(ns)`",
            f"Tempo:  `{sub_cfg.get('interval')} segundo(s)`",
            f"Ignorar Canais:  `{n_channels}`",
        ]

    embed.add_field(
        name=f"\u2022 {sub_name}",
        value="\n".join(detail_lines),
        inline=False,
    )

    # Campo: Observacoes
    embed.add_field(
        name="Observacoes",
        value=_SUB_DESCRIPTIONS.get(active_sub, ""),
        inline=False,
    )

    # Thumbnail (avatar do bot) e footer (servidor)
    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.set_footer(
        text=guild.name,
        icon_url=guild.icon.url if guild.icon else None,
    )

    view = ConfigView(bot, owner_id or 0, "filtering", guild_id=guild.id)
    return embed, view


# ---------------------------------------------------------------------------
# View principal
#
# Layout dos componentes:
#
#  row 0 | [Dropdown: escolha de submodulo]                              (5/5)
#  row 1 | [Voltar] [Desativar/Ativar] [Listar Configs] [Definir Logs] [Resetar]  (5/5)
#  row 2 | [Configurar] [Acao] [Ignorar Cargos] [Ignorar Canais]        (4/5)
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

        # Recolhe e remove todos os filhos herdados;
        # guarda o BackToModuleButton para reutilizar
        back_btn: discord.ui.Item | None = None
        for child in list(self.children):
            self.remove_item(child)
            if isinstance(child, BackToModuleButton):
                back_btn = child

        cfg        = _cfg(bot, guild_id) if guild_id is not None else dict(DEFAULTS)
        active_sub = cfg.get("active_submodule", "flood")
        enabled    = cfg.get("enabled", False)

        # row 0 — dropdown de seleccao de submodulo
        self.add_item(SubmoduleSelect(active_sub))

        # row 1 — accoes principais (5 botoes, 5/5)
        if back_btn is not None:
            back_btn.row = 1
            self.add_item(back_btn)
        else:
            btn = BackToModuleButton(module_slug)
            btn.row = 1
            self.add_item(btn)

        self.add_item(ToggleGeneralButton(enabled))
        self.add_item(ListConfigButton())
        self.add_item(LogsButton())
        self.add_item(ResetAllButton())

        # row 2 — configuracao e isencoes (4 botoes, 4/5)
        self.add_item(ConfigureSubmoduleButton())
        self.add_item(SelectPunishmentButton())
        self.add_item(ExemptRolesButton())
        self.add_item(ExemptChannelsButton())


# ---------------------------------------------------------------------------
# row 0 — Dropdown: seleccao de submodulo
# ---------------------------------------------------------------------------

class SubmoduleSelect(discord.ui.Select):
    def __init__(self, active: str) -> None:
        options = [
            discord.SelectOption(label="Flood",               value="flood",         description="Mensagens rapidas no chat",                default=(active == "flood")),
            discord.SelectOption(label="Mencao",              value="mencao",        description="Pings em excesso",                         default=(active == "mencao")),
            discord.SelectOption(label="Texto Longo",         value="texto_longo",   description="Mensagens excessivamente grandes",          default=(active == "texto_longo")),
            discord.SelectOption(label="Call (Abuso de Voz)", value="call",          description="Desconexoes forcadas em excesso",           default=(active == "call")),
            discord.SelectOption(label="Webhook Flood",       value="webhook_flood", description="Mensagens rapidas de webhooks",             default=(active == "webhook_flood")),
        ]
        super().__init__(
            placeholder="Escolha uma categoria para configurar...",
            min_values=1,
            max_values=1,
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
# row 1 — Botao: Ativar / Desativar modulo
# ---------------------------------------------------------------------------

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
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(view.bot)
        await _refresh(interaction, view)


# ---------------------------------------------------------------------------
# row 1 — Botao: Listar configuracoes actuais
# ---------------------------------------------------------------------------

class ListConfigButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Listar Configs", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        cfg   = _cfg(view.bot, interaction.guild_id)
        guild = interaction.guild

        embed = discord.Embed(title="Regras Actuais do Anti-Spam", color=0x3498DB)

        for sub_key, sub_label in _SUB_NAMES.items():
            sub_cfg   = cfg.get(sub_key, DEFAULTS[sub_key])
            is_active = sub_cfg.get("enabled", True)

            if sub_key == "flood":
                desc = f"Permite `{sub_cfg.get('max_messages')}` msgs em `{sub_cfg.get('interval')}`s"
            elif sub_key == "mencao":
                desc = f"Limite de `{sub_cfg.get('max_mentions')}` pings por mensagem"
            elif sub_key == "texto_longo":
                desc = f"Limite de `{sub_cfg.get('max_chars')}` caracteres por mensagem"
            elif sub_key == "call":
                desc = f"Detecta `{sub_cfg.get('max_disconnects')}` desc. em `{sub_cfg.get('interval')}`s"
            elif sub_key == "webhook_flood":
                desc = f"Permite `{sub_cfg.get('max_messages')}` msgs em `{sub_cfg.get('interval')}`s"
            else:
                desc = ""

            embed.add_field(
                name=sub_label,
                value=f"Status: `{'Ativo' if is_active else 'Inativo'}`\nConfig: {desc}",
                inline=False,
            )

        roles  = cfg.get("exempt_roles", [])
        chans  = cfg.get("exempt_channels", [])
        log_id = cfg.get("log_channel_id")

        roles_str = ", ".join([(guild.get_role(r).name if guild.get_role(r) else str(r)) for r in roles]) if roles else "Nenhum"
        chans_str = ", ".join([(guild.get_channel(c).mention if guild.get_channel(c) else str(c)) for c in chans]) if chans else "Nenhum"
        log_str   = f"<#{log_id}>" if log_id and guild.get_channel(log_id) else "Nao configurado"

        embed.add_field(name="Cargos Ignorados",  value=roles_str, inline=True)
        embed.add_field(name="Canais Ignorados",   value=chans_str, inline=True)
        embed.add_field(name="Canal de Logs",      value=log_str,   inline=True)
        embed.add_field(name="Acao Punitiva",      value=f"`{cfg.get('punishment', 'delete')}`", inline=True)

        await interaction.followup.send(embed=embed, ephemeral=True)


# ---------------------------------------------------------------------------
# row 1 — Botao: Definir canal de logs
# ---------------------------------------------------------------------------

class LogsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Definir Logs", style=discord.ButtonStyle.secondary, row=1)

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
        label="Canal de logs",
        placeholder="Mencione o canal ou cole o ID  ex: #mod-logs  /  123456789",
        required=True,
        max_length=100,
    )

    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild_id: int, parent_message: discord.Message) -> None:
        super().__init__()
        self.bot            = bot
        self.owner_id       = owner_id
        self.module_slug    = module_slug
        self.guild_id       = guild_id
        self.parent_message = parent_message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        parsed_id = _parse_id(self.canal.value)
        if parsed_id is None:
            await interaction.followup.send("Canal invalido.", ephemeral=True)
            return
        channel = interaction.guild.get_channel(parsed_id)
        if channel is None:
            await interaction.followup.send(f"Canal com ID {parsed_id} nao encontrado.", ephemeral=True)
            return
        cfg = _cfg(self.bot, self.guild_id)
        cfg["log_channel_id"] = parsed_id
        _save(self.bot)
        embed, new_view = await build_panel(
            interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id), owner_id=self.owner_id
        )
        await self.parent_message.edit(embed=embed, view=new_view)


# ---------------------------------------------------------------------------
# row 1 — Botao: Resetar toda a configuracao
# ---------------------------------------------------------------------------

class ResetAllButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        view.bot.update_guild_config(interaction.guild.id, SECTION, dict(DEFAULTS))
        embed, new_view = await build_panel(
            interaction.guild, view.bot, _fetch_config(view.bot, interaction.guild_id), owner_id=view.owner_id
        )
        await interaction.message.edit(embed=embed, view=new_view)


# ---------------------------------------------------------------------------
# row 2 — Botao: Configurar submodulo activo
# ---------------------------------------------------------------------------

class ConfigureSubmoduleButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configurar", style=discord.ButtonStyle.secondary, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        cfg        = _cfg(view.bot, interaction.guild_id)
        active_sub = cfg.get("active_submodule", "flood")

        prompts = {
            "flood":         "Quantas mensagens o utilizador podera enviar em X tempo?\nFormato: `10 3` (10 mensagens em 3 segundos) ou escreva `resetar`.",
            "texto_longo":   "Ate quantos caracteres podera ter a mensagem?\nEnvie um numero inteiro ou escreva `resetar`.",
            "call":          "Ativa se o utilizador desconectar X membros em Y segundos.\nFormato: `3 10` (3 membros em 10 segundos) ou escreva `resetar`.",
            "mencao":        "Quantas mencoes sao permitidas por mensagem?\nEnvie um numero inteiro ou escreva `resetar`.",
            "webhook_flood": "Quantas mensagens o webhook podera enviar em X tempo?\nFormato: `10 5` (10 mensagens em 5 segundos) ou escreva `resetar`.",
        }

        embed = discord.Embed(
            title=f"Configurar — {_SUB_NAMES.get(active_sub, active_sub)}",
            description=prompts.get(active_sub, "Submodulo desconhecido."),
            color=0x3498DB,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

        def check(m: discord.Message) -> bool:
            return m.author.id == interaction.user.id and m.channel.id == interaction.channel.id

        try:
            msg = await view.bot.wait_for("message", check=check, timeout=60.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("Tempo esgotado. Nenhuma alteracao foi feita.", ephemeral=True)
            return

        val = msg.content.strip()
        try:
            await msg.delete()
        except Exception:
            pass

        if val.lower() == "resetar":
            cfg[active_sub] = dict(DEFAULTS[active_sub])
            _save(view.bot)
            await interaction.followup.send(f"Submodulo `{active_sub}` reposto para os valores padrao.", ephemeral=True)
            embed_panel, new_view = await build_panel(
                interaction.guild, view.bot, _fetch_config(view.bot, interaction.guild_id), owner_id=view.owner_id
            )
            await interaction.message.edit(embed=embed_panel, view=new_view)
            return

        success   = False
        error_msg = ""

        if active_sub in ("flood", "call", "webhook_flood"):
            parts = val.split()
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                v1, v2 = int(parts[0]), int(parts[1])
                if v1 > 0 and v2 > 0:
                    if active_sub == "flood":
                        cfg["flood"]["max_messages"] = v1
                        cfg["flood"]["interval"]     = v2
                    elif active_sub == "call":
                        cfg["call"]["max_disconnects"] = v1
                        cfg["call"]["interval"]        = v2
                    elif active_sub == "webhook_flood":
                        cfg["webhook_flood"]["max_messages"] = v1
                        cfg["webhook_flood"]["interval"]     = v2
                    success = True
                else:
                    error_msg = "Os numeros devem ser maiores que 0."
            else:
                error_msg = "Formato invalido. Exemplo: `10 3`."

        elif active_sub in ("texto_longo", "mencao"):
            if val.isdigit():
                v = int(val)
                if v > 0:
                    if active_sub == "texto_longo":
                        cfg["texto_longo"]["max_chars"]    = v
                    elif active_sub == "mencao":
                        cfg["mencao"]["max_mentions"]      = v
                    success = True
                else:
                    error_msg = "O valor deve ser maior que 0."
            else:
                error_msg = "Por favor, envie um numero inteiro valido."

        if success:
            _save(view.bot)
            await interaction.followup.send(f"Configuracao de `{active_sub}` atualizada.", ephemeral=True)
            embed_panel, new_view = await build_panel(
                interaction.guild, view.bot, _fetch_config(view.bot, interaction.guild_id), owner_id=view.owner_id
            )
            await interaction.message.edit(embed=embed_panel, view=new_view)
        else:
            await interaction.followup.send(f"Valor invalido: {error_msg}", ephemeral=True)


# ---------------------------------------------------------------------------
# row 2 — Botao: Definir acao de punicao
# ---------------------------------------------------------------------------

class SelectPunishmentButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Acao", style=discord.ButtonStyle.secondary, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        cfg     = _cfg(view.bot, interaction.guild_id)
        current = cfg.get("punishment", "delete")

        await interaction.response.send_message(
            "Selecione a acao punitiva automatica:",
            view=PunishmentSelectionView(
                view.bot, view.owner_id, view.module_slug,
                interaction.guild_id, current, interaction.message,
            ),
            ephemeral=True,
        )


class PunishmentSelectionView(discord.ui.View):
    def __init__(
        self,
        bot: Any,
        owner_id: int,
        module_slug: str,
        guild_id: int,
        current: str,
        parent_message: discord.Message,
    ) -> None:
        super().__init__(timeout=60)
        self.bot            = bot
        self.owner_id       = owner_id
        self.module_slug    = module_slug
        self.guild_id       = guild_id
        self.parent_message = parent_message

        for value, label in _PUN_FULL_LABELS.items():
            self.add_item(PunishmentOptionButton(label, value, current == value))


class PunishmentOptionButton(discord.ui.Button):
    def __init__(self, label: str, value: str, active: bool) -> None:
        self.value = value
        super().__init__(
            label=label,
            style=discord.ButtonStyle.success if active else discord.ButtonStyle.secondary,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: PunishmentSelectionView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, view.guild_id)
        cfg["punishment"] = self.value
        _save(view.bot)
        await interaction.delete_original_response()
        embed, new_view = await build_panel(
            interaction.guild, view.bot, _fetch_config(view.bot, view.guild_id), owner_id=view.owner_id
        )
        await view.parent_message.edit(embed=embed, view=new_view)


# ---------------------------------------------------------------------------
# row 2 — Botoes: Ignorar Cargos / Ignorar Canais
# ---------------------------------------------------------------------------

class ExemptRolesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Ignorar Cargos", style=discord.ButtonStyle.secondary, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Gerir cargos ignorados (isentos do anti-spam):",
            view=ExemptSelectionView(
                "cargo", view.bot, view.owner_id, view.module_slug,
                interaction.guild_id, interaction.message,
            ),
            ephemeral=True,
        )


class ExemptChannelsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Ignorar Canais", style=discord.ButtonStyle.secondary, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if not _perm_check(interaction, view):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Gerir canais ignorados (isentos do anti-spam):",
            view=ExemptSelectionView(
                "canal", view.bot, view.owner_id, view.module_slug,
                interaction.guild_id, interaction.message,
            ),
            ephemeral=True,
        )


class ExemptSelectionView(discord.ui.View):
    def __init__(
        self,
        tipo: str,
        bot: Any,
        owner_id: int,
        module_slug: str,
        guild_id: int,
        parent_message: discord.Message,
    ) -> None:
        super().__init__(timeout=120)
        self.tipo           = tipo
        self.bot            = bot
        self.owner_id       = owner_id
        self.module_slug    = module_slug
        self.guild_id       = guild_id
        self.parent_message = parent_message

    @discord.ui.button(label="Adicionar", style=discord.ButtonStyle.success)
    async def add(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            ExemptModal(
                f"Adicionar {self.tipo.capitalize()}",
                self.tipo, "add",
                self.bot, self.owner_id, self.module_slug,
                self.guild_id, self.parent_message,
            )
        )

    @discord.ui.button(label="Remover", style=discord.ButtonStyle.danger)
    async def remove(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            ExemptModal(
                f"Remover {self.tipo.capitalize()}",
                self.tipo, "remove",
                self.bot, self.owner_id, self.module_slug,
                self.guild_id, self.parent_message,
            )
        )


class ExemptModal(discord.ui.Modal):
    entrada = discord.ui.TextInput(
        label="Mencione ou cole o ID",
        placeholder="ex: @Moderador  /  #geral  /  123456789012345678",
        required=True,
        max_length=200,
    )

    def __init__(
        self,
        title: str,
        tipo: str,
        acao: str,
        bot: Any,
        owner_id: int,
        module_slug: str,
        guild_id: int,
        parent_message: discord.Message,
    ) -> None:
        super().__init__(title=title)
        self.tipo           = tipo
        self.acao           = acao
        self.bot            = bot
        self.owner_id       = owner_id
        self.module_slug    = module_slug
        self.guild_id       = guild_id
        self.parent_message = parent_message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        parsed_id = _parse_id(self.entrada.value)
        if parsed_id is None:
            await interaction.followup.send("ID invalido. Use uma mencao ou ID numerico.", ephemeral=True)
            return

        cfg   = _cfg(self.bot, self.guild_id)
        key   = "exempt_roles" if self.tipo == "cargo" else "exempt_channels"
        lista = list(cfg.get(key, []))

        if self.acao == "add":
            if parsed_id not in lista:
                lista.append(parsed_id)
                msg = f"ID {parsed_id} adicionado como isento."
            else:
                msg = f"ID {parsed_id} ja esta isento."
        else:
            if parsed_id in lista:
                lista.remove(parsed_id)
                msg = f"ID {parsed_id} removido dos isentos."
            else:
                msg = f"ID {parsed_id} nao estava na lista."

        cfg[key] = lista
        _save(self.bot)
        await interaction.followup.send(msg, ephemeral=True)

        try:
            embed, new_view = await build_panel(
                interaction.guild, self.bot,
                _fetch_config(self.bot, self.guild_id),
                owner_id=self.owner_id,
            )
            await self.parent_message.edit(embed=embed, view=new_view)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Listener Cog de eventos (proteccao anti-spam real)
# ---------------------------------------------------------------------------

class AntiSpamListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.flood_cache:            dict[tuple[int, int], list[float]] = {}
        self.webhook_cache:          dict[tuple[int, int], list[float]] = {}
        self.voice_disconnect_cache: dict[tuple[int, int], list[float]] = {}

    async def execute_punishment(
        self,
        guild: discord.Guild,
        member: discord.Member,
        reason_type: str,
        reason_detail: str,
        message: discord.Message | None = None,
    ) -> None:
        cfg              = _cfg(self.bot, guild.id)
        punishment       = cfg.get("punishment", "delete")
        timeout_duration = cfg.get("timeout_duration", 300)

        if message:
            try:
                await message.delete()
            except Exception:
                pass

        if punishment == "delete":
            if message:
                try:
                    await message.channel.send(
                        f"{member.mention}, a tua mensagem foi removida: detectado **{reason_type}** ({reason_detail}).",
                        delete_after=8,
                    )
                except Exception:
                    pass

        elif punishment == "timeout":
            try:
                await member.timeout(
                    timedelta(seconds=timeout_duration),
                    reason=f"Anti-Spam: {reason_type} ({reason_detail})",
                )
                if message:
                    await message.channel.send(
                        f"{member.mention} foi silenciado por {timeout_duration}s por **{reason_type}**.",
                        delete_after=8,
                    )
            except Exception:
                pass

        elif punishment == "kick":
            try:
                await member.kick(reason=f"Anti-Spam: {reason_type} ({reason_detail})")
                if message:
                    await message.channel.send(
                        f"{member.mention} foi expulso do servidor por **{reason_type}**.",
                        delete_after=8,
                    )
            except Exception:
                pass

        elif punishment == "ban":
            try:
                await member.ban(reason=f"Anti-Spam: {reason_type} ({reason_detail})", delete_message_days=1)
                if message:
                    await message.channel.send(
                        f"{member.mention} foi banido do servidor por **{reason_type}**.",
                        delete_after=8,
                    )
            except Exception:
                pass

        log_channel_id = cfg.get("log_channel_id")
        if log_channel_id:
            log_ch = guild.get_channel(log_channel_id)
            if log_ch and isinstance(log_ch, discord.TextChannel):
                log_embed = discord.Embed(
                    title="Anti-Spam — Violacao Detetada",
                    color=0xE74C3C,
                    timestamp=discord.utils.utcnow(),
                )
                log_embed.add_field(name="Membro",    value=f"{member} ({member.id})", inline=True)
                log_embed.add_field(name="Infracao",  value=reason_type,               inline=True)
                log_embed.add_field(name="Detalhe",   value=reason_detail,             inline=True)
                log_embed.add_field(name="Punicao",   value=punishment,                inline=True)
                if message:
                    log_embed.add_field(name="Canal",    value=message.channel.mention,            inline=True)
                    log_embed.add_field(name="Conteudo", value=message.content[:500] or "(vazio)", inline=False)
                if self.bot.user and self.bot.user.display_avatar:
                    log_embed.set_thumbnail(url=self.bot.user.display_avatar.url)
                log_embed.set_footer(
                    text=guild.name,
                    icon_url=guild.icon.url if guild.icon else None,
                )
                try:
                    await log_ch.send(embed=log_embed)
                except Exception:
                    pass

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None:
            return

        cfg = _cfg(self.bot, message.guild.id)
        if not cfg.get("enabled", False):
            return

        # 1. Webhook Flood
        if message.webhook_id is not None:
            webhook_cfg = cfg.get("webhook_flood", DEFAULTS["webhook_flood"])
            if webhook_cfg.get("enabled", True):
                now      = time.time()
                max_msgs = webhook_cfg.get("max_messages", 10)
                interval = webhook_cfg.get("interval", 5)

                webhook_key = (message.guild.id, message.webhook_id)
                timestamps  = self.webhook_cache.setdefault(webhook_key, [])
                timestamps.append(now)
                timestamps[:] = [t for t in timestamps if now - t <= interval]

                if len(timestamps) > max_msgs:
                    try:
                        await message.delete()
                    except Exception:
                        pass
                    try:
                        webhook = await self.bot.fetch_webhook(message.webhook_id)
                        await webhook.delete(reason="Webhook Flood detectado pelo Anti-Spam")
                    except Exception:
                        pass

                    log_channel_id = cfg.get("log_channel_id")
                    if log_channel_id:
                        log_ch = message.guild.get_channel(log_channel_id)
                        if log_ch:
                            embed = discord.Embed(
                                title="Anti-Spam — Webhook Eliminado",
                                description=(
                                    f"O webhook com ID `{message.webhook_id}` foi eliminado por exceder o limite "
                                    f"(enviou {len(timestamps)} mensagens em {interval}s)."
                                ),
                                color=0xE74C3C,
                                timestamp=discord.utils.utcnow(),
                            )
                            try:
                                await log_ch.send(embed=embed)
                            except Exception:
                                pass
            return

        if message.author.bot:
            return

        member = message.author
        if not isinstance(member, discord.Member):
            return

        if member.guild_permissions.administrator or member.guild_permissions.manage_guild:
            return
        if {role.id for role in member.roles} & set(cfg.get("exempt_roles", [])):
            return
        if message.channel.id in cfg.get("exempt_channels", []):
            return

        # 2. Flood
        flood_cfg = cfg.get("flood", DEFAULTS["flood"])
        if flood_cfg.get("enabled", True):
            now      = time.time()
            max_msgs = flood_cfg.get("max_messages", 5)
            interval = flood_cfg.get("interval", 5)

            user_key   = (message.guild.id, member.id)
            timestamps = self.flood_cache.setdefault(user_key, [])
            timestamps.append(now)
            timestamps[:] = [t for t in timestamps if now - t <= interval]

            if len(timestamps) > max_msgs:
                await self.execute_punishment(
                    message.guild, member,
                    "Flood", f"enviou {len(timestamps)} mensagens em {interval}s",
                    message,
                )
                return

        # 3. Texto Longo
        texto_cfg = cfg.get("texto_longo", DEFAULTS["texto_longo"])
        if texto_cfg.get("enabled", True):
            max_chars = texto_cfg.get("max_chars", 1000)
            if len(message.content) > max_chars:
                await self.execute_punishment(
                    message.guild, member,
                    "Texto Longo", f"mensagem com {len(message.content)} caracteres (limite: {max_chars})",
                    message,
                )
                return

        # 4. Mencoes excessivas
        mencao_cfg = cfg.get("mencao", DEFAULTS["mencao"])
        if mencao_cfg.get("enabled", True):
            max_mentions = mencao_cfg.get("max_mentions", 5)
            num_mentions = len(message.mentions) + len(message.role_mentions)
            if num_mentions > max_mentions:
                await self.execute_punishment(
                    message.guild, member,
                    "Mencoes Excessivas", f"mensagem com {num_mentions} mencoes (limite: {max_mentions})",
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
                if entry.target.id == member.id and (discord.utils.utcnow() - entry.created_at).total_seconds() < 5:
                    moderator = entry.user
                    if moderator.id == self.bot.user.id or moderator.bot:
                        continue
                    if moderator.guild_permissions.administrator or moderator.guild_permissions.manage_guild:
                        continue
                    if {role.id for role in moderator.roles} & set(cfg.get("exempt_roles", [])):
                        continue

                    now             = time.time()
                    max_disconnects = call_cfg.get("max_disconnects", 3)
                    interval        = call_cfg.get("interval", 10)

                    user_key   = (guild.id, moderator.id)
                    timestamps = self.voice_disconnect_cache.setdefault(user_key, [])
                    timestamps.append(now)
                    timestamps[:] = [t for t in timestamps if now - t <= interval]

                    if len(timestamps) > max_disconnects:
                        await self.execute_punishment(
                            guild, moderator,
                            "Abuso de Desconexao em Call",
                            f"desconectou {len(timestamps)} membros em {interval}s",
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