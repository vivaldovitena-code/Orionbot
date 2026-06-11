from __future__ import annotations

import re
import unicodedata
from datetime import timedelta
from typing import Any

import discord
from discord.ext import commands

from bot.utils.panels import (
    SectionConfigView,
    build_section_panel,
    EditJsonButton,
    ToggleEnabledButton,
    ResetButton,
)
from bot.exts.backend.menu import BackToModuleButton, HomeButton

# ---------------------------------------------------------------------------
# Registo no menu de filtragem
# ---------------------------------------------------------------------------

MENU_INFO = []

SECTION = "config_filtering_words"
TITLE = "Filtro de Palavras"
DESCRIPTION = (
    "Monitoriza todas as mensagens em tempo real e bloqueia palavras proibidas "
    "configuradas pela staff, incluindo tentativas de burla com simbolos, numeros ou "
    "caracteres alternativos."
)

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "blocked_words": [],
    "sensitivity": "medium",
    "exempt_roles": [],
    "exempt_channels": [],
    "exempt_members": [],
    "log_channel_id": None,
    "punishment": "delete",
    "timeout_duration": 300,
}

# ---------------------------------------------------------------------------
# Normalizacao para deteccao de burla
# ---------------------------------------------------------------------------

_LEET_TABLE: dict[str, str] = {
    "@": "a", "4": "a",
    "3": "e",
    "1": "i", "!": "i",
    "0": "o",
    "5": "s", "$": "s",
    "7": "t", "+": "t",
    "8": "b",
    "6": "g", "9": "g",
    "(": "c", "[": "c",
    "|": "i",
}
_LEET_TRANS = str.maketrans(_LEET_TABLE)


def _normalize(text: str, sensitivity: str) -> str:
    text = text.lower()
    if sensitivity in ("medium", "high"):
        text = unicodedata.normalize("NFD", text)
        text = "".join(c for c in text if unicodedata.category(c) != "Mn")
        text = text.translate(_LEET_TRANS)
        text = re.sub(r"[^\w\s]", "", text)
    if sensitivity == "high":
        text = re.sub(r"[\s._\-]", "", text)
    return text


def _contains_blocked_word(content: str, blocked_words: list[str], sensitivity: str) -> str | None:
    normalized_content = _normalize(content, sensitivity)
    for word in blocked_words:
        normalized_word = _normalize(word, sensitivity)
        if not normalized_word:
            continue
        if sensitivity == "high":
            if normalized_word in normalized_content:
                return word
        else:
            pattern = r"\b" + re.escape(normalized_word) + r"\b"
            if re.search(pattern, normalized_content):
                return word
    return None


# ---------------------------------------------------------------------------
# Helpers de parse de mencoes
# ---------------------------------------------------------------------------

def _parse_id(text: str) -> int | None:
    text = text.strip()
    match = re.search(r"(\d{17,20})", text)
    if match:
        return int(match.group(1))
    return None


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    """
    Retorna o dict mutavel da secao deste modulo.
    Se a secao ainda nao existir no config, inicializa com os DEFAULTS
    e grava imediatamente — garante que o dict esta ligado ao config principal.
    """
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


# ---------------------------------------------------------------------------
# Builder do embed do painel
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot: Any, config: Any) -> discord.Embed:
    cfg = _cfg(bot, guild.id)

    enabled    = cfg["enabled"]
    palavras   = len(cfg["blocked_words"])
    sensib_map = {"low": "Baixa", "medium": "Media", "high": "Alta"}
    sensib     = sensib_map.get(cfg["sensitivity"], cfg["sensitivity"])
    n_roles    = len(cfg["exempt_roles"])
    n_channels = len(cfg["exempt_channels"])
    n_members  = len(cfg["exempt_members"])
    pun_map    = {
        "delete":  "Remover mensagem",
        "warn":    "Aviso automatico",
        "timeout": f"Silenciar ({cfg['timeout_duration']}s)",
        "kick":    "Expulsar membro",
        "ban":     "Banir membro",
    }
    pun = pun_map.get(cfg["punishment"], cfg["punishment"])

    log_text = "Nao configurado"
    if cfg["log_channel_id"]:
        ch = guild.get_channel(cfg["log_channel_id"])
        log_text = ch.mention if ch else f"ID {cfg['log_channel_id']}"

    embed = discord.Embed(
        title=TITLE,
        description=DESCRIPTION,
        color=0x2ECC71 if enabled else 0xE74C3C,
    )
    embed.add_field(name="Status",              value="Ativado" if enabled else "Desativado", inline=True)
    embed.add_field(name="Palavras bloqueadas", value=str(palavras),                          inline=True)
    embed.add_field(name="Sensibilidade",       value=sensib,                                 inline=True)
    embed.add_field(name="Cargos isentos",      value=str(n_roles),                           inline=True)
    embed.add_field(name="Canais isentos",      value=str(n_channels),                        inline=True)
    embed.add_field(name="Membros isentos",     value=str(n_members),                         inline=True)
    embed.add_field(name="Acao automatica",     value=pun,                                    inline=True)
    embed.add_field(name="Canal de logs",       value=log_text,                               inline=True)

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.set_footer(
        text=guild.name,
        icon_url=guild.icon.url if guild.icon else None,
    )
    return embed


