from __future__ import annotations

import asyncio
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
# Builder do embed do painel principal
# ---------------------------------------------------------------------------

async def build_panel(guild: discord.Guild, bot: Any, config: Any) -> discord.Embed:
    cfg = _cfg(bot, guild.id)

    enabled    = cfg["enabled"]
    palavras   = len(cfg["blocked_words"])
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

    status_text = "<a:38899greenloading:1513667812088873073>" if enabled else "<a:31830redloading:1513667612230418494>"

    embed = discord.Embed(title=TITLE, color=0xFFFFFF)

    # Linha 1
    embed.add_field(name="Status",              value=status_text,   inline=True)
    embed.add_field(name="Palavras bloqueadas", value=str(palavras), inline=True)
    embed.add_field(name="Accao automatica",    value=pun,           inline=True)

    # Linha 2
    embed.add_field(name="Canal de logs",  value=log_text,       inline=True)
    embed.add_field(name="Membros imunes", value=str(n_members), inline=True)
    embed.add_field(name="Cargos imunes",  value=str(n_roles),   inline=True)

    # Linha 3
    embed.add_field(name="Canais imunes", value=str(n_channels), inline=True)
    embed.add_field(name="\u200b",        value="\u200b",         inline=True)
    embed.add_field(name="\u200b",        value="\u200b",         inline=True)

    embed.add_field(
        name="Observacao",
        value=(
            "Monitoriza todas as mensagens em tempo real e bloqueia palavras proibidas "
            "configuradas pela staff, incluindo tentativas de burla com simbolos, numeros "
            "ou caracteres alternativos."
        ),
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
# Disposicao dos botoes (Discord limita 5 por row):
#   Row 0: [ Ativar ] [ Gerenciamento ] [ Configuracoes do Filtro ]
#   Row 1: [ Resetar ] [ Voltar ] [ Inicio ]
# ---------------------------------------------------------------------------

class ConfigView(SectionConfigView):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, *, guild_id: int | None = None) -> None:
        super().__init__(
            bot, owner_id, module_slug,
            section=SECTION, title=TITLE, description=DESCRIPTION, defaults=DEFAULTS,
        )
        self.guild_id = guild_id

        # Guardar referencias aos botoes herdados antes de os remover
        back_btn: discord.ui.Button | None = None
        home_btn: discord.ui.Button | None = None
        for child in list(self.children):
            if isinstance(child, BackToModuleButton):
                back_btn = child
                self.remove_item(child)
            elif isinstance(child, HomeButton):
                home_btn = child
                self.remove_item(child)
            elif isinstance(child, (EditJsonButton, ToggleEnabledButton, ResetButton)):
                self.remove_item(child)

        enabled = False
        if guild_id is not None:
            enabled = _cfg(bot, guild_id).get("enabled", False)

        # Row 0 — accoes principais (max 5)
        self.add_item(StatusToggleButton(enabled))   # row=0
        self.add_item(GerenciamentoButton())          # row=0
        self.add_item(ConfiguracoesButton())          # row=0

        # Row 1 — resetar + navegacao
        self.add_item(ResetarButton())                # row=1

        if back_btn is not None:
            back_btn.row = 1
            self.add_item(back_btn)
        if home_btn is not None:
            home_btn.row = 1
            self.add_item(home_btn)


# ---------------------------------------------------------------------------
# Botao: Ativar / Desativar
# ---------------------------------------------------------------------------

class StatusToggleButton(discord.ui.Button):
    def __init__(self, enabled: bool) -> None:
        super().__init__(
            label="Desativar" if enabled else "Ativar",
            style=discord.ButtonStyle.success if enabled else discord.ButtonStyle.danger,
            row=0,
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
# Botao: Gerenciamento
# ---------------------------------------------------------------------------

class GerenciamentoButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Gerenciamento", style=discord.ButtonStyle.primary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        embed = discord.Embed(
            title="Gerenciamento — Filtro de Palavras",
            description="Escolha uma das opcoes abaixo para gerir as palavras bloqueadas e o canal de logs.",
            color=0xFFFFFF,
        )
        await interaction.response.send_message(
            embed=embed,
            view=GerenciamentoView(view.bot, view.owner_id, view.module_slug, interaction.guild_id),
            ephemeral=True,
        )


