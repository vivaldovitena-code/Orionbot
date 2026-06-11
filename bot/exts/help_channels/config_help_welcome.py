from __future__ import annotations
from typing import Any
import discord
from discord.ext import commands

MENU_INFO = {
    "name": "Mensagem de Boas-Vindas",
    "description": "Configura mensagens enviadas ao entrar, apos registro e por DM.",
}

SECTION     = "config_help_welcomemsg"
TITLE       = "Mensagem de Boas-Vindas"
DESCRIPTION = "Configura mensagens enviadas ao entrar, apos registro e por DM."

DEFAULTS: dict[str, Any] = {
    "enabled":                  False,
    "entry_message_enabled":    False,
    "register_message_enabled": False,
    "dm_message_enabled":       False,
    "channels":                 [],
    "delete_delay":             0,
    "mode":                     "Normal",
    "message":                  "",
    "dm_embed":                 {"color": 3066993, "blocks": []},
}


# ---------------------------------------------------------------------------
# Helpers internos
# ---------------------------------------------------------------------------

def _cfg(bot: Any, guild_id: int) -> dict[str, Any]:
    """Retorna a secao de configuracao, preenchendo defaults se necessario."""
    section = bot.get_config_section(guild_id, SECTION)
    changed = False
    for key, value in DEFAULTS.items():
        if key not in section:
            import copy
            section[key] = copy.deepcopy(value)
            changed = True
    if changed:
        bot.save_guild_config()
    return section


def _save(bot: Any) -> None:
    bot.save_guild_config()


def _perm_check(interaction: discord.Interaction, owner_id: int) -> bool:
    """Verifica se o utilizador tem permissao para usar este painel."""
    return interaction.user.id == owner_id


def _status(val: bool) -> str:
    return "Ativo" if val else "Desativado"


async def _safe_defer(interaction: discord.Interaction) -> None:
    """Faz defer apenas se a interacao ainda nao foi respondida."""
    if not interaction.response.is_done():
        await interaction.response.defer()


# ---------------------------------------------------------------------------
# build_panel
# ---------------------------------------------------------------------------

async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> tuple[discord.Embed, "ConfigView"]:
    cfg     = _cfg(bot, guild.id)
    enabled = cfg.get("enabled", False)

    embed = discord.Embed(
        title=TITLE,
        color=0x2ECC71 if enabled else 0xE74C3C,
    )
    embed.add_field(
        name="Variaveis disponiveis",
        value=(
            "`{member}` -> Marca o usuario\n"
            "`{username}` -> Nome do usuario\n"
            "`{servername}` -> Nome do servidor"
        ),
        inline=False,
    )

    channels   = cfg.get("channels", [])
    ch_display = ", ".join(f"<#{c}>" for c in channels) if channels else "Nenhum canal"
    msg        = cfg.get("message", "") or "Nenhuma mensagem"
    if len(msg) > 60:
        msg = msg[:57] + "..."

    embed.add_field(
        name="Configuracoes",
        value=(
            f"**Modulo:** {_status(enabled)}\n"
            f"**Ao Entrar:** {_status(cfg.get('entry_message_enabled', False))}\n"
            f"**Apos Registro:** {_status(cfg.get('register_message_enabled', False))}\n"
            f"**Mensagem na DM:** {_status(cfg.get('dm_message_enabled', False))}\n"
            f"**Canais:** {ch_display}\n"
            f"**Tempo de exclusao:** `{cfg.get('delete_delay', 0)}s`\n"
            f"**Modo:** `{cfg.get('mode', 'Normal')}`\n"
            f"**Mensagem:** `{msg}`"
        ),
        inline=False,
    )

    if bot.user and bot.user.display_avatar:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.set_footer(
        text=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )

    view = ConfigView(bot, owner_id or 0, guild_id=guild.id)
    return embed, view


# ---------------------------------------------------------------------------
# _respond_and_refresh
# Actualiza o painel principal apos qualquer interacao.
# Trata botoes/selects (tem interaction.message) e modais (nao tem) de forma
# distinta mas sempre garante que a interacao e respondida.
# ---------------------------------------------------------------------------