# ---------------------------------------------------------------------------
# View principal
# ---------------------------------------------------------------------------

class ConfigView(SectionConfigView):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, *, guild_id: int | None = None) -> None:
        super().__init__(
            bot, owner_id, module_slug,
            section=SECTION, title=TITLE, description=DESCRIPTION, defaults=DEFAULTS,
        )
        self.guild_id = guild_id

        for child in list(self.children):
            if isinstance(child, (EditJsonButton, ToggleEnabledButton, BackToModuleButton, HomeButton)):
                self.remove_item(child)

        enabled = False
        if guild_id is not None:
            enabled = _cfg(bot, guild_id).get("enabled", False)

        self.add_item(StatusToggleButton(enabled))
        self.add_item(ManageWordsButton())
        self.add_item(ExceptionsButton())
        self.add_item(LogsButton())
        self.add_item(SensitivitySelect())
        self.add_item(PunishmentSelect())


# ---------------------------------------------------------------------------
# Botao de status
# ---------------------------------------------------------------------------

class StatusToggleButton(discord.ui.Button):
    def __init__(self, enabled: bool) -> None:
        super().__init__(
            label="Filtro Ativo — clique para desativar" if enabled else "Filtro Inativo — clique para ativar",
            style=discord.ButtonStyle.success if enabled else discord.ButtonStyle.danger,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["enabled"] = not cfg.get("enabled", False)
        _save(view.bot)
        new_view = ConfigView(view.bot, view.owner_id, view.module_slug, guild_id=interaction.guild_id)
        embed = await build_panel(interaction.guild, view.bot, _fetch_config(view.bot, interaction.guild_id))
        await interaction.edit_original_response(embed=embed, view=new_view)


# ---------------------------------------------------------------------------
# Botao: Palavras bloqueadas
# ---------------------------------------------------------------------------

class ManageWordsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Palavras Bloqueadas", style=discord.ButtonStyle.primary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.send_message(
            "O que pretende fazer com as palavras bloqueadas?",
            view=WordsActionView(view.bot, view.owner_id, view.module_slug, interaction.guild_id),
            ephemeral=True,
        )


class WordsActionView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild_id: int) -> None:
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id

    @discord.ui.button(label="Adicionar palavras", style=discord.ButtonStyle.success)
    async def add_words(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            AddWordsModal(self.bot, self.owner_id, self.module_slug, self.guild_id)
        )

    @discord.ui.button(label="Remover palavras", style=discord.ButtonStyle.danger)
    async def remove_words(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            RemoveWordsModal(self.bot, self.owner_id, self.module_slug, self.guild_id)
        )

    @discord.ui.button(label="Ver lista", style=discord.ButtonStyle.secondary)
    async def view_words(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        words: list[str] = _cfg(self.bot, self.guild_id).get("blocked_words", [])
        if not words:
            await interaction.followup.send("Nenhuma palavra bloqueada configurada.", ephemeral=True)
            return
        chunks: list[str] = []
        current = ""
        for w in words:
            entry = f"`{w}`  "
            if len(current) + len(entry) > 1800:
                chunks.append(current)
                current = entry
            else:
                current += entry
        if current:
            chunks.append(current)
        for i, chunk in enumerate(chunks):
            header = (
                f"Palavras bloqueadas ({len(words)} total) — parte {i+1}/{len(chunks)}:\n"
                if len(chunks) > 1
                else f"Palavras bloqueadas ({len(words)} total):\n"
            )
            await interaction.followup.send(header + chunk, ephemeral=True)


class AddWordsModal(discord.ui.Modal, title="Adicionar Palavras Bloqueadas"):
    palavras = discord.ui.TextInput(
        label="Palavras separadas por virgula",
        placeholder="ex: palavrao, insulto, termo ofensivo",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
    )

    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild_id: int) -> None:
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        novas = [w.strip().lower() for w in self.palavras.value.split(",") if w.strip()]
        cfg = _cfg(self.bot, self.guild_id)
        lista: list[str] = list(cfg.get("blocked_words", []))
        adicionadas = [w for w in novas if w not in lista]
        lista.extend(adicionadas)
        cfg["blocked_words"] = lista
        _save(self.bot)
        await interaction.followup.send(
            f"{len(adicionadas)} palavra(s) adicionada(s). Total: {len(lista)}.",
            ephemeral=True,
        )
        try:
            new_view = ConfigView(self.bot, self.owner_id, self.module_slug, guild_id=self.guild_id)
            embed = await build_panel(interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id))
            await interaction.message.edit(embed=embed, view=new_view)
        except Exception:
            pass