class GerenciamentoView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild_id: int) -> None:
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id

    @discord.ui.button(label="Palavras Bloqueadas", style=discord.ButtonStyle.secondary, row=0)
    async def ver_palavras(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        words: list[str] = _cfg(self.bot, self.guild_id).get("blocked_words", [])

        embed = discord.Embed(title="Palavras Bloqueadas", color=0xFFFFFF)
        if not words:
            embed.description = "Nenhuma palavra bloqueada configurada."
        else:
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
            embed.description = f"**Total: {len(words)} palavra(s)**\n\n" + chunks[0]
            for extra in chunks[1:]:
                embed.add_field(name="\u200b", value=extra, inline=False)

        await interaction.followup.send(embed=embed, ephemeral=True)

    @discord.ui.button(label="Adicionar Palavras", style=discord.ButtonStyle.success, row=0)
    async def adicionar_palavras(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            AddWordsModal(self.bot, self.owner_id, self.module_slug, self.guild_id)
        )

    @discord.ui.button(label="Remover Palavras", style=discord.ButtonStyle.danger, row=0)
    async def remover_palavras(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        embed = discord.Embed(
            title="Remover Palavras",
            description=(
                "Envie no chat as palavras que deseja remover, **separadas por virgula**.\n\n"
                "**Exemplo:** `palavrao, insulto, termo ofensivo`\n\n"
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
                embed=discord.Embed(title="Tempo esgotado", description="Nao recebemos nenhuma resposta. Tente novamente.", color=0xFFFFFF),
                ephemeral=True,
            )
            return

        remover = [w.strip().lower() for w in msg.content.split(",") if w.strip()]
        try:
            await msg.delete()
        except Exception:
            pass

        cfg = _cfg(self.bot, self.guild_id)
        lista: list[str] = list(cfg.get("blocked_words", []))
        antes = len(lista)
        lista = [w for w in lista if w not in remover]
        cfg["blocked_words"] = lista
        _save(self.bot)

        await interaction.followup.send(
            embed=discord.Embed(
                title="Palavras Removidas",
                description=(
                    f"**{antes - len(lista)}** palavra(s) removida(s).\n"
                    f"Total actual: **{len(lista)}** palavra(s)."
                ),
                color=0xFFFFFF,
            ),
            ephemeral=True,
        )

        try:
            new_view = ConfigView(self.bot, self.owner_id, self.module_slug, guild_id=self.guild_id)
            panel_embed = await build_panel(interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id))
            await interaction.message.edit(embed=panel_embed, view=new_view)
        except Exception:
            pass

    @discord.ui.button(label="Canal de Logs", style=discord.ButtonStyle.secondary, row=1)
    async def canal_logs(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        embed = discord.Embed(
            title="Canal de Logs",
            description=(
                "Mencione o canal onde serao registados os logs do filtro de palavras "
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
                embed=discord.Embed(title="Tempo esgotado", description="Nao recebemos nenhuma resposta. Tente novamente.", color=0xFFFFFF),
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

        cfg = _cfg(self.bot, self.guild_id)
        cfg["log_channel_id"] = parsed_id
        _save(self.bot)

        await interaction.followup.send(
            embed=discord.Embed(
                title="Canal de Logs Definido",
                description=f"O canal de logs foi definido para {channel.mention}.",
                color=0xFFFFFF,
            ),
            ephemeral=True,
        )

        try:
            new_view = ConfigView(self.bot, self.owner_id, self.module_slug, guild_id=self.guild_id)
            panel_embed = await build_panel(interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id))
            await interaction.message.edit(embed=panel_embed, view=new_view)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Modal: Adicionar palavras
# ---------------------------------------------------------------------------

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
            embed=discord.Embed(
                title="Palavras Adicionadas",
                description=(
                    f"**{len(adicionadas)}** palavra(s) adicionada(s).\n"
                    f"Total actual: **{len(lista)}** palavra(s)."
                ),
                color=0xFFFFFF,
            ),
            ephemeral=True,
        )

        try:
            new_view = ConfigView(self.bot, self.owner_id, self.module_slug, guild_id=self.guild_id)
            panel_embed = await build_panel(interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id))
            await interaction.message.edit(embed=panel_embed, view=new_view)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Botao: Configuracoes do Filtro
# ---------------------------------------------------------------------------

class ConfiguracoesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Configuracoes do Filtro", style=discord.ButtonStyle.secondary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        cfg = _cfg(view.bot, interaction.guild_id)
        pun_map = {
            "delete":  "Remover mensagem",
            "warn":    "Aviso automatico",
            "timeout": f"Silenciar ({cfg['timeout_duration']}s)",
            "kick":    "Expulsar membro",
            "ban":     "Banir membro",
        }
        pun_atual = pun_map.get(cfg.get("punishment", "delete"), cfg.get("punishment", "delete"))

        embed = discord.Embed(title="Configuracoes do Filtro", color=0xFFFFFF)
        embed.add_field(name="Punicao actual",  value=pun_atual,                                    inline=True)
        embed.add_field(name="Cargos isentos",  value=str(len(cfg.get("exempt_roles", []))),        inline=True)
        embed.add_field(name="Canais isentos",  value=str(len(cfg.get("exempt_channels", []))),     inline=True)
        embed.add_field(name="Membros isentos", value=str(len(cfg.get("exempt_members", []))),      inline=True)

        await interaction.response.send_message(
            embed=embed,
            view=ConfiguracoesView(view.bot, view.owner_id, view.module_slug, interaction.guild_id),
            ephemeral=True,
        )


class ConfiguracoesView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild_id: int) -> None:
        super().__init__(timeout=120)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id
        self.add_item(PunishmentSelect(guild_id))

    @discord.ui.button(label="Excepcoes", style=discord.ButtonStyle.secondary, row=1)
    async def excepcoes(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cfg = _cfg(self.bot, self.guild_id)
        guild = interaction.guild

        roles    = cfg.get("exempt_roles", [])
        channels = cfg.get("exempt_channels", [])
        members  = cfg.get("exempt_members", [])

        lines: list[str] = []
        if roles:
            names = [(guild.get_role(r).name if guild.get_role(r) else str(r)) for r in roles]
            lines.append("Cargos isentos: " + ", ".join(names))
        if channels:
            names = [(guild.get_channel(c).mention if guild.get_channel(c) else str(c)) for c in channels]
            lines.append("Canais isentos: " + ", ".join(names))
        if members:
            names = [(guild.get_member(m).display_name if guild.get_member(m) else str(m)) for m in members]
            lines.append("Membros isentos: " + ", ".join(names))

        lista_actual = "\n".join(lines) if lines else "Nenhuma excepcao configurada."

        embed = discord.Embed(
            title="Excepcoes do Filtro",
            description=(
                "Mencione ou envie o ID do cargo, canal ou utilizador que nao deve "
                "ser afectado pelo filtro de palavras.\n\n"
                "Para remover uma excepcao, escreva `remover` seguido da mencao ou ID.\n\n"
                "**Exemplos:**\n"
                "`remover @Moderador` — remove o cargo\n\n"
                f"**Excepcoes actuais:**\n{lista_actual}\n\n"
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
                embed=discord.Embed(title="Tempo esgotado", description="Nao recebemos nenhuma resposta. Tente novamente.", color=0xFFFFFF),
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

        role    = guild.get_role(parsed_id)
        channel = guild.get_channel(parsed_id)
        member  = guild.get_member(parsed_id)

        if role:
            key, tipo_nome = "exempt_roles", f"cargo **{role.name}**"
        elif channel:
            key, tipo_nome = "exempt_channels", f"canal {channel.mention}"
        elif member:
            key, tipo_nome = "exempt_members", f"membro **{member.display_name}**"
        else:
            await interaction.followup.send(
                embed=discord.Embed(
                    title="Nao encontrado",
                    description=f"Nao foi encontrado nenhum cargo, canal ou membro com o ID `{parsed_id}`.",
                    color=0xFFFFFF,
                ),
                ephemeral=True,
            )
            return

        cfg = _cfg(self.bot, self.guild_id)
        lista_ids: list[int] = list(cfg.get(key, []))

        if removing:
            if parsed_id in lista_ids:
                lista_ids.remove(parsed_id)
                msg_text = f"O {tipo_nome} foi removido das excepcoes."
            else:
                msg_text = f"O {tipo_nome} nao estava na lista de excepcoes."
        else:
            if parsed_id not in lista_ids:
                lista_ids.append(parsed_id)
                msg_text = f"O {tipo_nome} foi adicionado como excepcao."
            else:
                msg_text = f"O {tipo_nome} ja esta na lista de excepcoes."

        cfg[key] = lista_ids
        _save(self.bot)

        await interaction.followup.send(
            embed=discord.Embed(title="Excepcoes actualizadas", description=msg_text, color=0xFFFFFF),
            ephemeral=True,
        )

        try:
            new_view = ConfigView(self.bot, self.owner_id, self.module_slug, guild_id=self.guild_id)
            panel_embed = await build_panel(interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id))
            await interaction.message.edit(embed=panel_embed, view=new_view)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Select: Punicao Automatica
# ---------------------------------------------------------------------------

class PunishmentSelect(discord.ui.Select):
    def __init__(self, guild_id: int) -> None:
        self.guild_id = guild_id
        options = [
            discord.SelectOption(label="Remover Mensagem", value="delete",  description="Apaga a mensagem sem punir o membro."),
            discord.SelectOption(label="Aviso Automatico", value="warn",    description="Apaga a mensagem e emite um aviso ao membro."),
            discord.SelectOption(label="Silenciar Membro", value="timeout", description="Silencia temporariamente o membro."),
            discord.SelectOption(label="Expulsar Membro",  value="kick",    description="Expulsa o membro do servidor."),
            discord.SelectOption(label="Banir Membro",     value="ban",     description="Bane o membro permanentemente."),
        ]
        super().__init__(
            placeholder="Punicao Automatica — selecione uma opcao...",
            min_values=1, max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfiguracoesView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        cfg = _cfg(view.bot, self.guild_id)
        cfg["punishment"] = self.values[0]
        _save(view.bot)

        pun_labels = {
            "delete":  "Remover mensagem",
            "warn":    "Aviso automatico",
            "timeout": f"Silenciar ({cfg['timeout_duration']}s)",
            "kick":    "Expulsar membro",
            "ban":     "Banir membro",
        }
        await interaction.followup.send(
            embed=discord.Embed(
                title="Punicao Actualizada",
                description=f"A punicao automatica foi definida para **{pun_labels.get(self.values[0], self.values[0])}**.",
                color=0xFFFFFF,
            ),
            ephemeral=True,
        )

        try:
            new_view = ConfigView(view.bot, view.owner_id, view.module_slug, guild_id=self.guild_id)
            panel_embed = await build_panel(interaction.guild, view.bot, _fetch_config(view.bot, self.guild_id))
            await interaction.message.edit(embed=panel_embed, view=new_view)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Botao: Resetar
# ---------------------------------------------------------------------------

class ResetarButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Resetar", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ConfigView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        embed = discord.Embed(
            title="Confirmar Reset",
            description=(
                "Tem a certeza que deseja **resetar todas as configuracoes** do Filtro de Palavras?\n\n"
                "Esta accao ira:\n"
                "- Desativar o filtro\n"
                "- Remover todas as palavras bloqueadas\n"
                "- Remover todas as excepcoes\n"
                "- Limpar o canal de logs\n"
                "- Repor a punicao para Remover mensagem\n\n"
                "**Esta accao nao pode ser desfeita.**"
            ),
            color=0xFFFFFF,
        )
        await interaction.response.send_message(
            embed=embed,
            view=ConfirmResetView(view.bot, view.owner_id, view.module_slug, interaction.guild_id),
            ephemeral=True,
        )


class ConfirmResetView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild_id: int) -> None:
        super().__init__(timeout=30)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.guild_id = guild_id

    @discord.ui.button(label="Confirmar Reset", style=discord.ButtonStyle.danger)
    async def confirmar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)

        cfg = _cfg(self.bot, self.guild_id)
        for key, value in DEFAULTS.items():
            cfg[key] = value
        _save(self.bot)

        await interaction.followup.send(
            embed=discord.Embed(
                title="Reset Concluido",
                description="Todas as configuracoes do Filtro de Palavras foram repostas para os valores predefinidos.",
                color=0xFFFFFF,
            ),
            ephemeral=True,
        )

        try:
            new_view = ConfigView(self.bot, self.owner_id, self.module_slug, guild_id=self.guild_id)
            panel_embed = await build_panel(interaction.guild, self.bot, _fetch_config(self.bot, self.guild_id))
            await interaction.message.edit(embed=panel_embed, view=new_view)
        except Exception:
            pass

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancelar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_message(
            embed=discord.Embed(title="Reset Cancelado", description="Nenhuma configuracao foi alterada.", color=0xFFFFFF),
            ephemeral=True,
        )
        self.stop()


# ---------------------------------------------------------------------------
# Listener de mensagens
# Sem bypass automatico para admins — apenas as isencoes configuradas sao respeitadas.
# Todas as accoes sao executadas em paralelo para maxima velocidade.
# ---------------------------------------------------------------------------

class WordFilterListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return

        cfg = _cfg(self.bot, message.guild.id)

        if not cfg.get("enabled", False):
            return

        blocked_words: list[str] = cfg.get("blocked_words", [])
        if not blocked_words:
            return

        member = message.author
        if not isinstance(member, discord.Member):
            return

        # Apenas as isencoes explicitamente configuradas sao respeitadas.
        # Administradores e owners NAO sao automaticamente isentos.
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

        # Guardar conteudo antes de apagar
        message_content = message.content

        # Apagar a mensagem imediatamente — accao prioritaria
        asyncio.ensure_future(self._delete_message(message))

        # Executar punicao em paralelo com o log
        asyncio.ensure_future(
            self._apply_punishment(message, member, punishment, timeout_duration, detected)
        )

        # Registar no canal de logs em paralelo
        log_channel_id: int | None = cfg.get("log_channel_id")
        if log_channel_id:
            asyncio.ensure_future(
                self._send_log(message, member, detected, punishment, log_channel_id, message_content)
            )

    @staticmethod
    async def _delete_message(message: discord.Message) -> None:
        try:
            await message.delete()
        except (discord.Forbidden, discord.NotFound):
            pass

    @staticmethod
    async def _apply_punishment(
        message: discord.Message,
        member: discord.Member,
        punishment: str,
        timeout_duration: int,
        detected: str,
    ) -> None:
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
                await asyncio.gather(
                    member.timeout(
                        timedelta(seconds=timeout_duration),
                        reason=f"Filtro de palavras: '{detected}'",
                    ),
                    message.channel.send(
                        f"{member.mention} foi silenciado por {timeout_duration}s por linguagem proibida.",
                        delete_after=8,
                    ),
                )
            except (discord.Forbidden, discord.HTTPException):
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

    @staticmethod
    async def _send_log(
        message: discord.Message,
        member: discord.Member,
        detected: str,
        punishment: str,
        log_channel_id: int,
        message_content: str,
    ) -> None:
        log_ch = message.guild.get_channel(log_channel_id)
        if not log_ch or not isinstance(log_ch, discord.TextChannel):
            return

        pun_labels = {
            "delete":  "Remover mensagem",
            "warn":    "Aviso automatico",
            "timeout": "Silenciar membro",
            "kick":    "Expulsar membro",
            "ban":     "Banir membro",
        }

        log_embed = discord.Embed(
            title="Filtro de Palavras — Infraccao Detectada",
            color=0xFFFFFF,
            timestamp=message.created_at,
        )
        log_embed.add_field(name="Membro",            value=f"{member} ({member.id})",               inline=True)
        log_embed.add_field(name="Canal",             value=message.channel.mention,                  inline=True)
        log_embed.add_field(name="Palavra detectada", value=f"`{detected}`",                          inline=True)
        log_embed.add_field(name="Accao executada",   value=pun_labels.get(punishment, punishment),   inline=True)
        log_embed.add_field(name="Mensagem",          value=message_content[:500] or "(vazia)",       inline=False)

        if message.guild.me and message.guild.me.display_avatar:
            log_embed.set_thumbnail(url=message.guild.me.display_avatar.url)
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