async def _respond_and_refresh(
    interaction: discord.Interaction,
    view: "ConfigView",
) -> None:
    embed, new_view = await build_panel(
        interaction.guild,
        view.bot,
        view.bot.get_guild_config(interaction.guild_id),
        owner_id=view.owner_id,
    )
    # Propaga as refs do painel existente
    new_view._channel_id = view._channel_id
    new_view._message_id = view._message_id

    is_modal = interaction.type == discord.InteractionType.modal_submit

    if not is_modal and interaction.message:
        # Botoes/selects com mensagem: responde e edita num passo
        new_view._channel_id = interaction.message.channel.id
        new_view._message_id = interaction.message.id
        await interaction.response.edit_message(embed=embed, view=new_view)
        return

    # Modais ou casos sem interaction.message: defer + editar via fetch
    await _safe_defer(interaction)
    await _edit_original_message(interaction, new_view, embed)


async def _edit_original_message(
    interaction: discord.Interaction,
    new_view: "ConfigView",
    embed: discord.Embed,
) -> None:
    """Tenta editar a mensagem do painel via channel.fetch_message."""
    ch_id  = new_view._channel_id
    msg_id = new_view._message_id
    if not ch_id or not msg_id:
        return
    try:
        channel = interaction.guild.get_channel(ch_id)
        if channel:
            msg = await channel.fetch_message(msg_id)
            await msg.edit(embed=embed, view=new_view)
    except (discord.NotFound, discord.HTTPException):
        pass


# ---------------------------------------------------------------------------
# ConfigView principal
# ---------------------------------------------------------------------------

class ConfigView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, *, guild_id: int | None = None):
        super().__init__(timeout=300)
        self.bot         = bot
        self.owner_id    = owner_id
        self.guild_id    = guild_id
        self._channel_id: int | None = None
        self._message_id: int | None = None

        cfg = _cfg(bot, guild_id) if guild_id else dict(DEFAULTS)
        self._build_buttons(cfg)

    def _build_buttons(self, cfg: dict) -> None:
        # Row 0
        self.add_item(_BackButton())
        self.add_item(_ToggleButton(cfg["enabled"]))
        self.add_item(_ToggleSubButton("entry_message_enabled",   "Ao Entrar",      cfg, row=0))
        self.add_item(_ToggleSubButton("register_message_enabled","Apos Registro",  cfg, row=0))
        self.add_item(_ToggleSubButton("dm_message_enabled",      "DM",             cfg, row=0))
        # Row 1
        self.add_item(_ConfigChannelButton())
        self.add_item(_ModeEmbedButton(cfg.get("mode", "Normal")))
        self.add_item(_ConfigTimeButton())
        self.add_item(_ConfigMessageButton())
        self.add_item(_ConfigEmbedDMButton())
        # Row 2
        self.add_item(_ListMessageButton())
        self.add_item(_ResetMessageButton())
        self.add_item(_ResetChannelButton())

    def _check(self, interaction: discord.Interaction) -> bool:
        return _perm_check(interaction, self.owner_id)

    def _store(self, interaction: discord.Interaction) -> None:
        if interaction.message:
            self._channel_id = interaction.message.channel.id
            self._message_id = interaction.message.id


# ---------------------------------------------------------------------------
# Botoes Row 0
# ---------------------------------------------------------------------------

class _BackButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        from bot.exts.backend.menu import ModuleMenuView, build_module_embed
        await interaction.response.defer()
        view  = ModuleMenuView(self.view.bot, self.view.owner_id, "help_channels")
        embed = build_module_embed(self.view.bot, interaction.guild, "help_channels", interaction.user)
        await interaction.edit_original_response(embed=embed, view=view)