class RemoveWordsModal(discord.ui.Modal, title="Remover Palavras Bloqueadas"):
    palavras = discord.ui.TextInput(
        label="Palavras a remover separadas por virgula",
        placeholder="ex: palavrao, insulto",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
    )

    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild_id: int) -> None:
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        remover = [w.strip().lower() for w in self.palavras.value.split(",") if w.strip()]
        cfg = _cfg(self.bot, self.guild_id)
        lista: list[str] = list(cfg.get("blocked_words", []))
        antes = len(lista)
        lista = [w for w in lista if w not in remover]
        cfg["blocked_words"] = lista
        _save(self.bot)
        await interaction.followup.send(
            f"{antes - len(lista)} palavra(s) removida(s). Total: {len(lista)}.",
            ephemeral=True,
        )
        try:
            new_view = ConfigView(self.bot, self.owner_id, self.module_slug, guild_id=self.guild_id)
            embed = await build_panel(interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id))
            await interaction.message.edit(embed=embed, view=new_view)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Botao: Excecoes
# ---------------------------------------------------------------------------

class ExceptionsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Excecoes", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Gerir excecoes do filtro:",
            view=ExceptionsActionView(view.bot, view.owner_id, view.module_slug, interaction.guild_id),
            ephemeral=True,
        )


