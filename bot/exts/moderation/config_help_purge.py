from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import discord
from discord.ext import commands

from bot.utils.bot_permissions import action_has_custom_grants, can_use_action

# ─────────────────────────────────────────────────────────────
# Registro no menu central
# ─────────────────────────────────────────────────────────────
MENU_INFO = {
    "name": "Limpeza de Mensagens",
    "description": "Limpa mensagens de canais com filtros avancados.",
}

SECTION = "config_limpeza"
TITLE = "Limpeza de Mensagens"
DESCRIPTION = "Limpa mensagens de canais com filtros avancados."
DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "log_channel_id": None,
    "logs_enabled": True,
    "allowed_roles": [],
    "block_general": False,
}

# ─────────────────────────────────────────────────────────────
# Helpers de config
# ─────────────────────────────────────────────────────────────

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    section = bot.get_config_section(guild_id, SECTION)
    for key, value in DEFAULTS.items():
        if key not in section:
            section[key] = value
    bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


# ─────────────────────────────────────────────────────────────
# Panel builder
# ─────────────────────────────────────────────────────────────

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
):
    _ = config
    resolved_owner = owner_id or getattr(guild, "owner_id", None) or 0
    return _build_inicio_modulo(bot, guild, resolved_owner)


class ConfigView(discord.ui.View):
    """
    Vista propria do modulo.
    Nao herda do SectionConfigView para evitar o painel JSON cru.
    """

    def __init__(self, bot: Any, owner_id: int, module_slug: str) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug

    @discord.ui.button(label="Abrir Painel", style=discord.ButtonStyle.primary, row=0)
    async def abrir(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None:
            await interaction.response.send_message("Este painel precisa de um servidor.", ephemeral=True)
            return

        embed, view = _build_inicio_modulo(self.bot, interaction.guild, self.owner_id)
        await _update(interaction, embed, view)


# ═══════════════════════════════════════════════════════════════
# Estado de sessao por invocacao do painel
# ═══════════════════════════════════════════════════════════════

class LimpezaSession:
    """Armazena as opcoes escolhidas ate a confirmacao final."""

    def __init__(self) -> None:
        self.channels: list[discord.TextChannel] = []
        self.quantity: int | None = None
        self.filter_user: discord.Member | None = None
        self.filter_types: set[str] = set()
        self.filter_date_mode: str | None = None
        self.filter_date_before: datetime | None = None
        self.filter_date_after: datetime | None = None
        self.filter_words: list[str] = []

    def summary(self, guild_channels: list[discord.TextChannel]) -> str:
        canais = ", ".join(f"<#{c.id}>" for c in self.channels) if self.channels else "nenhum"
        qtd = str(self.quantity) if self.quantity else "todas"
        filtros: list[str] = []
        if self.filter_user:
            filtros.append(f"usuario: <@{self.filter_user.id}>")
        if self.filter_types:
            filtros.append("tipos: " + ", ".join(sorted(self.filter_types)))
        if self.filter_date_mode:
            if self.filter_date_mode == "antes" and self.filter_date_before:
                filtros.append(f"antes de {self.filter_date_before.strftime('%d/%m/%Y')}")
            elif self.filter_date_mode == "depois" and self.filter_date_after:
                filtros.append(f"depois de {self.filter_date_after.strftime('%d/%m/%Y')}")
            elif self.filter_date_mode == "entre":
                a = self.filter_date_after.strftime("%d/%m/%Y") if self.filter_date_after else "?"
                b = self.filter_date_before.strftime("%d/%m/%Y") if self.filter_date_before else "?"
                filtros.append(f"entre {a} e {b}")
        if self.filter_words:
            filtros.append("palavras: " + ", ".join(self.filter_words))
        return (
            f"**Canais:** {canais}\n"
            f"**Quantidade:** {qtd}\n"
            f"**Filtros:** {', '.join(filtros) if filtros else 'nenhum'}"
        )

    def matches(self, msg: discord.Message) -> bool:
        if self.filter_user and msg.author.id != self.filter_user.id:
            return False
        if self.filter_types:
            kind = _message_kind(msg)
            if kind not in self.filter_types:
                return False
        if self.filter_date_before and msg.created_at >= self.filter_date_before:
            return False
        if self.filter_date_after and msg.created_at <= self.filter_date_after:
            return False
        if self.filter_words:
            content_lower = msg.content.lower()
            if not any(w.lower() in content_lower for w in self.filter_words):
                return False
        return True


def _message_kind(msg: discord.Message) -> str:
    if msg.author.bot:
        return "bots"
    if msg.attachments and any(
        a.content_type and a.content_type.startswith("image") for a in msg.attachments
    ):
        return "imagens"
    if msg.embeds or any(url in msg.content for url in ("http://", "https://")):
        return "links"
    return "texto"


# ═══════════════════════════════════════════════════════════════
# Helpers de embed / view
# ═══════════════════════════════════════════════════════════════

async def _update(interaction: discord.Interaction, embed: discord.Embed, view: discord.ui.View) -> None:
    try:
        if interaction.response.is_done():
            if interaction.message is not None:
                await interaction.message.edit(embed=embed, view=view)
            else:
                await interaction.followup.send(embed=embed, view=view, ephemeral=True)
            return

        if interaction.type == discord.InteractionType.component and interaction.message is not None:
            await interaction.response.edit_message(embed=embed, view=view)
            return

        await interaction.response.defer()
        if interaction.message is not None:
            await interaction.message.edit(embed=embed, view=view)
        else:
            try:
                await interaction.edit_original_response(embed=embed, view=view)
            except Exception:
                await interaction.followup.send(embed=embed, view=view, ephemeral=True)

    except Exception:
        if interaction.message is not None:
            try:
                await interaction.message.edit(embed=embed, view=view)
            except Exception:
                pass


async def _send_panel(ctx: commands.Context, embed: discord.Embed, view: discord.ui.View) -> None:
    if ctx.interaction:
        if ctx.interaction.response.is_done():
            await ctx.interaction.followup.send(embed=embed, view=view, ephemeral=True)
        else:
            await ctx.interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        return

    await ctx.send(embed=embed, view=view)


# ═══════════════════════════════════════════════════════════════
# Modals
# ═══════════════════════════════════════════════════════════════

class MencaoModal(discord.ui.Modal):
    resposta: discord.ui.TextInput

    def __init__(self, titulo: str, label: str, placeholder: str, callback_fn):
        super().__init__(title=titulo)
        self.resposta = discord.ui.TextInput(
            label=label,
            placeholder=placeholder,
            required=True,
            max_length=200,
        )
        self.add_item(self.resposta)
        self._cb = callback_fn

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self._cb(interaction, self.resposta.value.strip())


class PalavraModal(discord.ui.Modal):
    palavra: discord.ui.TextInput

    def __init__(self, callback_fn):
        super().__init__(title="Adicionar Palavra-Chave")
        self.palavra = discord.ui.TextInput(
            label="Palavra",
            placeholder="Digite a palavra ou frase",
            required=True,
            max_length=100,
        )
        self.add_item(self.palavra)
        self._cb = callback_fn

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self._cb(interaction, self.palavra.value.strip())


class RemoverPalavraModal(discord.ui.Modal):
    palavra: discord.ui.TextInput

    def __init__(self, callback_fn):
        super().__init__(title="Remover Palavra-Chave")
        self.palavra = discord.ui.TextInput(
            label="Palavra",
            placeholder="Digite a palavra a remover",
            required=True,
            max_length=100,
        )
        self.add_item(self.palavra)
        self._cb = callback_fn

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self._cb(interaction, self.palavra.value.strip())


class DataModal(discord.ui.Modal):
    data_input: discord.ui.TextInput

    def __init__(self, titulo: str, callback_fn):
        super().__init__(title=titulo)
        self.data_input = discord.ui.TextInput(
            label="Data (DD/MM/AAAA)",
            placeholder="Ex: 25/12/2024",
            required=True,
            max_length=10,
        )
        self.add_item(self.data_input)
        self._cb = callback_fn

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.data_input.value.strip()
        try:
            dt = datetime.strptime(raw, "%d/%m/%Y").replace(tzinfo=timezone.utc)
        except ValueError:
            await interaction.response.send_message(
                "Data invalida. Use o formato DD/MM/AAAA.",
                ephemeral=True,
            )
            return
        await self._cb(interaction, dt)


# ─────────────────────────────────────────────────────────────
# Helpers de parsing de mencoes
# ─────────────────────────────────────────────────────────────

def _parse_channel(guild: discord.Guild, text: str) -> discord.TextChannel | None:
    text = text.strip().lstrip("<#").rstrip(">")
    try:
        ch = guild.get_channel(int(text))
        return ch if isinstance(ch, discord.TextChannel) else None
    except (ValueError, AttributeError):
        return None


def _parse_member(guild: discord.Guild, text: str) -> discord.Member | None:
    text = text.strip().lstrip("<@!").lstrip("<@").rstrip(">")
    try:
        return guild.get_member(int(text))
    except (ValueError, AttributeError):
        return None


def _parse_role(guild: discord.Guild, text: str) -> discord.Role | None:
    text = text.strip().lstrip("<@&").rstrip(">")
    try:
        return guild.get_role(int(text))
    except (ValueError, AttributeError):
        return None


# ═══════════════════════════════════════════════════════════════
# MENU PRINCIPAL
# ═══════════════════════════════════════════════════════════════

def _build_inicio_modulo(bot: Any, guild: discord.Guild, owner_id: int):
    cfg = _cfg(bot, guild.id)
    session = LimpezaSession()

    enabled = cfg.get("enabled", True)
    logs_enabled = cfg.get("logs_enabled", True)
    log_id = cfg.get("log_channel_id")

    embed = discord.Embed(
        title="Limpeza de Mensagens",
        description="",
        color=0x2ECC71 if enabled else 0xE74C3C,
    )

    estado_txt = "Ativo" if enabled else "Inativo"
    logs_txt = "Ativos" if logs_enabled else "Desativados"
    canal_txt = f"<#{log_id}>" if log_id else "Nao definido"

    embed.add_field(
        name="Informações Gerais",
        value=(
            f"**Estado:** {estado_txt}\n"
            f"**Logs:** {logs_txt}\n"
            f"**Canal de logs:** {canal_txt}"
        ),
        inline=False,
    )

    embed.add_field(
        name="<:info:1513674628629794889> Observações",
        value="Use os botões abaixo para abrir a configuração completa."
      "Acesse o painel de exclusão avançada para limpar o chat."
      "Aplique filtros para remover spam, flood e poluição visual instantaneamente."
      "Garanta um ambiente legível e agradável para a comunidade.",
        inline=False,
    )
    
    embed.set_footer(text="Limpeza de Mensagens | OrionBot")

    return embed, MenuPrincipalView(bot, session, owner_id)


def _build_menu_principal(bot, session, owner_id, guild_id: int | None = None):
    enabled = True
    log_canal = "Nao definido"
    cargos_txt = "Apenas administradores serao autorizados"
    logs_ativo = True

    if guild_id:
        cfg = _cfg(bot, guild_id)
        enabled = cfg.get("enabled", True)
        logs_ativo = cfg.get("logs_enabled", True)
        log_id = cfg.get("log_channel_id")
        log_canal = f"<#{log_id}>" if log_id else "Nao definido"
        roles = cfg.get("allowed_roles", [])
        if roles:
            cargos_txt = ", ".join(f"<@&{r}>" for r in roles)

    cor = 0x2ECC71 if enabled else 0xE74C3C
    status_label = "<a:38899greenloading:1513667812088873073>" if enabled else "<a:31830redloading:1513667612230418494>"

    embed = discord.Embed(
        title="Limpeza de Mensagens",
        description=(
            "Painel central de limpeza com filtros, permissoes e logs.\n"
            "Defina canais, quantidade e criterios antes de executar."
        ),
        color=cor,
    )

    embed.add_field(
        name="Visão Geral",
        value=(
            f"**Estado do sistema:** {status_label}\n"
            f"**Canal de logs:** {log_canal}\n"
            f"**Logs:** {'Ativos' if logs_ativo else 'Inativos'}\n"
            f"**Cargos autorizados:** {cargos_txt}"
        ),
        inline=False,
    )

    if session.channels or session.quantity or session.filter_user or session.filter_types or session.filter_words or session.filter_date_mode:
        canais_txt = ", ".join(f"<#{c.id}>" for c in session.channels) if session.channels else "Nenhum"
        qtd_txt = str(session.quantity) if session.quantity else "Todas"

        filtros: list[str] = []
        if session.filter_user:
            filtros.append(f"Usuario: <@{session.filter_user.id}>")
        if session.filter_types:
            filtros.append("Tipos: " + ", ".join(sorted(session.filter_types)))
        if session.filter_date_mode:
            if session.filter_date_mode == "antes" and session.filter_date_before:
                filtros.append(f"Antes de {session.filter_date_before.strftime('%d/%m/%Y')}")
            elif session.filter_date_mode == "depois" and session.filter_date_after:
                filtros.append(f"Depois de {session.filter_date_after.strftime('%d/%m/%Y')}")
            elif session.filter_date_mode == "entre":
                a = session.filter_date_after.strftime("%d/%m/%Y") if session.filter_date_after else "?"
                b = session.filter_date_before.strftime("%d/%m/%Y") if session.filter_date_before else "?"
                filtros.append(f"Entre {a} e {b}")
        if session.filter_words:
            filtros.append("Palavras: " + ", ".join(session.filter_words))

        embed.add_field(
            name="Configuracao da sessao",
            value=(
                f"**Canais:** {canais_txt}\n"
                f"**Quantidade:** {qtd_txt}\n"
                f"**Filtros:** {', '.join(filtros) if filtros else 'Nenhum'}"
            ),
            inline=False,
        )
    else:
        embed.add_field(
            name="Configuracao da sessao",
            value="Nenhuma configuracao definida. Use os botoes abaixo para configurar.",
            inline=False,
        )

    embed.add_field(
        name="Acoes disponiveis",
        value=(
            "**Configuracoes:** ajustar canais, quantidade e filtros.\n"
            "**Permissoes:** definir quem pode usar o sistema.\n"
            "**Logs:** configurar canal e historico.\n"
            "**Iniciar Limpeza:** abrir a confirmacao final."
        ),
        inline=False,
    )

    embed.set_footer(text="Limpeza de Mensagens | NexusBot")
    return embed, MenuPrincipalView(bot, session, owner_id)


class MenuPrincipalView(discord.ui.View):
    """
    Layout dos botoes:
    Row 0: [Configuracoes] [Permissoes] [Logs]
    Row 1: [Iniciar Limpeza] [Ativar / Desativar] [Fechar]
    """

    def __init__(self, bot: Any, session: LimpezaSession, owner_id: int):
        super().__init__(timeout=300)
        self.bot = bot
        self.session = session
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id

    # ── Row 0 ───────────────────────────────────────────────
    @discord.ui.button(label="Configuracoes", style=discord.ButtonStyle.secondary, row=0)
    async def configuracoes(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed, view = _build_configuracoes(self.bot, self.session, self.owner_id)
        await _update(interaction, embed, view)

    @discord.ui.button(label="Permissoes", style=discord.ButtonStyle.secondary, row=0)
    async def permissoes(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed, view = _build_permissoes(self.bot, self.session, self.owner_id, interaction.guild)
        await _update(interaction, embed, view)

    @discord.ui.button(label="Logs", style=discord.ButtonStyle.secondary, row=0)
    async def logs(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed, view = _build_logs(self.bot, self.session, self.owner_id, interaction.guild)
        await _update(interaction, embed, view)

    # ── Row 1 ───────────────────────────────────────────────
    @discord.ui.button(label="Iniciar Limpeza", style=discord.ButtonStyle.primary, row=1)
    async def iniciar(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed, view = _build_confirmacao(self.bot, self.session, self.owner_id, interaction.guild)
        await _update(interaction, embed, view)

    @discord.ui.button(label="Ativar / Desativar", style=discord.ButtonStyle.secondary, row=1)
    async def toggle_enabled(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = _cfg(self.bot, interaction.guild.id)
        cfg["enabled"] = not cfg.get("enabled", True)
        _save(self.bot)
        embed, view = _build_menu_principal(self.bot, self.session, self.owner_id, interaction.guild.id)
        await _update(interaction, embed, view)

    @discord.ui.button(label="Fechar", style=discord.ButtonStyle.danger, row=1)
    async def fechar(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            await interaction.message.delete()
        except Exception:
            pass
        self.stop()


# ─────────────────────────────────────────────────────────────
# CONFIGURACOES
# ─────────────────────────────────────────────────────────────

def _build_configuracoes(bot, session, owner_id):
    canais_txt = ", ".join(f"<#{c.id}>" for c in session.channels) if session.channels else "Nenhum"
    qtd_txt = str(session.quantity) if session.quantity else "Todas"

    filtros: list[str] = []
    if session.filter_user:
        filtros.append(f"Usuario: <@{session.filter_user.id}>")
    if session.filter_types:
        filtros.append("Tipos: " + ", ".join(sorted(session.filter_types)))
    if session.filter_date_mode:
        filtros.append(f"Data: {session.filter_date_mode}")
    if session.filter_words:
        filtros.append("Palavras: " + ", ".join(session.filter_words))

    embed = discord.Embed(
        title="Configuracoes de Limpeza",
        description="Ajuste canal, quantidade e filtros antes de executar.",
        color=0x5865F2,
    )
    embed.add_field(name="Canais selecionados", value=canais_txt, inline=True)
    embed.add_field(name="Quantidade", value=qtd_txt, inline=True)
    embed.add_field(
        name="Filtros ativos",
        value="\n".join(filtros) if filtros else "Nenhum",
        inline=False,
    )
    embed.set_footer(text="Limpeza de Mensagens | OrionBot")
    return embed, ConfiguracoesView(bot, session, owner_id)


class ConfiguracoesView(discord.ui.View):
    """
    Layout dos botoes:
    Row 0: [Canal] [Multiplos Canais] [Quantidade]
    Row 1: [Filtros] [Voltar]
    """

    def __init__(self, bot, session, owner_id):
        super().__init__(timeout=300)
        self.bot = bot
        self.session = session
        self.owner_id = owner_id

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    # ── Row 0 ───────────────────────────────────────────────
    @discord.ui.button(label="Canal", style=discord.ButtonStyle.secondary, row=0)
    async def canal(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_selecionar_canal(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)

    @discord.ui.button(label="Multiplos Canais", style=discord.ButtonStyle.secondary, row=0)
    async def multiplos(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_multiplos_canais(self.bot, self.session, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Quantidade", style=discord.ButtonStyle.secondary, row=0)
    async def quantidade(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_quantidade(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)

    # ── Row 1 ───────────────────────────────────────────────
    @discord.ui.button(label="Filtros", style=discord.ButtonStyle.secondary, row=1)
    async def filtros(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_filtros(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_menu_principal(self.bot, self.session, self.owner_id, i.guild.id)
        await _update(i, embed, view)


# ─────────────────────────────────────────────────────────────
# SELECIONAR CANAL
# ─────────────────────────────────────────────────────────────

def _build_selecionar_canal(bot, session, owner_id):
    canal_atual = f"<#{session.channels[0].id}>" if session.channels else "Nenhum"
    embed = discord.Embed(
        title="Selecionar Canal",
        description=(
            "Mencione o canal no chat com #canal e o bot vai capturar automaticamente.\n\n"
            f"Canal atual: **{canal_atual}**"
        ),
        color=0x5865F2,
    )
    embed.set_footer(text="Limpeza de Mensagens | OrionBot")
    return embed, SelecionarCanalView(bot, session, owner_id)


class SelecionarCanalView(discord.ui.View):
    """
    Layout dos botoes:
    Row 0: [Escolher Canal (mencionar)] [Canal Atual]
    Row 1: [Voltar]
    """

    def __init__(self, bot, session, owner_id):
        super().__init__(timeout=300)
        self.bot = bot
        self.session = session
        self.owner_id = owner_id

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    # ── Row 0 ───────────────────────────────────────────────
    @discord.ui.button(label="Escolher Canal (mencionar)", style=discord.ButtonStyle.secondary, row=0)
    async def escolher(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter: discord.Interaction, texto: str):
            ch = _parse_channel(inter.guild, texto)
            if ch is None:
                await inter.response.send_message(
                    "Canal nao encontrado. Mencione com #canal.",
                    ephemeral=True,
                )
                return
            self.session.channels = [ch]
            embed = discord.Embed(
                title="Selecionar Canal",
                description=f"Canal selecionado: <#{ch.id}>",
                color=0x2ECC71,
            )
            embed.set_footer(text="Limpeza de Mensagens | OrionBot")
            await _update(inter, embed, SelecionarCanalView(self.bot, self.session, self.owner_id))

        modal = MencaoModal(
            titulo="Escolher Canal",
            label="Mencione o canal",
            placeholder="#geral ou cole o ID",
            callback_fn=cb,
        )
        await i.response.send_modal(modal)

    @discord.ui.button(label="Canal Atual", style=discord.ButtonStyle.secondary, row=0)
    async def atual(self, i: discord.Interaction, b: discord.ui.Button):
        ch = i.channel
        if not isinstance(ch, discord.TextChannel):
            await i.response.send_message("Esse canal nao pode ser usado.", ephemeral=True)
            return

        self.session.channels = [ch]
        embed = discord.Embed(
            title="Selecionar Canal",
            description=f"Canal selecionado: <#{ch.id}>",
            color=0x2ECC71,
        )
        embed.set_footer(text="Limpeza de Mensagens | OrionBot")
        await _update(i, embed, SelecionarCanalView(self.bot, self.session, self.owner_id))

    # ── Row 1 ───────────────────────────────────────────────
    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_configuracoes(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)


# ─────────────────────────────────────────────────────────────
# MULTIPLOS CANAIS
# ─────────────────────────────────────────────────────────────

def _build_multiplos_canais(bot, session, owner_id, guild):
    lista = "\n".join(f"<#{c.id}>" for c in session.channels) if session.channels else "Nenhum canal adicionado."
    embed = discord.Embed(
        title="Multiplos Canais",
        description=f"Total: **{len(session.channels)}** canal(is) selecionado(s).",
        color=0x5865F2,
    )
    embed.add_field(name="Canais na lista", value=lista, inline=False)
    embed.set_footer(text="Limpeza de Mensagens | OrionBot")
    return embed, MultiplosCanaisView(bot, session, owner_id)


class MultiplosCanaisView(discord.ui.View):
    """
    Layout dos botoes:
    Row 0: [Adicionar Canal] [Remover Canal] [Ver Lista]
    Row 1: [Limpar Todos] [Voltar]
    """

    def __init__(self, bot, session, owner_id):
        super().__init__(timeout=300)
        self.bot = bot
        self.session = session
        self.owner_id = owner_id

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    # ── Row 0 ───────────────────────────────────────────────
    @discord.ui.button(label="Adicionar Canal", style=discord.ButtonStyle.success, row=0)
    async def adicionar(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter: discord.Interaction, texto: str):
            ch = _parse_channel(inter.guild, texto)
            if ch is None:
                await inter.response.send_message("Canal nao encontrado.", ephemeral=True)
                return
            if ch not in self.session.channels:
                self.session.channels.append(ch)
            embed, view = _build_multiplos_canais(self.bot, self.session, self.owner_id, inter.guild)
            await _update(inter, embed, view)

        await i.response.send_modal(
            MencaoModal("Adicionar Canal", "Mencione o canal", "#canal ou ID", cb)
        )

    @discord.ui.button(label="Remover Canal", style=discord.ButtonStyle.danger, row=0)
    async def remover(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter: discord.Interaction, texto: str):
            ch = _parse_channel(inter.guild, texto)
            if ch and ch in self.session.channels:
                self.session.channels.remove(ch)
            embed, view = _build_multiplos_canais(self.bot, self.session, self.owner_id, inter.guild)
            await _update(inter, embed, view)

        await i.response.send_modal(
            MencaoModal("Remover Canal", "Mencione o canal", "#canal ou ID", cb)
        )

    @discord.ui.button(label="Ver Lista", style=discord.ButtonStyle.secondary, row=0)
    async def ver(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_multiplos_canais(self.bot, self.session, self.owner_id, i.guild)
        await _update(i, embed, view)

    # ── Row 1 ───────────────────────────────────────────────
    @discord.ui.button(label="Limpar Todos", style=discord.ButtonStyle.danger, row=1)
    async def limpar(self, i: discord.Interaction, b: discord.ui.Button):
        self.session.channels = []
        embed, view = _build_multiplos_canais(self.bot, self.session, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_configuracoes(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)


# ─────────────────────────────────────────────────────────────
# QUANTIDADE
# ─────────────────────────────────────────────────────────────

def _build_quantidade(bot, session, owner_id):
    atual = str(session.quantity) if session.quantity else "Todas"
    embed = discord.Embed(
        title="Quantidade de Mensagens",
        description=f"Selecione quantas mensagens apagar.\nAtual: **{atual}**",
        color=0x5865F2,
    )
    embed.set_footer(text="Limpeza de Mensagens | OrionBot")
    return embed, QuantidadeView(bot, session, owner_id)


class QuantidadeView(discord.ui.View):
    """
    Layout dos botoes:
    Row 0: [10] [25] [50] [100]
    Row 1: [Todas] [Voltar]
    """

    def __init__(self, bot, session, owner_id):
        super().__init__(timeout=300)
        self.bot = bot
        self.session = session
        self.owner_id = owner_id

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    async def _set(self, i: discord.Interaction, qtd: int | None):
        self.session.quantity = qtd
        embed, view = _build_quantidade(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)

    # ── Row 0 ───────────────────────────────────────────────
    @discord.ui.button(label="10", style=discord.ButtonStyle.secondary, row=0)
    async def q10(self, i: discord.Interaction, b: discord.ui.Button):
        await self._set(i, 10)

    @discord.ui.button(label="25", style=discord.ButtonStyle.secondary, row=0)
    async def q25(self, i: discord.Interaction, b: discord.ui.Button):
        await self._set(i, 25)

    @discord.ui.button(label="50", style=discord.ButtonStyle.secondary, row=0)
    async def q50(self, i: discord.Interaction, b: discord.ui.Button):
        await self._set(i, 50)

    @discord.ui.button(label="100", style=discord.ButtonStyle.secondary, row=0)
    async def q100(self, i: discord.Interaction, b: discord.ui.Button):
        await self._set(i, 100)

    # ── Row 1 ───────────────────────────────────────────────
    @discord.ui.button(label="Todas", style=discord.ButtonStyle.secondary, row=1)
    async def todas(self, i: discord.Interaction, b: discord.ui.Button):
        await self._set(i, None)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_configuracoes(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)


# ─────────────────────────────────────────────────────────────
# FILTROS
# ─────────────────────────────────────────────────────────────

def _build_filtros(bot, session, owner_id):
    ativos: list[str] = []
    if session.filter_user:
        ativos.append(f"Usuario: <@{session.filter_user.id}>")
    if session.filter_types:
        ativos.append("Tipos: " + ", ".join(sorted(session.filter_types)))
    if session.filter_date_mode:
        ativos.append(f"Data: {session.filter_date_mode}")
    if session.filter_words:
        ativos.append("Palavras: " + ", ".join(session.filter_words))
    desc = "\n".join(ativos) if ativos else "Nenhum filtro ativo."
    embed = discord.Embed(
        title="Filtros de Limpeza",
        description=desc,
        color=0x5865F2,
    )
    embed.set_footer(text="Limpeza de Mensagens | OrionBot")
    return embed, FiltrosView(bot, session, owner_id)


class FiltrosView(discord.ui.View):
    """
    Layout dos botoes:
    Row 0: [Por Usuario] [Por Tipo] [Por Data]
    Row 1: [Por Conteudo] [Voltar]
    """

    def __init__(self, bot, session, owner_id):
        super().__init__(timeout=300)
        self.bot = bot
        self.session = session
        self.owner_id = owner_id

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    # ── Row 0 ───────────────────────────────────────────────
    @discord.ui.button(label="Por Usuario", style=discord.ButtonStyle.secondary, row=0)
    async def usuario(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_filtro_usuario(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)

    @discord.ui.button(label="Por Tipo", style=discord.ButtonStyle.secondary, row=0)
    async def tipo(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_filtro_tipo(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)

    @discord.ui.button(label="Por Data", style=discord.ButtonStyle.secondary, row=0)
    async def data(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_filtro_data(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)

    # ── Row 1 ───────────────────────────────────────────────
    @discord.ui.button(label="Por Conteudo", style=discord.ButtonStyle.secondary, row=1)
    async def conteudo(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_filtro_conteudo(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_configuracoes(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)


# ─────────────────────────────────────────────────────────────
# FILTRO POR USUARIO
# ─────────────────────────────────────────────────────────────

def _build_filtro_usuario(bot, session, owner_id):
    atual = f"<@{session.filter_user.id}>" if session.filter_user else "Nenhum"
    embed = discord.Embed(
        title="Filtro por Usuario",
        description=(
            "Mencione o usuario no chat com @usuario para definir o filtro.\n"
            f"Atual: {atual}"
        ),
        color=0x5865F2,
    )
    embed.set_footer(text="Limpeza de Mensagens | OrionBot")
    return embed, FiltroUsuarioView(bot, session, owner_id)


class FiltroUsuarioView(discord.ui.View):
    """
    Layout dos botoes:
    Row 0: [Definir Usuario] [Remover Filtro]
    Row 1: [Voltar]
    """

    def __init__(self, bot, session, owner_id):
        super().__init__(timeout=300)
        self.bot = bot
        self.session = session
        self.owner_id = owner_id

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    # ── Row 0 ───────────────────────────────────────────────
    @discord.ui.button(label="Definir Usuario", style=discord.ButtonStyle.secondary, row=0)
    async def definir(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter: discord.Interaction, texto: str):
            member = _parse_member(inter.guild, texto)
            if member is None:
                await inter.response.send_message(
                    "Usuario nao encontrado. Mencione com @usuario.",
                    ephemeral=True,
                )
                return
            self.session.filter_user = member
            embed, view = _build_filtro_usuario(self.bot, self.session, self.owner_id)
            await _update(inter, embed, view)

        await i.response.send_modal(
            MencaoModal("Definir Usuario", "Mencione o usuario", "@usuario ou ID", cb)
        )

    @discord.ui.button(label="Remover Filtro", style=discord.ButtonStyle.danger, row=0)
    async def remover(self, i: discord.Interaction, b: discord.ui.Button):
        self.session.filter_user = None
        embed, view = _build_filtro_usuario(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)

    # ── Row 1 ───────────────────────────────────────────────
    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_filtros(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)


# ─────────────────────────────────────────────────────────────
# FILTRO POR TIPO
# ─────────────────────────────────────────────────────────────

def _build_filtro_tipo(bot, session, owner_id):
    ativos = ", ".join(sorted(session.filter_types)) if session.filter_types else "Nenhum"
    embed = discord.Embed(
        title="Tipo de Mensagem",
        description=f"Selecione os tipos. Ativos: **{ativos}**",
        color=0x5865F2,
    )
    embed.set_footer(text="Limpeza de Mensagens | OrionBot")
    return embed, FiltroTipoView(bot, session, owner_id)


class FiltroTipoView(discord.ui.View):
    """
    Layout dos botoes:
    Row 0: [Links] [Imagens] [Bots]
    Row 1: [Texto Puro] [Voltar]
    """

    def __init__(self, bot, session, owner_id):
        super().__init__(timeout=300)
        self.bot = bot
        self.session = session
        self.owner_id = owner_id

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    async def _toggle(self, i: discord.Interaction, kind: str):
        if kind in self.session.filter_types:
            self.session.filter_types.discard(kind)
        else:
            self.session.filter_types.add(kind)
        embed, view = _build_filtro_tipo(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)

    # ── Row 0 ───────────────────────────────────────────────
    @discord.ui.button(label="Links", style=discord.ButtonStyle.secondary, row=0)
    async def links(self, i: discord.Interaction, b: discord.ui.Button):
        await self._toggle(i, "links")

    @discord.ui.button(label="Imagens", style=discord.ButtonStyle.secondary, row=0)
    async def imagens(self, i: discord.Interaction, b: discord.ui.Button):
        await self._toggle(i, "imagens")

    @discord.ui.button(label="Bots", style=discord.ButtonStyle.secondary, row=0)
    async def bots(self, i: discord.Interaction, b: discord.ui.Button):
        await self._toggle(i, "bots")

    # ── Row 1 ───────────────────────────────────────────────
    @discord.ui.button(label="Texto Puro", style=discord.ButtonStyle.secondary, row=1)
    async def texto(self, i: discord.Interaction, b: discord.ui.Button):
        await self._toggle(i, "texto")

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_filtros(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)


# ─────────────────────────────────────────────────────────────
# FILTRO POR DATA
# ─────────────────────────────────────────────────────────────

def _build_filtro_data(bot, session, owner_id):
    modo = session.filter_date_mode or "nenhum"
    a = session.filter_date_after.strftime("%d/%m/%Y") if session.filter_date_after else "---"
    b = session.filter_date_before.strftime("%d/%m/%Y") if session.filter_date_before else "---"
    embed = discord.Embed(
        title="Filtro por Data",
        description=f"Modo: **{modo}**\nApos: {a}  |  Antes: {b}",
        color=0x5865F2,
    )
    embed.set_footer(text="Limpeza de Mensagens | OrionBot")
    return embed, FiltroDataView(bot, session, owner_id)


class FiltroDataView(discord.ui.View):
    """
    Layout dos botoes:
    Row 0: [Antes de] [Depois de] [Entre Datas]
    Row 1: [Remover Filtro] [Voltar]
    """

    def __init__(self, bot, session, owner_id):
        super().__init__(timeout=300)
        self.bot = bot
        self.session = session
        self.owner_id = owner_id

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    # ── Row 0 ───────────────────────────────────────────────
    @discord.ui.button(label="Antes de", style=discord.ButtonStyle.secondary, row=0)
    async def antes(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter: discord.Interaction, dt: datetime):
            self.session.filter_date_mode = "antes"
            self.session.filter_date_before = dt
            embed, view = _build_filtro_data(self.bot, self.session, self.owner_id)
            await _update(inter, embed, view)

        await i.response.send_modal(DataModal("Antes de (data limite)", cb))

    @discord.ui.button(label="Depois de", style=discord.ButtonStyle.secondary, row=0)
    async def depois(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter: discord.Interaction, dt: datetime):
            self.session.filter_date_mode = "depois"
            self.session.filter_date_after = dt
            embed, view = _build_filtro_data(self.bot, self.session, self.owner_id)
            await _update(inter, embed, view)

        await i.response.send_modal(DataModal("Depois de (data inicial)", cb))

    @discord.ui.button(label="Entre Datas", style=discord.ButtonStyle.secondary, row=0)
    async def entre(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb_inicio(inter: discord.Interaction, dt: datetime):
            self.session.filter_date_after = dt
            self.session.filter_date_mode = "entre"

            async def cb_fim(inter2: discord.Interaction, dt2: datetime):
                self.session.filter_date_before = dt2
                embed, view = _build_filtro_data(self.bot, self.session, self.owner_id)
                await _update(inter2, embed, view)

            await inter.response.send_modal(DataModal("Data final (Entre Datas)", cb_fim))

        await i.response.send_modal(DataModal("Data inicial (Entre Datas)", cb_inicio))

    # ── Row 1 ───────────────────────────────────────────────
    @discord.ui.button(label="Remover Filtro", style=discord.ButtonStyle.danger, row=1)
    async def remover(self, i: discord.Interaction, b: discord.ui.Button):
        self.session.filter_date_mode = None
        self.session.filter_date_before = None
        self.session.filter_date_after = None
        embed, view = _build_filtro_data(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_filtros(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)


# ─────────────────────────────────────────────────────────────
# FILTRO POR CONTEUDO
# ─────────────────────────────────────────────────────────────

def _build_filtro_conteudo(bot, session, owner_id):
    lista = ", ".join(session.filter_words) if session.filter_words else "Nenhuma"
    embed = discord.Embed(
        title="Filtro por Conteudo",
        description=f"Palavras-chave ativas: **{lista}**",
        color=0x5865F2,
    )
    embed.set_footer(text="Limpeza de Mensagens | OrionBot")
    return embed, FiltroConteudoView(bot, session, owner_id)


class FiltroConteudoView(discord.ui.View):
    """
    Layout dos botoes:
    Row 0: [Adicionar Palavra] [Remover Palavra] [Lista Atual]
    Row 1: [Limpar Filtros] [Voltar]
    """

    def __init__(self, bot, session, owner_id):
        super().__init__(timeout=300)
        self.bot = bot
        self.session = session
        self.owner_id = owner_id

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    # ── Row 0 ───────────────────────────────────────────────
    @discord.ui.button(label="Adicionar Palavra", style=discord.ButtonStyle.success, row=0)
    async def adicionar(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter: discord.Interaction, palavra: str):
            if palavra and palavra not in self.session.filter_words:
                self.session.filter_words.append(palavra)
            embed, view = _build_filtro_conteudo(self.bot, self.session, self.owner_id)
            await _update(inter, embed, view)

        await i.response.send_modal(PalavraModal(cb))

    @discord.ui.button(label="Remover Palavra", style=discord.ButtonStyle.danger, row=0)
    async def remover(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter: discord.Interaction, palavra: str):
            if palavra in self.session.filter_words:
                self.session.filter_words.remove(palavra)
            embed, view = _build_filtro_conteudo(self.bot, self.session, self.owner_id)
            await _update(inter, embed, view)

        await i.response.send_modal(RemoverPalavraModal(cb))

    @discord.ui.button(label="Lista Atual", style=discord.ButtonStyle.secondary, row=0)
    async def ver(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_filtro_conteudo(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)

    # ── Row 1 ───────────────────────────────────────────────
    @discord.ui.button(label="Limpar Filtros", style=discord.ButtonStyle.danger, row=1)
    async def limpar(self, i: discord.Interaction, b: discord.ui.Button):
        self.session.filter_words = []
        embed, view = _build_filtro_conteudo(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_filtros(self.bot, self.session, self.owner_id)
        await _update(i, embed, view)


# ─────────────────────────────────────────────────────────────
# PERMISSOES
# ─────────────────────────────────────────────────────────────

def _build_permissoes(bot, session, owner_id, guild):
    cfg = _cfg(bot, guild.id)
    roles = cfg.get("allowed_roles", [])
    lista = "\n".join(f"<@&{r}>" for r in roles) if roles else "Nenhum cargo autorizado (somente administradores)."
    bloqueado = "Sim" if cfg.get("block_general") else "Nao"

    embed = discord.Embed(title="Permissoes do Sistema", color=0x5865F2)
    embed.add_field(name="Cargos autorizados", value=lista, inline=False)
    embed.add_field(name="Uso geral bloqueado", value=bloqueado, inline=True)
    embed.set_footer(text="Limpeza de Mensagens | OrionBot")
    return embed, PermissoesView(bot, session, owner_id, guild)


class PermissoesView(discord.ui.View):
    """
    Layout dos botoes:
    Row 0: [Adicionar Cargo] [Remover Cargo] [Ver Cargos]
    Row 1: [Bloquear Uso Geral] [Voltar]
    """

    def __init__(self, bot, session, owner_id, guild):
        super().__init__(timeout=300)
        self.bot = bot
        self.session = session
        self.owner_id = owner_id
        self.guild = guild

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    # ── Row 0 ───────────────────────────────────────────────
    @discord.ui.button(label="Adicionar Cargo", style=discord.ButtonStyle.success, row=0)
    async def adicionar(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter: discord.Interaction, texto: str):
            role = _parse_role(inter.guild, texto)
            if role is None:
                await inter.response.send_message(
                    "Cargo nao encontrado. Mencione com @cargo.",
                    ephemeral=True,
                )
                return
            cfg = _cfg(self.bot, inter.guild.id)
            if role.id not in cfg["allowed_roles"]:
                cfg["allowed_roles"].append(role.id)
                _save(self.bot)
            embed, view = _build_permissoes(self.bot, self.session, self.owner_id, inter.guild)
            await _update(inter, embed, view)

        await i.response.send_modal(
            MencaoModal("Adicionar Cargo", "Mencione o cargo", "@Moderador ou ID", cb)
        )

    @discord.ui.button(label="Remover Cargo", style=discord.ButtonStyle.danger, row=0)
    async def remover(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter: discord.Interaction, texto: str):
            role = _parse_role(inter.guild, texto)
            if role:
                cfg = _cfg(self.bot, inter.guild.id)
                cfg["allowed_roles"] = [r for r in cfg["allowed_roles"] if r != role.id]
                _save(self.bot)
            embed, view = _build_permissoes(self.bot, self.session, self.owner_id, inter.guild)
            await _update(inter, embed, view)

        await i.response.send_modal(
            MencaoModal("Remover Cargo", "Mencione o cargo", "@Moderador ou ID", cb)
        )

    @discord.ui.button(label="Ver Cargos", style=discord.ButtonStyle.secondary, row=0)
    async def ver(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_permissoes(self.bot, self.session, self.owner_id, i.guild)
        await _update(i, embed, view)

    # ── Row 1 ───────────────────────────────────────────────
    @discord.ui.button(label="Bloquear Uso Geral", style=discord.ButtonStyle.danger, row=1)
    async def bloquear(self, i: discord.Interaction, b: discord.ui.Button):
        cfg = _cfg(self.bot, i.guild.id)
        cfg["block_general"] = not cfg.get("block_general", False)
        _save(self.bot)
        embed, view = _build_permissoes(self.bot, self.session, self.owner_id, i.guild)
        await _update(i, embed, view)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_menu_principal(self.bot, self.session, self.owner_id, i.guild.id)
        await _update(i, embed, view)


# ─────────────────────────────────────────────────────────────
# LOGS
# ─────────────────────────────────────────────────────────────

def _build_logs(bot, session, owner_id, guild):
    cfg = _cfg(bot, guild.id)
    log_ch = cfg.get("log_channel_id")
    ativo = "Sim" if cfg.get("logs_enabled", True) else "Nao"
    canal_txt = f"<#{log_ch}>" if log_ch else "Não definido"

    embed = discord.Embed(title="Sistema de Logs", color=0x5865F2)
    embed.add_field(name="Canal de logs", value=canal_txt, inline=True)
    embed.add_field(name="Logs ativos", value=ativo, inline=True)
    embed.set_footer(text="Limpeza de Mensagens | OrionBot")
    return embed, LogsView(bot, session, owner_id, guild)


class LogsView(discord.ui.View):
    """
    Layout dos botoes:
    Row 0: [Definir Canal de Logs] [Ver Ultimas Limpezas] [Ativar / Desativar Logs]
    Row 1: [Voltar]
    """

    def __init__(self, bot, session, owner_id, guild):
        super().__init__(timeout=300)
        self.bot = bot
        self.session = session
        self.owner_id = owner_id
        self.guild = guild

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    # ── Row 0 ───────────────────────────────────────────────
    @discord.ui.button(label="Definir Canal de Logs", style=discord.ButtonStyle.secondary, row=0)
    async def definir(self, i: discord.Interaction, b: discord.ui.Button):
        async def cb(inter: discord.Interaction, texto: str):
            ch = _parse_channel(inter.guild, texto)
            if ch is None:
                await inter.response.send_message("Canal nao encontrado.", ephemeral=True)
                return
            cfg = _cfg(self.bot, inter.guild.id)
            cfg["log_channel_id"] = ch.id
            _save(self.bot)
            embed, view = _build_logs(self.bot, self.session, self.owner_id, inter.guild)
            await _update(inter, embed, view)

        await i.response.send_modal(
            MencaoModal("Canal de Logs", "Mencione o canal", "#logs ou ID", cb)
        )

    @discord.ui.button(label="Ver Ultimas Limpezas", style=discord.ButtonStyle.secondary, row=0)
    async def ver(self, i: discord.Interaction, b: discord.ui.Button):
        cfg = _cfg(self.bot, i.guild.id)
        historico = cfg.get("log_history", [])
        if not historico:
            await i.response.send_message("Nenhuma limpeza registrada ainda.", ephemeral=True)
            return
        linhas = "\n".join(historico[-10:])
        await i.response.send_message(f"```\n{linhas}\n```", ephemeral=True)

    @discord.ui.button(label="Ativar / Desativar Logs", style=discord.ButtonStyle.secondary, row=0)
    async def toggle_logs(self, i: discord.Interaction, b: discord.ui.Button):
        cfg = _cfg(self.bot, i.guild.id)
        cfg["logs_enabled"] = not cfg.get("logs_enabled", True)
        _save(self.bot)
        embed, view = _build_logs(self.bot, self.session, self.owner_id, i.guild)
        await _update(i, embed, view)

    # ── Row 1 ───────────────────────────────────────────────
    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def voltar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_menu_principal(self.bot, self.session, self.owner_id, i.guild.id)
        await _update(i, embed, view)


# ─────────────────────────────────────────────────────────────
# CONFIRMACAO
# ─────────────────────────────────────────────────────────────

def _build_confirmacao(bot, session, owner_id, guild):
    canais = ", ".join(f"<#{c.id}>" for c in session.channels) if session.channels else "Nenhum canal"
    qtd = str(session.quantity) if session.quantity else "Todas"
    filtros: list[str] = []
    if session.filter_user:
        filtros.append(f"Usuario: <@{session.filter_user.id}>")
    if session.filter_types:
        filtros.append("Tipos: " + ", ".join(sorted(session.filter_types)))
    if session.filter_date_mode:
        filtros.append(f"Data: {session.filter_date_mode}")
    if session.filter_words:
        filtros.append("Palavras: " + ", ".join(session.filter_words))

    embed = discord.Embed(
        title="Confirmacao de Limpeza",
        description="Revise as configuracoes. Esta acao nao pode ser desfeita.",
        color=0xF0B232,
    )
    embed.add_field(name="Canais", value=canais, inline=True)
    embed.add_field(name="Quantidade", value=qtd, inline=True)
    embed.add_field(name="Num. de canais", value=str(len(session.channels)), inline=True)
    embed.add_field(
        name="Filtros ativos",
        value="\n".join(filtros) if filtros else "Nenhum",
        inline=False,
    )
    embed.set_footer(text="Limpeza de Mensagens | OrionBot")
    return embed, ConfirmacaoView(bot, session, owner_id)


class ConfirmacaoView(discord.ui.View):
    """
    Layout dos botoes:
    Row 0: [Confirmar] [Pre-visualizar] [Cancelar]
    """

    def __init__(self, bot, session, owner_id):
        super().__init__(timeout=120)
        self.bot = bot
        self.session = session
        self.owner_id = owner_id

    async def interaction_check(self, i: discord.Interaction) -> bool:
        return i.user.id == self.owner_id

    # ── Row 0 ───────────────────────────────────────────────
    @discord.ui.button(label="Confirmar", style=discord.ButtonStyle.success, row=0)
    async def confirmar(self, i: discord.Interaction, b: discord.ui.Button):
        if not self.session.channels:
            await i.response.send_message("Nenhum canal selecionado.", ephemeral=True)
            return

        embed = discord.Embed(
            title="Limpeza em andamento <a:28213ttsloading:1513668106805837975> " ,
            description="Aguarde. O painel sera atualizado ao terminar.",
            color=0x5865F2,
        )
        await _update(i, embed, discord.ui.View())

        total = 0
        for ch in self.session.channels:
            total += await _executar_limpeza(ch, self.session)

        await _registrar_log(self.bot, i.guild, i.user, self.session, total)

        embed_fim = discord.Embed(
            title="Limpeza Concluida",
            description=f"**{total}** mensagens removidas.",
            color=0x2ECC71,
        )
        embed_fim.add_field(
            name="Canais",
            value=", ".join(f"<#{c.id}>" for c in self.session.channels),
            inline=False,
        )
        embed_fim.set_footer(text="Limpeza de Mensagens | OrionBot")

        view_fim = discord.ui.View()
        btn_novo = discord.ui.Button(label="Nova Limpeza", style=discord.ButtonStyle.primary)

        async def novo_cb(inter: discord.Interaction):
            nova_session = LimpezaSession()
            embed2, view2 = _build_menu_principal(self.bot, nova_session, self.owner_id, inter.guild.id)
            await _update(inter, embed2, view2)

        btn_novo.callback = novo_cb
        view_fim.add_item(btn_novo)
        await i.message.edit(embed=embed_fim, view=view_fim)

    @discord.ui.button(label="Pre-visualizar", style=discord.ButtonStyle.secondary, row=0)
    async def preview(self, i: discord.Interaction, b: discord.ui.Button):
        if not self.session.channels:
            await i.response.send_message("Nenhum canal selecionado.", ephemeral=True)
            return

        linhas: list[str] = []
        for ch in self.session.channels:
            try:
                limit = self.session.quantity if self.session.quantity is not None else 500
                msgs: list[discord.Message] = []
                async for m in ch.history(
                    limit=limit,
                    before=self.session.filter_date_before,
                    after=self.session.filter_date_after,
                ):
                    msgs.append(m)
            except Exception:
                msgs = []
            contagem = sum(1 for m in msgs if self.session.matches(m))
            linhas.append(f"<#{ch.id}>: {contagem} mensagens seriam apagadas")

        await i.response.send_message(
            "\n".join(linhas) or "Nenhuma mensagem encontrada.",
            ephemeral=True,
        )

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.danger, row=0)
    async def cancelar(self, i: discord.Interaction, b: discord.ui.Button):
        embed, view = _build_menu_principal(self.bot, self.session, self.owner_id, i.guild.id)
        await _update(i, embed, view)


# ═══════════════════════════════════════════════════════════════
# Execucao da limpeza
# ═══════════════════════════════════════════════════════════════

async def _executar_limpeza(channel: discord.TextChannel, session: LimpezaSession) -> int:
    try:
        msgs = []
        async for m in channel.history(
            limit=session.quantity or None,
            before=session.filter_date_before,
            after=session.filter_date_after,
        ):
            if session.matches(m) and not m.pinned:
                msgs.append(m)

        if not msgs:
            return 0

        now = datetime.now(timezone.utc)
        recentes = [m for m in msgs if (now - m.created_at).days < 14]
        antigas = [m for m in msgs if (now - m.created_at).days >= 14]

        for i in range(0, len(recentes), 100):
            lote = recentes[i: i + 100]
            if len(lote) == 1:
                await lote[0].delete()
            else:
                await channel.delete_messages(lote)
            await asyncio.sleep(1)

        for m in antigas:
            try:
                await m.delete()
                await asyncio.sleep(0.5)
            except Exception:
                pass

        return len(msgs)
    except Exception:
        return 0


async def _registrar_log(
    bot: Any,
    guild: discord.Guild,
    user: discord.Member,
    session: LimpezaSession,
    total: int,
):
    cfg = _cfg(bot, guild.id)
    if not cfg.get("logs_enabled", True):
        return

    log_id = cfg.get("log_channel_id")
    if not log_id:
        return

    ch = guild.get_channel(log_id)
    if not isinstance(ch, discord.TextChannel):
        return

    canais = ", ".join(f"<#{c.id}>" for c in session.channels)
    qtd = str(session.quantity) if session.quantity else "todas"

    embed = discord.Embed(
        title="Registro de Limpeza",
        color=0x2ECC71,
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="Executado por", value=f"<@{user.id}>", inline=True)
    embed.add_field(name="Canais", value=canais, inline=True)
    embed.add_field(name="Quantidade solicitada", value=qtd, inline=True)
    embed.add_field(name="Mensagens removidas", value=str(total), inline=True)
    embed.set_footer(text="Limpeza de Mensagens | OrionBot")

    try:
        await ch.send(embed=embed)
    except Exception:
        pass

    historico = cfg.setdefault("log_history", [])
    ts = datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M")
    historico.append(f"[{ts}] {user} — {canais} — {total} msgs")
    if len(historico) > 50:
        cfg["log_history"] = historico[-50:]
    _save(bot)


# ═══════════════════════════════════════════════════════════════
# Cog — listener + comando de entrada
# ═══════════════════════════════════════════════════════════════

class LimpezaCog(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    def _tem_permissao(self, member: discord.Member, guild_id: int) -> bool:
        if member.guild_permissions.administrator:
            return True
        if action_has_custom_grants(self.bot, guild_id, "limpeza"):
            return can_use_action(
                self.bot,
                guild_id,
                member,
                "limpeza",
                default_permissions=("manage_messages",),
            )
        cfg = _cfg(self.bot, guild_id)
        if cfg.get("block_general", False):
            return False
        allowed = cfg.get("allowed_roles", [])
        if not allowed:
            return member.guild_permissions.manage_messages
        return any(r.id in allowed for r in member.roles)

    @commands.hybrid_command(name="limpeza", description="Abre o painel de limpeza de mensagens.")
    async def limpeza(self, ctx: commands.Context):
        if not self._tem_permissao(ctx.author, ctx.guild.id):
            if ctx.interaction:
                if not ctx.interaction.response.is_done():
                    await ctx.interaction.response.send_message(
                        "Voce nao tem permissao para usar este comando.",
                        ephemeral=True,
                    )
                else:
                    await ctx.interaction.followup.send(
                        "Voce nao tem permissao para usar este comando.",
                        ephemeral=True,
                    )
            else:
                await ctx.send("Voce nao tem permissao para usar este comando.")
            return

        session = LimpezaSession()
        embed, view = _build_inicio_modulo(self.bot, ctx.guild, ctx.author.id)
        await _send_panel(ctx, embed, view)


# ─────────────────────────────────────────────────────────────
# Setup
# ─────────────────────────────────────────────────────────────

async def setup(bot: Any) -> None:
    await bot.add_cog(LimpezaCog(bot))