class _ToggleButton(discord.ui.Button):
    def __init__(self, active: bool):
        label = "Desativar Modulo" if active else "Ativar Modulo"
        style = discord.ButtonStyle.danger if active else discord.ButtonStyle.success
        super().__init__(label=label, style=style, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        cfg = _cfg(v.bot, interaction.guild_id)
        cfg["enabled"] = not cfg["enabled"]
        _save(v.bot)
        await _respond_and_refresh(interaction, v)


class _ToggleSubButton(discord.ui.Button):
    """Botao generico para activar/desactivar sub-opcoes do modulo."""

    def __init__(self, key: str, label: str, cfg: dict, *, row: int):
        active = cfg.get(key, False)
        super().__init__(
            label=f"{label}: {'On' if active else 'Off'}",
            style=discord.ButtonStyle.success if active else discord.ButtonStyle.secondary,
            row=row,
        )
        self.key = key

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        cfg = _cfg(v.bot, interaction.guild_id)
        cfg[self.key] = not cfg.get(self.key, False)
        _save(v.bot)
        await _respond_and_refresh(interaction, v)


# ---------------------------------------------------------------------------
# Botoes Row 1
# ---------------------------------------------------------------------------

class _ConfigChannelButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Configurar Canal", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        # Guarda sempre as refs ANTES de qualquer resposta
        if interaction.message:
            v._channel_id = interaction.message.channel.id
            v._message_id = interaction.message.id

        embed, sub_view = _build_channel_panel(interaction.guild, v)
        # edit_message responde E edita - garante que a interacao nao fica pendente
        await interaction.response.edit_message(embed=embed, view=sub_view)


class _ModeEmbedButton(discord.ui.Button):
    def __init__(self, current_mode: str):
        label = "Modo: Embed" if current_mode == "Embed" else "Modo: Normal"
        super().__init__(label=label, style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        cfg = _cfg(v.bot, interaction.guild_id)
        cfg["mode"] = "Embed" if cfg.get("mode") == "Normal" else "Normal"
        _save(v.bot)
        await _respond_and_refresh(interaction, v)


class _ConfigTimeButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Configurar Tempo", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        await interaction.response.send_modal(_TimeModal(v))


class _ConfigMessageButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Configurar Mensagem", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        await interaction.response.send_modal(_MessageModal(v))


class _ConfigEmbedDMButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Embed (DM)", style=discord.ButtonStyle.secondary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        cfg    = _cfg(v.bot, interaction.guild_id)
        dm_cfg = {
            "color":  (cfg.get("dm_embed") or {}).get("color", 3066993),
            "blocks": list((cfg.get("dm_embed") or {}).get("blocks", [])),
        }
        builder = _EmbedBuilderView(v, dm_cfg, interaction.guild_id)
        # defer silencioso: nao toca no painel principal
        await interaction.response.defer()
        await _open_builder(interaction, builder)


# ---------------------------------------------------------------------------
# Botoes Row 2
# ---------------------------------------------------------------------------

class _ListMessageButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Ver Mensagem", style=discord.ButtonStyle.secondary, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        cfg     = _cfg(v.bot, interaction.guild_id)
        message = cfg.get("message") or "Nenhuma mensagem configurada."
        await interaction.response.send_message(
            content=f"**Mensagem atual:**\n```\n{message}\n```",
            ephemeral=True,
        )


class _ResetMessageButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Resetar Mensagem", style=discord.ButtonStyle.danger, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        cfg = _cfg(v.bot, interaction.guild_id)
        cfg["message"] = ""
        _save(v.bot)
        await _respond_and_refresh(interaction, v)


class _ResetChannelButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Resetar Canal", style=discord.ButtonStyle.danger, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        v: ConfigView = self.view
        if not v._check(interaction):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        v._store(interaction)
        cfg = _cfg(v.bot, interaction.guild_id)
        cfg["channels"] = []
        _save(v.bot)
        await _respond_and_refresh(interaction, v)


# ---------------------------------------------------------------------------
# Modals principais
# ---------------------------------------------------------------------------

class _TimeModal(discord.ui.Modal, title="Configurar Tempo de Exclusao"):
    delay = discord.ui.TextInput(
        label="Tempo em segundos (0 = nao apagar)",
        placeholder="Ex: 30",
        required=True,
        max_length=5,
    )

    def __init__(self, view: ConfigView):
        super().__init__()
        self._view = view
        if view.guild_id:
            self.delay.default = str(_cfg(view.bot, view.guild_id).get("delete_delay", 0))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            value = int(self.delay.value.strip())
            if value < 0:
                raise ValueError
        except ValueError:
            await interaction.response.send_message(
                "Valor invalido. Use um numero inteiro positivo (ex: 30).",
                ephemeral=True,
            )
            return
        cfg = _cfg(self._view.bot, interaction.guild_id)
        cfg["delete_delay"] = value
        _save(self._view.bot)
        await _respond_and_refresh(interaction, self._view)


class _MessageModal(discord.ui.Modal, title="Configurar Mensagem de Boas-Vindas"):
    message = discord.ui.TextInput(
        label="Mensagem enviada ao entrar",
        placeholder="Use {member}, {username}, {servername}",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
    )

    def __init__(self, view: ConfigView):
        super().__init__()
        self._view = view
        if view.guild_id:
            current = _cfg(view.bot, view.guild_id).get("message", "")
            if current:
                self.message.default = current

    async def on_submit(self, interaction: discord.Interaction) -> None:
        cfg = _cfg(self._view.bot, interaction.guild_id)
        cfg["message"] = self.message.value
        _save(self._view.bot)
        await _respond_and_refresh(interaction, self._view)


# ---------------------------------------------------------------------------
# Sub-painel: Configurar Canal
# ---------------------------------------------------------------------------

def _build_channel_panel(
    guild: discord.Guild,
    parent_view: ConfigView,
) -> tuple[discord.Embed, "_ChannelSubView"]:
    cfg      = _cfg(parent_view.bot, guild.id)
    channels = cfg.get("channels", [])
    ch_text  = "\n".join(f"<#{c}>" for c in channels) if channels else "Nenhum canal configurado."

    embed = discord.Embed(
        title="Configurar Canal",
        description=f"**Canais configurados:**\n{ch_text}",
        color=0x3498DB,
    )
    embed.set_footer(
        text=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    return embed, _ChannelSubView(parent_view)


class _ChannelSubView(discord.ui.View):
    def __init__(self, parent: ConfigView):
        super().__init__(timeout=300)
        self.parent      = parent
        self.owner_id    = parent.owner_id          # propaga owner_id!
        self._channel_id = parent._channel_id
        self._message_id = parent._message_id
        self.add_item(_ChannelSelect(parent))
        self.add_item(_SubBackButton(parent))


class _ChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, parent: ConfigView):
        super().__init__(
            placeholder="Seleciona um ou mais canais de texto",
            channel_types=[discord.ChannelType.text],
            min_values=1,
            max_values=10,
            row=0,
        )
        self._parent_view = parent

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._parent_view.owner_id):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        cfg = _cfg(self._parent_view.bot, interaction.guild_id)
        cfg["channels"] = [c.id for c in self.values]
        _save(self._parent_view.bot)

        embed, new_sub = _build_channel_panel(interaction.guild, self._parent_view)
        # Actualiza refs antes de editar
        if interaction.message:
            new_sub._channel_id = interaction.message.channel.id
            new_sub._message_id = interaction.message.id
        await interaction.response.edit_message(embed=embed, view=new_sub)


class _SubBackButton(discord.ui.Button):
    def __init__(self, parent: ConfigView):
        super().__init__(label="Voltar", style=discord.ButtonStyle.primary, row=1)
        self._parent_view = parent

    async def callback(self, interaction: discord.Interaction) -> None:
        if not _perm_check(interaction, self._parent_view.owner_id):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        embed, new_view = await build_panel(
            interaction.guild,
            self._parent_view.bot,
            self._parent_view.bot.get_guild_config(interaction.guild_id),
            owner_id=self._parent_view.owner_id,
        )
        sub: _ChannelSubView = self.view
        # Propaga refs do sub-painel para o painel principal
        new_view._channel_id = sub._channel_id or self._parent_view._channel_id
        new_view._message_id = sub._message_id or self._parent_view._message_id

        if interaction.message:
            new_view._channel_id = interaction.message.channel.id
            new_view._message_id = interaction.message.id

        await interaction.response.edit_message(embed=embed, view=new_view)


# ---------------------------------------------------------------------------
# Components V2 - builder DM
# ---------------------------------------------------------------------------

_EMPTY_PREVIEW_DESC = (
    "Ainda nao ha nenhum bloco.\n"
    "Use os **menus de selecao** para montar o seu painel."
)

_BLOCK_TYPE_LABELS = {
    "section":   "Texto / Secao",
    "gallery":   "Galeria",
    "separator": "Separador",
}


def _build_v2_components(dm_cfg: dict) -> list:
    """Converte os blocos configurados em components V2 do Discord."""
    blocks            = dm_cfg.get("blocks", [])
    header_galleries  = [b for b in blocks if b.get("type") == "gallery" and b.get("position", "header") == "header"]
    footer_galleries  = [b for b in blocks if b.get("type") == "gallery" and b.get("position") == "footer"]
    middle_blocks     = [b for b in blocks if b.get("type") != "gallery"]

    comps: list = []

    for block in header_galleries:
        images = block.get("images", [])
        if images:
            comps.append({"type": 12, "items": [{"media": {"url": u}} for u in images[:10]]})

    for block in middle_blocks:
        btype = block.get("type")
        if btype == "section":
            text      = block.get("text", "")
            btn_label = block.get("button_label", "").strip()
            btn_url   = block.get("button_url", "").strip()
            if btn_label and btn_url:
                comps.append({
                    "type": 9,
                    "components": [{"type": 10, "content": text}],
                    "accessory": {
                        "type": 2, "style": 5,
                        "label": btn_label, "url": btn_url,
                    },
                })
            else:
                comps.append({"type": 10, "content": text})
        elif btype == "separator":
            comps.append({
                "type":    14,
                "divider": block.get("has_line", False),
                "spacing": block.get("spacing", 1),
            })

    for block in footer_galleries:
        images = block.get("images", [])
        if images:
            comps.append({"type": 12, "items": [{"media": {"url": u}} for u in images[:10]]})

    return comps


def _builder_payload(dm_cfg: dict, builder_view: discord.ui.View) -> dict:
    """Monta o payload completo (V2) para o builder efemero."""
    preview_inner = _build_v2_components(dm_cfg)

    container = {
        "type": 17,
        "components": preview_inner if preview_inner else [
            {"type": 10, "content": "## Preview do Painel (V2)"},
            {"type": 14, "divider": False, "spacing": 1},
            {"type": 10, "content": _EMPTY_PREVIEW_DESC},
        ],
    }

    outer: list = [container, {"type": 14, "divider": True, "spacing": 1}]
    outer.extend(builder_view.to_components())
    return {
        "components":  outer,
        "flags":       1 << 15,
        "embeds":      [],
        "attachments": [],
        "content":     "",
    }


# ---------------------------------------------------------------------------
# HTTP helpers para Components V2
# (discord.py nao suporta Components V2 nos metodos normais - usamos http.request)
# ---------------------------------------------------------------------------

from discord.http import Route


async def _http_post_followup(
    interaction: discord.Interaction,
    payload: dict,
) -> dict | None:
    """
    Envia um followup efemero via POST direto ao webhook.
    Retorna o dict da mensagem criada (tem 'id'), ou None se falhar.
    """
    route = Route(
        "POST",
        "/webhooks/{application_id}/{token}",
        application_id=interaction.application_id,
        token=interaction.token,
    )
    try:
        return await interaction.client.http.request(route, json=payload)
    except discord.HTTPException:
        return None


async def _http_patch_followup(
    interaction: discord.Interaction,
    message_id: int,
    payload: dict,
) -> None:
    """
    Edita uma mensagem de followup existente via PATCH direto ao webhook.
    Funciona tanto para botoes/selects como para modais (token ainda valido).
    """
    route = Route(
        "PATCH",
        "/webhooks/{application_id}/{token}/messages/{message_id}",
        application_id=interaction.application_id,
        token=interaction.token,
        message_id=message_id,
    )
    try:
        await interaction.client.http.request(route, json=payload)
    except discord.HTTPException:
        pass


# ---------------------------------------------------------------------------
# Abertura inicial do builder (efemero)
# ---------------------------------------------------------------------------

async def _open_builder(
    interaction: discord.Interaction,
    builder: "_EmbedBuilderView",
) -> None:
    """
    Abre o builder como mensagem efemera separada sem tocar no painel principal.
    A interacao ja foi respondida com defer() antes de chamar esta funcao.
    Usa POST direto ao webhook para suportar Components V2 (flags 1<<15).
    """
    payload = _builder_payload(builder.dm_cfg, builder)
    data    = await _http_post_followup(interaction, payload)

    if data and data.get("id"):
        try:
            msg_id = int(data["id"])
            builder.message_id = msg_id
            interaction.client._connection.store_view(builder, msg_id)
        except (KeyError, ValueError):
            pass
    else:
        # Falha silenciosa - avisa o utilizador
        await interaction.followup.send(
            "Nao foi possivel abrir o builder de embeds. Tente novamente.",
            ephemeral=True,
        )


async def _patch_builder_message(
    interaction: discord.Interaction,
    builder: "_EmbedBuilderView",
) -> None:
    """
    Actualiza a mensagem efemera do builder apos qualquer accao (modal ou botao).
    Faz defer se necessario, depois edita via PATCH direto ao webhook.
    """
    builder.rebuild()
    payload = _builder_payload(builder.dm_cfg, builder)

    # Garante que a interacao esta respondida antes do PATCH
    if not interaction.response.is_done():
        await interaction.response.defer()

    if builder.message_id:
        await _http_patch_followup(interaction, builder.message_id, payload)


# ---------------------------------------------------------------------------
# EmbedBuilderView
# ---------------------------------------------------------------------------

class _EmbedBuilderView(discord.ui.View):
    def __init__(self, parent: ConfigView, dm_cfg: dict, guild_id: int):
        super().__init__(timeout=600)
        self.parent     = parent
        self.dm_cfg     = dm_cfg
        self.guild_id   = guild_id
        self.message_id: int | None = None
        self._add_items()

    def _add_items(self) -> None:
        self.add_item(_AddItemSelect(self))
        self.add_item(_EditItemSelect(self))
        self.add_item(_ColorButton(self))
        self.add_item(_SaveEmbedButton(self))

    def rebuild(self) -> None:
        self.clear_items()
        self._add_items()


class _AddItemSelect(discord.ui.Select):
    def __init__(self, builder: "_EmbedBuilderView"):
        options = [
            discord.SelectOption(
                label="Texto / Secao",
                value="section",
                description="Adiciona texto com botao opcional",
                emoji="",
            ),
            discord.SelectOption(
                label="Galeria de imagens",
                value="gallery",
                description="Adiciona imagens via links",
                emoji="",
            ),
            discord.SelectOption(
                label="Separador",
                value="separator",
                description="Linha ou espaco entre blocos",
                emoji="",
            ),
            discord.SelectOption(
                label="Resetar tudo",
                value="reset",
                description="Limpa todas as configuracoes",
                emoji="",
            ),
        ]
        super().__init__(placeholder="Adicionar item", options=options, row=0)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        btype = self.values[0]
        if btype == "reset":
            await _safe_defer(interaction)
            self.builder.dm_cfg["blocks"] = []
            await _patch_builder_message(interaction, self.builder)
        elif btype == "section":
            await interaction.response.send_modal(_SectionModal(self.builder))
        elif btype == "separator":
            await interaction.response.send_modal(_SeparatorModal(self.builder))
        elif btype == "gallery":
            await interaction.response.send_modal(_GalleryModal(self.builder))


class _EditItemSelect(discord.ui.Select):
    def __init__(self, builder: "_EmbedBuilderView"):
        blocks  = builder.dm_cfg.get("blocks", [])
        options = []

        for i, block in enumerate(blocks):
            btype = block.get("type", "")
            label = _BLOCK_TYPE_LABELS.get(btype, btype)
            if btype == "section":
                preview = block.get("text", "")[:40] or "-"
            elif btype == "gallery":
                n       = len(block.get("images", []))
                preview = f"{n} imagem(ns) - {'topo' if block.get('position','header')=='header' else 'rodape'}"
            elif btype == "separator":
                preview = "com linha" if block.get("has_line") else "sem linha"
            else:
                preview = ""

            options.append(discord.SelectOption(
                label=f"[{i+1}] {label}",
                value=str(i),
                description=preview[:50] if preview else "Clica para editar",
            ))

        disabled = not options
        if disabled:
            options = [discord.SelectOption(label="Nenhum item adicionado", value="_none")]

        super().__init__(
            placeholder="Editar item existente",
            options=options,
            disabled=disabled,
            row=1,
        )
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.values[0] == "_none":
            await interaction.response.defer()
            return
        idx   = int(self.values[0])
        block = self.builder.dm_cfg["blocks"][idx]
        btype = block.get("type")
        if btype == "section":
            await interaction.response.send_modal(_SectionModal(self.builder, edit_index=idx))
        elif btype == "separator":
            await interaction.response.send_modal(_SeparatorModal(self.builder, edit_index=idx))
        elif btype == "gallery":
            await interaction.response.send_modal(_GalleryModal(self.builder, edit_index=idx))
        else:
            await interaction.response.defer()


class _ColorButton(discord.ui.Button):
    def __init__(self, builder: "_EmbedBuilderView"):
        super().__init__(label="Cor", style=discord.ButtonStyle.secondary, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(_ColorModal(self.builder))


class _SaveEmbedButton(discord.ui.Button):
    def __init__(self, builder: "_EmbedBuilderView"):
        super().__init__(label="Salvar Embed", style=discord.ButtonStyle.success, row=2)
        self.builder = builder

    async def callback(self, interaction: discord.Interaction) -> None:
        await _safe_defer(interaction)
        cfg = _cfg(self.builder.parent.bot, interaction.guild_id)
        cfg["dm_embed"] = self.builder.dm_cfg
        _save(self.builder.parent.bot)

        # Substitui o builder por mensagem de confirmacao (tambem V2)
        confirm_payload = {
            "components":  [{"type": 10, "content": " **Embed guardado com sucesso!**"}],
            "flags":       1 << 15,
            "embeds":      [],
            "attachments": [],
            "content":     "",
        }
        if self.builder.message_id:
            await _http_patch_followup(interaction, self.builder.message_id, confirm_payload)
        else:
            await interaction.followup.send("Embed guardado!", ephemeral=True)


# ---------------------------------------------------------------------------
# Modals do builder
# ---------------------------------------------------------------------------

class _SectionModal(discord.ui.Modal, title="Adicionar Texto / Secao"):
    text = discord.ui.TextInput(
        label="Texto (markdown)",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
        placeholder="Texto principal do painel",
    )
    button_label = discord.ui.TextInput(
        label="Botao lateral - texto (opcional)",
        required=False,
        max_length=80,
        placeholder="Ex: Clica aqui",
    )
    button_url = discord.ui.TextInput(
        label="Botao lateral - URL (opcional)",
        required=False,
        max_length=512,
        placeholder="https://exemplo.com",
    )

    def __init__(self, builder: "_EmbedBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder    = builder
        self.edit_index = edit_index
        if edit_index is not None:
            b = builder.dm_cfg["blocks"][edit_index]
            self.text.default         = b.get("text", "")
            self.button_label.default = b.get("button_label", "")
            self.button_url.default   = b.get("button_url", "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        block = {
            "type":         "section",
            "text":         self.text.value,
            "button_label": self.button_label.value.strip(),
            "button_url":   self.button_url.value.strip(),
        }
        blocks = self.builder.dm_cfg.setdefault("blocks", [])
        if self.edit_index is not None:
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_builder_message(interaction, self.builder)


class _SeparatorModal(discord.ui.Modal, title="Configurar Separador"):
    tipo = discord.ui.TextInput(
        label="Tipo  (com linha / sem linha)",
        required=True,
        max_length=10,
        placeholder="com linha  ou  sem linha",
    )
    espaco = discord.ui.TextInput(
        label="Espacamento  (pequeno / grande)",
        required=True,
        max_length=8,
        placeholder="pequeno  ou  grande",
    )

    def __init__(self, builder: "_EmbedBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder    = builder
        self.edit_index = edit_index
        if edit_index is not None:
            block           = builder.dm_cfg["blocks"][edit_index]
            self.tipo.default   = "com linha" if block.get("has_line", False) else "sem linha"
            self.espaco.default = "grande"    if block.get("spacing", 1) == 2  else "pequeno"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw      = self.tipo.value.strip().lower()
        has_line = raw in ("com linha", "com", "linha", "s", "sim", "yes", "1", "c")
        esp      = self.espaco.value.strip().lower()
        spacing  = 2 if esp in ("grande", "g", "large", "l", "2") else 1
        block    = {"type": "separator", "has_line": has_line, "spacing": spacing}
        blocks   = self.builder.dm_cfg.setdefault("blocks", [])
        if self.edit_index is not None:
            blocks[self.edit_index] = block
        else:
            blocks.append(block)
        await _patch_builder_message(interaction, self.builder)


class _ColorModal(discord.ui.Modal, title="Definir Cor do Embed"):
    hex_color = discord.ui.TextInput(
        label="Cor em hexadecimal",
        placeholder="Ex: 2ECC71",
        max_length=7,
        required=True,
    )

    def __init__(self, builder: "_EmbedBuilderView"):
        super().__init__()
        self.builder = builder
        self.hex_color.default = hex(builder.dm_cfg.get("color", 3066993))[2:].upper()

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.hex_color.value.strip().lstrip("#")
        try:
            color = int(raw, 16)
        except ValueError:
            await interaction.response.send_message(
                "Cor invalida. Use formato hexadecimal, ex: `2ECC71`.",
                ephemeral=True,
            )
            return
        self.builder.dm_cfg["color"] = color
        await _patch_builder_message(interaction, self.builder)


class _GalleryModal(discord.ui.Modal, title="Configurar Galeria"):
    links = discord.ui.TextInput(
        label="Links das imagens (um por linha)",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
        placeholder="https://exemplo.com/img1.png\nhttps://exemplo.com/img2.png",
    )
    position = discord.ui.TextInput(
        label="Posicao  (topo / rodape)",
        required=True,
        max_length=6,
        placeholder="topo  ou  rodape",
    )

    def __init__(self, builder: "_EmbedBuilderView", *, edit_index: int | None = None):
        super().__init__()
        self.builder    = builder
        self.edit_index = edit_index
        if edit_index is not None:
            block = builder.dm_cfg["blocks"][edit_index]
            imgs  = block.get("images", [])
            if imgs:
                self.links.default = "\n".join(imgs[:10])
            self.position.default = "topo" if block.get("position", "header") == "header" else "rodape"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        urls = [u.strip() for u in self.links.value.strip().splitlines() if u.strip()][:10]
        if not urls:
            await interaction.response.send_message(
                "Adiciona pelo menos um link de imagem.", ephemeral=True
            )
            return

        pos_raw = self.position.value.strip().lower()
        if pos_raw in ("topo", "header", "t", "h", "cima", "acima"):
            position  = "header"
            pos_label = "Topo"
        elif pos_raw in ("rodape", "rodape", "footer", "r", "f", "baixo"):
            position  = "footer"
            pos_label = "Rodape"
        else:
            await interaction.response.send_message(
                "Posicao invalida. Escreve **topo** ou **rodape**.", ephemeral=True
            )
            return

        block  = {"type": "gallery", "images": urls, "position": position}
        blocks = self.builder.dm_cfg.setdefault("blocks", [])
        if self.edit_index is not None:
            blocks[self.edit_index] = block
        else:
            blocks.append(block)

        await _patch_builder_message(interaction, self.builder)

        # Confirmacao efemera separada
        if not interaction.response.is_done():
            await interaction.response.send_message(
                f"Galeria guardada - **{len(urls)}** imagem(ns) - **{pos_label}**.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                f"Galeria guardada - **{len(urls)}** imagem(ns) - **{pos_label}**.",
                ephemeral=True,
            )


# ---------------------------------------------------------------------------
# Listener Cog
# ---------------------------------------------------------------------------

class WelcomeMsgListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        cfg = _cfg(self.bot, member.guild.id)
        if not cfg.get("enabled", False):
            return

        # --- Mensagem no canal do servidor ---
        if cfg.get("entry_message_enabled", False):
            channels = cfg.get("channels", [])
            template = cfg.get("message", "")
            if channels and template:
                message = (
                    template
                    .replace("{member}",     member.mention)
                    .replace("{username}",   member.name)
                    .replace("{servername}", member.guild.name)
                )
                delete_delay = cfg.get("delete_delay", 0) or None
                for channel_id in channels:
                    channel = member.guild.get_channel(channel_id)
                    if not isinstance(channel, discord.TextChannel):
                        continue
                    try:
                        if cfg.get("mode") == "Embed":
                            embed = discord.Embed(description=message, color=0x2ECC71)
                            sent  = await channel.send(embed=embed)
                        else:
                            sent = await channel.send(message)
                        if delete_delay:
                            await sent.delete(delay=float(delete_delay))
                    except discord.HTTPException:
                        pass

        # --- Mensagem na DM do membro ---
        if cfg.get("dm_message_enabled", False):
            dm_cfg = cfg.get("dm_embed") or {}
            if dm_cfg.get("blocks"):
                comps = _build_v2_components(dm_cfg)
                if comps:
                    try:
                        dm = await member.create_dm()
                        await dm.send(components=comps, flags=1 << 15)
                    except discord.HTTPException:
                        pass


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

async def setup(bot: Any) -> None:
    await bot.add_cog(WelcomeMsgListener(bot))