class ExceptionsActionView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild_id: int) -> None:
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id

    @discord.ui.button(label="Adicionar cargo", style=discord.ButtonStyle.secondary, row=0)
    async def add_role(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            ExceptionModal("Adicionar Cargo Isento", "cargo", "add", self.bot, self.owner_id, self.module_slug, self.guild_id)
        )

    @discord.ui.button(label="Remover cargo", style=discord.ButtonStyle.secondary, row=0)
    async def remove_role(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            ExceptionModal("Remover Cargo Isento", "cargo", "remove", self.bot, self.owner_id, self.module_slug, self.guild_id)
        )

    @discord.ui.button(label="Adicionar canal", style=discord.ButtonStyle.secondary, row=1)
    async def add_channel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            ExceptionModal("Adicionar Canal Isento", "canal", "add", self.bot, self.owner_id, self.module_slug, self.guild_id)
        )

    @discord.ui.button(label="Remover canal", style=discord.ButtonStyle.secondary, row=1)
    async def remove_channel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            ExceptionModal("Remover Canal Isento", "canal", "remove", self.bot, self.owner_id, self.module_slug, self.guild_id)
        )

    @discord.ui.button(label="Adicionar membro", style=discord.ButtonStyle.secondary, row=2)
    async def add_member(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            ExceptionModal("Adicionar Membro Isento", "membro", "add", self.bot, self.owner_id, self.module_slug, self.guild_id)
        )

    @discord.ui.button(label="Remover membro", style=discord.ButtonStyle.secondary, row=2)
    async def remove_member(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            ExceptionModal("Remover Membro Isento", "membro", "remove", self.bot, self.owner_id, self.module_slug, self.guild_id)
        )

    @discord.ui.button(label="Ver excecoes actuais", style=discord.ButtonStyle.primary, row=3)
    async def view_exceptions(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        cfg = _cfg(self.bot, self.guild_id)
        guild = interaction.guild
        lines: list[str] = []
        roles = cfg.get("exempt_roles", [])
        if roles:
            names = [(guild.get_role(r).name if guild.get_role(r) else str(r)) for r in roles]
            lines.append("**Cargos isentos:** " + ", ".join(names))
        channels = cfg.get("exempt_channels", [])
        if channels:
            names = [(guild.get_channel(c).mention if guild.get_channel(c) else str(c)) for c in channels]
            lines.append("**Canais isentos:** " + ", ".join(names))
        members = cfg.get("exempt_members", [])
        if members:
            names = [(guild.get_member(m).display_name if guild.get_member(m) else str(m)) for m in members]
            lines.append("**Membros isentos:** " + ", ".join(names))
        await interaction.followup.send("\n".join(lines) if lines else "Nenhuma excecao configurada.", ephemeral=True)


class ExceptionModal(discord.ui.Modal):
    entrada = discord.ui.TextInput(
        label="Mencione ou cole o ID",
        placeholder="ex: @Moderador  /  #geral  /  123456789012345678",
        required=True,
        max_length=200,
    )

    def __init__(self, modal_title: str, tipo: str, acao: str, bot: Any, owner_id: int, module_slug: str, guild_id: int) -> None:
        super().__init__(title=modal_title)
        self.tipo = tipo
        self.acao = acao
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        parsed_id = _parse_id(self.entrada.value)
        if parsed_id is None:
            await interaction.followup.send("ID invalido. Use uma mencao ou um ID numerico.", ephemeral=True)
            return
        cfg = _cfg(self.bot, self.guild_id)
        key_map = {"cargo": "exempt_roles", "canal": "exempt_channels", "membro": "exempt_members"}
        key = key_map[self.tipo]
        lista: list[int] = list(cfg.get(key, []))
        if self.acao == "add":
            if parsed_id not in lista:
                lista.append(parsed_id)
                msg = f"ID {parsed_id} adicionado como {self.tipo} isento."
            else:
                msg = f"ID {parsed_id} ja esta isento."
        else:
            if parsed_id in lista:
                lista.remove(parsed_id)
                msg = f"ID {parsed_id} removido das excecoes."
            else:
                msg = f"ID {parsed_id} nao estava na lista."
        cfg[key] = lista
        _save(self.bot)
        await interaction.followup.send(msg, ephemeral=True)
        try:
            new_view = ConfigView(self.bot, self.owner_id, self.module_slug, guild_id=self.guild_id)
            embed = await build_panel(interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id))
            await interaction.message.edit(embed=embed, view=new_view)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Botao: Canal de logs
# ---------------------------------------------------------------------------

class LogsButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Canal de Logs", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.send_modal(
            LogsModal(view.bot, view.owner_id, view.module_slug, interaction.guild_id)
        )


class LogsModal(discord.ui.Modal, title="Definir Canal de Logs"):
    canal = discord.ui.TextInput(
        label="Canal de logs",
        placeholder="Mencione o canal ou cole o ID  ex: #mod-logs  /  123456789",
        required=True,
        max_length=100,
    )

    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild_id: int) -> None:
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id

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
        new_view = ConfigView(self.bot, self.owner_id, self.module_slug, guild_id=self.guild_id)
        embed = await build_panel(interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id))
        await interaction.edit_original_response(embed=embed, view=new_view)


# ---------------------------------------------------------------------------
# Select: Sensibilidade
# ---------------------------------------------------------------------------

class SensitivitySelect(discord.ui.Select):
    def __init__(self) -> None:
        options = [
            discord.SelectOption(label="Sensibilidade Baixa",  value="low",    description="Apenas correspondencia exata de palavras."),
            discord.SelectOption(label="Sensibilidade Media",  value="medium", description="Deteta acentos, leet speak e caracteres alternativos."),
            discord.SelectOption(label="Sensibilidade Alta",   value="high",   description="Deteta tambem palavras com espacos e pontos intercalados."),
        ]
        super().__init__(placeholder="Alterar sensibilidade...", min_values=1, max_values=1, options=options, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["sensitivity"] = self.values[0]
        _save(view.bot)
        new_view = ConfigView(view.bot, view.owner_id, view.module_slug, guild_id=interaction.guild_id)
        embed = await build_panel(interaction.guild, view.bot, _fetch_config(view.bot, interaction.guild_id))
        await interaction.edit_original_response(embed=embed, view=new_view)


# ---------------------------------------------------------------------------
# Select: Acao automatica
# ---------------------------------------------------------------------------

class PunishmentSelect(discord.ui.Select):
    def __init__(self) -> None:
        options = [
            discord.SelectOption(label="Remover mensagem",  value="delete",  description="Apaga a mensagem sem punir o membro."),
            discord.SelectOption(label="Aviso automatico",  value="warn",    description="Apaga a mensagem e emite um aviso ao membro."),
            discord.SelectOption(label="Silenciar membro",  value="timeout", description="Silencia temporariamente o membro."),
            discord.SelectOption(label="Expulsar membro",   value="kick",    description="Expulsa o membro do servidor."),
            discord.SelectOption(label="Banir membro",      value="ban",     description="Bane o membro permanentemente."),
        ]
        super().__init__(placeholder="Alterar acao automatica...", min_values=1, max_values=1, options=options, row=3)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer()
        cfg = _cfg(view.bot, interaction.guild_id)
        cfg["punishment"] = self.values[0]
        _save(view.bot)
        new_view = ConfigView(view.bot, view.owner_id, view.module_slug, guild_id=interaction.guild_id)
        embed = await build_panel(interaction.guild, view.bot, _fetch_config(view.bot, interaction.guild_id))
        await interaction.edit_original_response(embed=embed, view=new_view)


# ---------------------------------------------------------------------------
# Listener de mensagens
# ---------------------------------------------------------------------------

class WordFilterListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return

        # Usa _cfg para garantir que a secao existe e tem defaults
        cfg = _cfg(self.bot, message.guild.id)

        if not cfg.get("enabled", False):
            return

        blocked_words: list[str] = cfg.get("blocked_words", [])
        if not blocked_words:
            return

        member = message.author
        if not isinstance(member, discord.Member):
            return

        # Administradores e gestores do servidor sao sempre isentos
        if member.guild_permissions.administrator or member.guild_permissions.manage_guild:
            return

        if {role.id for role in member.roles} & set(cfg.get("exempt_roles", [])):
            return
        if message.channel.id in cfg.get("exempt_channels", []):
            return
        if member.id in cfg.get("exempt_members", []):
            return

        sensitivity: str = cfg.get("sensitivity", "medium")
        detected = _contains_blocked_word(message.content, blocked_words, sensitivity)
        if detected is None:
            return

        punishment: str = cfg.get("punishment", "delete")
        timeout_duration: int = cfg.get("timeout_duration", 300)

        try:
            await message.delete()
        except (discord.Forbidden, discord.NotFound):
            pass

        if punishment == "warn":
            try:
                await message.channel.send(
                    f"{member.mention}, a tua mensagem foi removida por conter linguagem proibida.",
                    delete_after=8,
                )
            except discord.Forbidden:
                pass

        elif punishment == "timeout":
            try:
                await member.timeout(
                    timedelta(seconds=timeout_duration),
                    reason=f"Filtro de palavras: '{detected}'",
                )
                await message.channel.send(
                    f"{member.mention} foi silenciado por {timeout_duration}s por linguagem proibida.",
                    delete_after=8,
                )
            except discord.Forbidden:
                pass

        elif punishment == "kick":
            try:
                await member.kick(reason=f"Filtro de palavras: '{detected}'")
            except discord.Forbidden:
                pass

        elif punishment == "ban":
            try:
                await member.ban(reason=f"Filtro de palavras: '{detected}'", delete_message_days=0)
            except discord.Forbidden:
                pass

        log_channel_id: int | None = cfg.get("log_channel_id")
        if log_channel_id:
            log_ch = message.guild.get_channel(log_channel_id)
            if log_ch and isinstance(log_ch, discord.TextChannel):
                log_embed = discord.Embed(
                    title="Filtro de Palavras — Infracao Detetada",
                    color=0xE74C3C,
                    timestamp=message.created_at,
                )
                log_embed.add_field(name="Membro",           value=f"{member} ({member.id})", inline=True)
                log_embed.add_field(name="Canal",            value=message.channel.mention,   inline=True)
                log_embed.add_field(name="Palavra detetada", value=f"`{detected}`",            inline=True)
                log_embed.add_field(name="Acao executada",   value=punishment,                 inline=True)
                log_embed.add_field(name="Mensagem",         value=message.content[:500] or "(vazia)", inline=False)
                if self.bot.user and self.bot.user.display_avatar:
                    log_embed.set_thumbnail(url=self.bot.user.display_avatar.url)
                log_embed.set_footer(
                    text=message.guild.name,
                    icon_url=message.guild.icon.url if message.guild.icon else None,
                )
                try:
                    await log_ch.send(embed=log_embed)
                except discord.Forbidden:
                    pass


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(WordFilterListener(bot))