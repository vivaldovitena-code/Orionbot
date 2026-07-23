from __future__ import annotations

import asyncio
import io
from typing import Any

import discord
from discord.ext import commands
from PIL import Image, ImageDraw, ImageFont, ImageChops

from bot.utils.panels import SectionConfigView, build_section_panel

# ---------------------------------------------------------------------------
# Registro no menu
# ---------------------------------------------------------------------------

MENU_INFO = {
    "name": "Sistema de Instagram",
    "description": "Controle as postagens de Instagram enviadas pelos membros do servidor.",
}

SECTION = "config_help_clsystem"
TITLE = "Sistema de Instagram"
DESCRIPTION = "Controle as postagens de Instagram enviadas pelos membros do servidor."
DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "log_channel_id": None,       # canal de logs global
    "instagrams": [],             # lista de {"channel_id": int, "username": str, "ficha_channel_id": int|None, "cargo_ids": [], "bloquear_msgs": False}
    "max_slots": 5,
}

# Extensoes aceites como foto/video
_MEDIA_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp",
    ".mp4", ".mov", ".avi", ".mkv", ".webm", ".wmv", ".flv",
}

# Extensoes que conseguimos compor com a barra estilo Instagram (apenas imagens)
_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

# ---------------------------------------------------------------------------
# Helpers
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


def _parse_channel(guild: discord.Guild, raw: str) -> discord.TextChannel | None:
    raw = raw.strip()
    match = discord.utils.get(guild.text_channels, mention=raw)
    if match:
        return match
    try:
        return guild.get_channel(int(raw))
    except (ValueError, TypeError):
        return None


def _is_media(attachment: discord.Attachment) -> bool:
    name = attachment.filename.lower()
    return any(name.endswith(ext) for ext in _MEDIA_EXTENSIONS)


def _is_image(filename: str) -> bool:
    name = filename.lower()
    return any(name.endswith(ext) for ext in _IMAGE_EXTENSIONS)


# ---------------------------------------------------------------------------
# DM de confirmacao de envio para analise (Components V2)
# ---------------------------------------------------------------------------


class _NotificacaoPostEnviadoInsta(discord.ui.LayoutView):
    """Mensagem enviada por DM ao autor logo apos o envio da foto para analise."""

    def __init__(self) -> None:
        super().__init__(timeout=None)

        separator_top = discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=True)
        texto = discord.ui.TextDisplay("Seu post foi enviado para análise <a:81101loading:1513668187659567294> ")
        separator_bottom = discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=True)

        container = discord.ui.Container(
            separator_top,
            texto,
            separator_bottom,
            accent_color=0xFFFFFF,
        )
        self.add_item(container)


async def _enviar_dm_post_enviado(autor: discord.Member | discord.User) -> None:
    """Envia a DM de confirmacao ao autor apos ele submeter a foto."""
    try:
        dm = await autor.create_dm()
        await dm.send(view=_NotificacaoPostEnviadoInsta())
    except (discord.Forbidden, discord.HTTPException):
        pass


# ---------------------------------------------------------------------------
# View do post aprovado — Components V2 (igual ao bot social do arquivo 2)
# ---------------------------------------------------------------------------


class SocialPostAprovado(discord.ui.LayoutView):
    """
    Layout Components V2 identico ao SocialPost do bot social.
    Exibe o autor, a media (imagem ou video) e botoes de curtida/comentario/Instagram/menu.
    Usado ao aprovar uma foto no canal de ficha para que ela seja publicada no
    canal de Instagram com o mesmo visual do bot social.
    """

    def __init__(
        self,
        filename: str,
        author_id: int,
        author_name: str,
        author_avatar_url: str,
        guild_id: int,
        instagram_username: str,
        curtidas: int = 0,
        instagram_url: str | None = None,
        bot: Any = None,
    ):
        super().__init__(timeout=None)

        self.filename = filename
        self.author_id = author_id
        self.author_name = author_name
        self.author_avatar_url = author_avatar_url
        self.guild_id = guild_id
        self.instagram_username = instagram_username
        self.instagram_url = instagram_url
        self._bot = bot

        # Armazena curtidas em memoria por mensagem (chave injetada depois do send)
        self._curtidas_locais: set[int] = set()
        self._comentarios_locais: list[dict] = []

        # --- BOTOES ---
        label_like = str(curtidas) if curtidas > 0 else "Curtir"
        btn_like = discord.ui.Button(
            label=label_like,
            emoji=discord.PartialEmoji.from_str("<:8cw:1516194322104455219>"),
            style=discord.ButtonStyle.secondary,
            custom_id=f"insta_like_{author_id}_{instagram_username}",
        )
        btn_like.callback = self._cb_like

        btn_comment = discord.ui.Button(
            emoji=discord.PartialEmoji.from_str("<:8msg:1516194359568240760>"),
            style=discord.ButtonStyle.secondary,
            custom_id=f"insta_comment_{author_id}_{instagram_username}",
        )
        btn_comment.callback = self._cb_comment

        if instagram_url:
            btn_camera = discord.ui.Button(
                emoji=discord.PartialEmoji.from_str("<a:5102instagramemoji:1516194289078505654>"),
                style=discord.ButtonStyle.link,
                url=instagram_url,
            )
        else:
            btn_camera = discord.ui.Button(
                emoji=discord.PartialEmoji.from_str("<a:5102instagramemoji:1516194289078505654>"),
                style=discord.ButtonStyle.secondary,
                custom_id=f"insta_camera_{author_id}_{instagram_username}",
            )
            btn_camera.callback = self._cb_camera

        btn_menu = discord.ui.Button(
            label="⫶☰",
            style=discord.ButtonStyle.secondary,
            custom_id=f"insta_menu_{author_id}_{instagram_username}",
        )
        btn_menu.callback = self._cb_menu

        action_row = discord.ui.ActionRow(btn_like, btn_comment, btn_camera, btn_menu)

        # --- LAYOUT ---
        separator_top = discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=True)

        section_header = discord.ui.Section(
            discord.ui.TextDisplay(f"> <@{author_id}>"),
            accessory=discord.ui.Thumbnail(
                media=author_avatar_url,
                description=author_name,
            ),
        )

        separator_mid = discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=False)

        gallery = discord.ui.MediaGallery(
            discord.MediaGalleryItem(media=f"attachment://{filename}")
        )

        separator_pre_btn = discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=False)
        separator_bottom = discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=True)

        container = discord.ui.Container(
            separator_top,
            section_header,
            separator_mid,
            gallery,
            separator_pre_btn,
            action_row,
            separator_bottom,
            accent_color=0x2b2d31,
        )
        self.add_item(container)

    # ----------------------------------------
    # CALLBACK: CURTIR
    # ----------------------------------------
    async def _cb_like(self, interaction: discord.Interaction) -> None:
        msg_id = interaction.message.id
        nova_curtida = interaction.user.id not in self._curtidas_locais

        if nova_curtida:
            self._curtidas_locais.add(interaction.user.id)
        else:
            self._curtidas_locais.discard(interaction.user.id)

        total = len(self._curtidas_locais)

        # Reconstroi a view com o novo total (para actualizar o label do botao)
        nova_view = SocialPostAprovado(
            filename=self.filename,
            author_id=self.author_id,
            author_name=self.author_name,
            author_avatar_url=self.author_avatar_url,
            guild_id=self.guild_id,
            instagram_username=self.instagram_username,
            curtidas=total,
            instagram_url=self.instagram_url,
            bot=self._bot,
        )
        # Transfere o estado de curtidas/comentarios para a nova view
        nova_view._curtidas_locais = self._curtidas_locais
        nova_view._comentarios_locais = self._comentarios_locais

        await interaction.response.edit_message(view=nova_view)

        # Notificar autor por DM apenas se for curtida nova (nao ao remover)
        if nova_curtida and interaction.guild:
            asyncio.create_task(
                _enviar_dm_curtida_insta(
                    autor_id=self.author_id,
                    guild=interaction.guild,
                    quem_curtiu=interaction.user,
                )
            )

    # ----------------------------------------
    # CALLBACK: COMENTAR
    # ----------------------------------------
    async def _cb_comment(self, interaction: discord.Interaction) -> None:
        modal = _ModalComentarioInsta(
            autor_id=self.author_id,
            guild_id=self.guild_id,
            quem_comentou=interaction.user,
            view_ref=self,
        )
        await interaction.response.send_modal(modal)

    # ----------------------------------------
    # CALLBACK: CAMERA / INSTAGRAM
    # ----------------------------------------
    async def _cb_camera(self, interaction: discord.Interaction) -> None:
        modal = _ModalInstagramInsta(view_ref=self, curtidas=len(self._curtidas_locais))
        await interaction.response.send_modal(modal)

    # ----------------------------------------
    # CALLBACK: MENU (so o dono ve)
    # ----------------------------------------
    async def _cb_menu(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "Só o dono desta publicação pode ver este menu.",
                ephemeral=True,
            )
            return

        msg_id = interaction.message.id
        menu_view = _MenuPostInsta(
            curtidas=self._curtidas_locais,
            comentarios=self._comentarios_locais,
        )
        await interaction.response.send_message(view=menu_view, ephemeral=True)


# ---------------------------------------------------------------------------
# DM de notificacao de curtida (Components V2)
# ---------------------------------------------------------------------------


class _NotificacaoCurtidaInsta(discord.ui.LayoutView):
    def __init__(self, quem_curtiu: discord.Member | discord.User) -> None:
        super().__init__(timeout=None)

        separator_top = discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=True)
        section = discord.ui.Section(
            discord.ui.TextDisplay("Nova curtida no seu Instagram"),
            accessory=discord.ui.Thumbnail(
                media=quem_curtiu.display_avatar.url,
                description=quem_curtiu.display_name,
            ),
        )
        texto = discord.ui.TextDisplay(f"<@{quem_curtiu.id}> curtiu a sua publicação.")
        separator_bottom = discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=True)

        container = discord.ui.Container(
            separator_top, section, texto, separator_bottom,
            accent_color=0xffffff,
        )
        self.add_item(container)


async def _enviar_dm_curtida_insta(
    autor_id: int,
    guild: discord.Guild,
    quem_curtiu: discord.Member | discord.User,
) -> None:
    try:
        autor = guild.get_member(autor_id) or await guild.fetch_member(autor_id)
    except (discord.NotFound, discord.HTTPException):
        return
    try:
        dm = await autor.create_dm()
        await dm.send(view=_NotificacaoCurtidaInsta(quem_curtiu))
    except (discord.Forbidden, discord.HTTPException):
        pass


# ---------------------------------------------------------------------------
# DM de notificacao de comentario (Components V2)
# ---------------------------------------------------------------------------


class _NotificacaoComentarioInsta(discord.ui.LayoutView):
    def __init__(self, quem_comentou: discord.Member | discord.User, texto: str) -> None:
        super().__init__(timeout=None)

        separator_top = discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=True)
        section = discord.ui.Section(
            discord.ui.TextDisplay("Novo comentário no seu Instagram"),
            accessory=discord.ui.Thumbnail(
                media=quem_comentou.display_avatar.url,
                description=quem_comentou.display_name,
            ),
        )
        texto_display = discord.ui.TextDisplay(f"<@{quem_comentou.id}> comentou:\n> {texto}")
        separator_bottom = discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=True)

        container = discord.ui.Container(
            separator_top, section, texto_display, separator_bottom,
            accent_color=0x7c3aed,
        )
        self.add_item(container)


async def _enviar_dm_comentario_insta(
    autor_id: int,
    guild: discord.Guild,
    quem_comentou: discord.Member | discord.User,
    texto: str,
) -> None:
    try:
        autor = guild.get_member(autor_id) or await guild.fetch_member(autor_id)
    except (discord.NotFound, discord.HTTPException):
        return
    try:
        dm = await autor.create_dm()
        await dm.send(view=_NotificacaoComentarioInsta(quem_comentou, texto))
    except (discord.Forbidden, discord.HTTPException):
        pass


# ---------------------------------------------------------------------------
# Modal de comentario
# ---------------------------------------------------------------------------


class _ModalComentarioInsta(discord.ui.Modal, title="Escreva seu comentário"):
    comentario = discord.ui.TextInput(
        label="Comentário",
        style=discord.TextStyle.long,
        placeholder="Escreva aqui...",
        required=True,
        max_length=1000,
    )

    def __init__(
        self,
        autor_id: int,
        guild_id: int,
        quem_comentou: discord.Member | discord.User,
        view_ref: SocialPostAprovado,
    ) -> None:
        super().__init__()
        self.autor_id = autor_id
        self.guild_id = guild_id
        self.quem_comentou = quem_comentou
        self._view_ref = view_ref

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)

        self._view_ref._comentarios_locais.append({
            "user_id": self.quem_comentou.id,
            "user_mention": f"<@{self.quem_comentou.id}>",
            "texto": self.comentario.value,
        })

        guild = interaction.guild or (
            interaction.client.get_guild(self.guild_id) if interaction.client else None
        )
        if guild:
            asyncio.create_task(
                _enviar_dm_comentario_insta(
                    autor_id=self.autor_id,
                    guild=guild,
                    quem_comentou=self.quem_comentou,
                    texto=self.comentario.value,
                )
            )


# ---------------------------------------------------------------------------
# Modal de link do Instagram
# ---------------------------------------------------------------------------


class _ModalInstagramInsta(discord.ui.Modal, title="Adicionar Instagram"):
    link = discord.ui.TextInput(
        label="Link do Instagram",
        style=discord.TextStyle.short,
        placeholder="https://www.instagram.com/seuperfil",
        required=True,
        max_length=200,
    )

    def __init__(self, view_ref: SocialPostAprovado, curtidas: int) -> None:
        super().__init__()
        self._view_ref = view_ref
        self._curtidas = curtidas

    async def on_submit(self, interaction: discord.Interaction) -> None:
        url = self.link.value.strip()
        if not url.startswith("http://") and not url.startswith("https://"):
            url = "https://" + url

        nova_view = SocialPostAprovado(
            filename=self._view_ref.filename,
            author_id=self._view_ref.author_id,
            author_name=self._view_ref.author_name,
            author_avatar_url=self._view_ref.author_avatar_url,
            guild_id=self._view_ref.guild_id,
            instagram_username=self._view_ref.instagram_username,
            curtidas=self._curtidas,
            instagram_url=url,
            bot=self._view_ref._bot,
        )
        nova_view._curtidas_locais = self._view_ref._curtidas_locais
        nova_view._comentarios_locais = self._view_ref._comentarios_locais
        await interaction.response.edit_message(view=nova_view)


# ---------------------------------------------------------------------------
# Menu ephemeral (Components V2)
# ---------------------------------------------------------------------------


class _MenuPostInsta(discord.ui.LayoutView):
    def __init__(
        self,
        curtidas: set[int],
        comentarios: list[dict],
    ) -> None:
        super().__init__(timeout=60)

        n_curtidas = len(curtidas)
        n_comentarios = len(comentarios)

        separator_top = discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=True)

        titulo_curtidas = discord.ui.TextDisplay(
            f"<:8cw:1516194322104455219> **Curtidas ({n_curtidas})**"
        )

        if curtidas:
            mencoes = "\n".join(f"<@{uid}>" for uid in curtidas)
            texto_curtidas = discord.ui.TextDisplay(mencoes)
        else:
            texto_curtidas = discord.ui.TextDisplay("Nenhuma curtida ainda.")

        separator_mid = discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=True)

        titulo_comentarios = discord.ui.TextDisplay(
            f"<:8msg:1516194359568240760> **Comentários ({n_comentarios})**"
        )

        separator_bottom = discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=True)

        filhos = [
            separator_top,
            titulo_curtidas,
            texto_curtidas,
            separator_mid,
            titulo_comentarios,
        ]

        for i, c in enumerate(comentarios):
            if i > 0:
                filhos.append(
                    discord.ui.Separator(spacing=discord.SeparatorSpacing.small, visible=False)
                )
            filhos.append(discord.ui.TextDisplay(c["user_mention"]))
            filhos.append(discord.ui.TextDisplay(c["texto"]))

        if not comentarios:
            filhos.append(discord.ui.TextDisplay("Nenhum comentário ainda."))

        filhos.append(separator_bottom)

        container = discord.ui.Container(*filhos, accent_color=0x2b2d31)
        self.add_item(container)


# ---------------------------------------------------------------------------
# Embeds
# ---------------------------------------------------------------------------


def _build_main_embed(guild: discord.Guild) -> discord.Embed:
    embed = discord.Embed(
        title=TITLE,
        description=DESCRIPTION,
        color=0xFFFFFF,
    )
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.set_footer(
        text=f"{guild.name} \u2022 {discord.utils.utcnow().strftime('%d/%m/%Y')}"
    )
    return embed


def _build_lista_instagrams_embed(guild: discord.Guild, bot: Any) -> discord.Embed:
    """Embed do painel Gerenciar Instagram — lista de instagrams."""
    cfg = _cfg(bot, guild.id)
    instagrams: list[dict] = cfg.get("instagrams", [])
    max_slots: int = cfg.get("max_slots", 5)
    slots_restantes = max(0, max_slots - len(instagrams))

    embed = discord.Embed(
        title=f"{guild.name} \u2014 Gerenciar Instagram",
        description=(
            "Selecione um Instagram no menu abaixo para acessar suas configuracoes.\n"
            "Voce pode editar canais, cargos e muito mais."
        ),
        color=0xFFFFFF,
    )
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )
    embed.add_field(name="Instagrams configurados", value=str(len(instagrams)), inline=True)
    embed.add_field(name="Slots disponiveis", value=f"{slots_restantes} restante(s)", inline=True)

    if instagrams:
        linhas = []
        for entry in instagrams:
            ch = guild.get_channel(entry.get("channel_id", 0))
            ch_mention = ch.mention if ch else f"<#{entry.get('channel_id', '?')}>"
            linhas.append(f"**@{entry['username']}** \u2014 {ch_mention}")
        embed.add_field(name="Instagrams", value="\n".join(linhas), inline=False)

    embed.set_footer(
        text=f"{guild.name} \u2022 Selecione um Instagram para continuar \u2022 Hoje"
    )
    return embed


def _build_instagram_detail_embed(guild: discord.Guild, bot: Any, idx: int) -> discord.Embed:
    """Embed de detalhe de um Instagram especifico."""
    cfg = _cfg(bot, guild.id)
    instagrams: list[dict] = cfg.get("instagrams", [])
    entry = instagrams[idx]

    username = entry.get("username", "?")
    channel_id = entry.get("channel_id")
    ficha_channel_id = entry.get("ficha_channel_id")
    log_channel_id = cfg.get("log_channel_id")
    cargo_ids: list[int] = entry.get("cargo_ids", [])
    bloquear = entry.get("bloquear_msgs", False)

    ch_canal = guild.get_channel(channel_id) if channel_id else None
    ch_ficha = guild.get_channel(ficha_channel_id) if ficha_channel_id else None
    ch_logs = guild.get_channel(log_channel_id) if log_channel_id else None

    cargos_str = (
        " ".join(f"<@&{rid}>" for rid in cargo_ids) if cargo_ids else "N/A"
    )

    embed = discord.Embed(
        title=f"{guild.name} \u2014 Gerenciando Instagram",
        color=0xFFFFFF,
    )
    embed.set_author(
        name=guild.name,
        icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
    )

    embed.add_field(name="\u200b", value=f"**@{username}**", inline=False)

    info_lines = [
        f"Canal Instagram: {ch_canal.mention if ch_canal else 'N/A'}",
        f"Canal Ficha: {ch_ficha.mention if ch_ficha else 'N/A'}",
        f"Canal Logs (global): {ch_logs.mention if ch_logs else 'N/A'}",
        f"Cargos Responsaveis: {cargos_str}",
    ]
    embed.add_field(name="Informacoes", value="\n".join(info_lines), inline=False)

    config_lines = [
        f"Bloquear mensagens: {'sim' if bloquear else 'nao'}",
    ]
    embed.add_field(name="Configuracoes", value="\n".join(config_lines), inline=False)

    obs_lines = [
        "Canal Ficha: canal onde as fotos vao ser enviadas para revisao para serem aprovadas.",
        "Cargos Responsaveis: cargos que poderao visualizar e revisar as fotos em tempo real podendo aceitar ou negar.",
        "Bloquear Mensagens: o bot so aceita foto ou video; qualquer outra coisa e apagada automaticamente.",
    ]
    embed.add_field(name="Observacoes", value="\n".join(obs_lines), inline=False)

    embed.set_footer(
        text=f"{guild.name} \u2022 Hoje"
    )
    return embed


# ---------------------------------------------------------------------------
# Panel builder  (chamado pelo hub)
# ---------------------------------------------------------------------------


async def build_panel(
    guild: discord.Guild,
    bot: Any,
    config: Any,
    owner_id: int | None = None,
) -> discord.Embed:
    return _build_main_embed(guild)


# ---------------------------------------------------------------------------
# Sub-painel: Configurar Canais
# ---------------------------------------------------------------------------


class _ChannelSelectLogs(discord.ui.ChannelSelect):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, idx: int) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.idx = idx
        super().__init__(
            placeholder="Canal de Logs (global — todos os instagrams)",
            channel_types=[discord.ChannelType.text],
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        ch = self.values[0]
        cfg = _cfg(self.bot, interaction.guild.id)
        cfg["log_channel_id"] = ch.id
        _save(self.bot)
        await interaction.response.send_message(
            f"Canal de Logs definido: {ch.mention}", ephemeral=True
        )


class _ChannelSelectFicha(discord.ui.ChannelSelect):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, idx: int) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.idx = idx
        super().__init__(
            placeholder="Canal de Ficha (somente este instagram)",
            channel_types=[discord.ChannelType.text],
            row=2,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        ch = self.values[0]
        cfg = _cfg(self.bot, interaction.guild.id)
        instagrams: list[dict] = cfg.get("instagrams", [])
        if 0 <= self.idx < len(instagrams):
            instagrams[self.idx]["ficha_channel_id"] = ch.id
            _save(self.bot)
        await interaction.response.send_message(
            f"Canal de Ficha definido: {ch.mention}", ephemeral=True
        )


class _ConfigurarCanaisView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, idx: int, guild: discord.Guild) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.idx = idx
        self.add_item(_ChannelSelectLogs(bot, owner_id, module_slug, idx))
        self.add_item(_ChannelSelectFicha(bot, owner_id, module_slug, idx))

    async def _perm_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    def _build_embed(self, guild: discord.Guild) -> discord.Embed:
        embed = discord.Embed(
            title=f"{guild.name} \u2014 Configurar Canais",
            description=(
                "Configure os canais utilizados por este Instagram.\n"
                "Selecione nos menus abaixo e as alteracoes sao salvas automaticamente."
            ),
            color=0xFFFFFF,
        )
        embed.set_author(
            name=guild.name,
            icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
        )
        embed.add_field(
            name="Canal de Logs",
            value=(
                "Canal **global**, compartilhado por todos os instagrams do servidor.\n"
                "Apos a decisao do staff (aprovar ou reprovar), o resumo chega aqui."
            ),
            inline=False,
        )
        embed.add_field(
            name="Canal de Ficha",
            value=(
                "Canal **exclusivo** deste Instagram.\n"
                "Apos o utilizador enviar a foto, ela vai para este canal para o "
                "staff rever e tomar a decisao de aprovacao ou reprovacao."
            ),
            inline=False,
        )
        embed.set_footer(
            text=f"{guild.name} \u2022 Selecione os canais nos menus abaixo \u2022 As alteracoes sao salvas em tempo real \u2022 Hoje"
        )
        return embed

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=3)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        embed = _build_instagram_detail_embed(interaction.guild, self.bot, self.idx)
        view = _InstagramDetailView(self.bot, self.owner_id, self.module_slug, self.idx)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Inicio", style=discord.ButtonStyle.secondary, row=3)
    async def btn_inicio(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        from bot.utils.panels import build_hub_panel, HubView
        embed = await build_hub_panel(interaction.guild, self.bot, owner_id=self.owner_id)
        view = HubView(self.bot, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)


# ---------------------------------------------------------------------------
# Sub-painel: Cargos Responsaveis
# ---------------------------------------------------------------------------


class _RoleSelectCargos(discord.ui.RoleSelect):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, idx: int) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.idx = idx
        super().__init__(
            placeholder="Selecione os cargos responsaveis",
            min_values=1,
            max_values=10,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        cfg = _cfg(self.bot, interaction.guild.id)
        instagrams: list[dict] = cfg.get("instagrams", [])
        if not (0 <= self.idx < len(instagrams)):
            await interaction.response.defer()
            return

        cargo_ids: list[int] = instagrams[self.idx].setdefault("cargo_ids", [])
        adicionados = []
        removidos = []
        for role in self.values:
            if role.id in cargo_ids:
                cargo_ids.remove(role.id)
                removidos.append(role.name)
            else:
                cargo_ids.append(role.id)
                adicionados.append(role.name)
        _save(self.bot)

        partes = []
        if adicionados:
            partes.append(f"Adicionados: {', '.join(adicionados)}")
        if removidos:
            partes.append(f"Removidos: {', '.join(removidos)}")
        await interaction.response.send_message("\n".join(partes) or "Sem alteracoes.", ephemeral=True)


class _CargosResponsaveisView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, idx: int, guild: discord.Guild) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.idx = idx
        self.add_item(_RoleSelectCargos(bot, owner_id, module_slug, idx))

    async def _perm_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    def _build_embed(self, guild: discord.Guild) -> discord.Embed:
        embed = discord.Embed(
            title=f"{guild.name} \u2014 Cargos Responsaveis",
            description=(
                "Selecione os cargos que poderao revisar e aprovar as fotos.\n"
                "Selecionar um cargo que ja esta na lista ira remove-lo."
            ),
            color=0xFFFFFF,
        )
        embed.set_author(
            name=guild.name,
            icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
        )
        embed.add_field(
            name="Como funciona",
            value=(
                "Esses cargos poderao acompanhar as fotos em tempo real, visualizar "
                "as imagens enquanto o utilizador envia e tambem agir nas etapas de aprovacao.\n"
                "Dependendo da configuracao, esses cargos podem aprovar ou recusar "
                "diretamente o envio, ou apenas acompanhar o fluxo.\n"
                "O sistema respeita essa hierarquia para que so quem foi autorizado "
                "tenha acesso ao conteudo em andamento."
            ),
            inline=False,
        )
        embed.set_footer(
            text=f"{guild.name} \u2022 Selecione os cargos no menu abaixo \u2022 As alteracoes sao salvas em tempo real \u2022 Hoje"
        )
        return embed

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=2)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        embed = _build_instagram_detail_embed(interaction.guild, self.bot, self.idx)
        view = _InstagramDetailView(self.bot, self.owner_id, self.module_slug, self.idx)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Inicio", style=discord.ButtonStyle.secondary, row=2)
    async def btn_inicio(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        from bot.utils.panels import build_hub_panel, HubView
        embed = await build_hub_panel(interaction.guild, self.bot, owner_id=self.owner_id)
        view = HubView(self.bot, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)


# ---------------------------------------------------------------------------
# Sub-painel: Bloquear Mensagens
# ---------------------------------------------------------------------------


class _BloquearMensagensView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, idx: int) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.idx = idx

    async def _perm_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    def _get_estado(self, guild_id: int) -> bool:
        cfg = _cfg(self.bot, guild_id)
        instagrams: list[dict] = cfg.get("instagrams", [])
        if 0 <= self.idx < len(instagrams):
            return instagrams[self.idx].get("bloquear_msgs", False)
        return False

    def _build_embed(self, guild: discord.Guild) -> discord.Embed:
        estado = self._get_estado(guild.id)
        embed = discord.Embed(
            title=f"{guild.name} \u2014 Bloquear Mensagens",
            description=(
                "Quando ativado, o bot so aceita fotos e videos neste canal.\n"
                "Qualquer outra mensagem (texto, ficheiros, links) sera apagada automaticamente."
            ),
            color=0xFFFFFF,
        )
        embed.set_author(
            name=guild.name,
            icon_url=guild.icon.url if guild.icon else discord.Embed.Empty,
        )
        embed.add_field(
            name="Estado atual",
            value="Ativado" if estado else "Desativado",
            inline=False,
        )
        embed.set_footer(text=f"{guild.name} \u2022 Hoje")
        return embed

    @discord.ui.button(label="Ativar / Desativar", style=discord.ButtonStyle.primary, row=0)
    async def btn_toggle(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        cfg = _cfg(self.bot, interaction.guild.id)
        instagrams: list[dict] = cfg.get("instagrams", [])
        if 0 <= self.idx < len(instagrams):
            atual = instagrams[self.idx].get("bloquear_msgs", False)
            instagrams[self.idx]["bloquear_msgs"] = not atual
            _save(self.bot)
        embed = self._build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=1)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        embed = _build_instagram_detail_embed(interaction.guild, self.bot, self.idx)
        view = _InstagramDetailView(self.bot, self.owner_id, self.module_slug, self.idx)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Inicio", style=discord.ButtonStyle.secondary, row=1)
    async def btn_inicio(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        from bot.utils.panels import build_hub_panel, HubView
        embed = await build_hub_panel(interaction.guild, self.bot, owner_id=self.owner_id)
        view = HubView(self.bot, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)


# ---------------------------------------------------------------------------
# Painel de detalhe de um Instagram especifico
# ---------------------------------------------------------------------------


class _InstagramDetailView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, idx: int) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.idx = idx

    async def _perm_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Cargos Responsaveis", style=discord.ButtonStyle.primary, row=0)
    async def btn_cargos(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        view = _CargosResponsaveisView(self.bot, self.owner_id, self.module_slug, self.idx, interaction.guild)
        embed = view._build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Configurar Canais", style=discord.ButtonStyle.primary, row=0)
    async def btn_canais(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        view = _ConfigurarCanaisView(self.bot, self.owner_id, self.module_slug, self.idx, interaction.guild)
        embed = view._build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Bloquear Mensagens", style=discord.ButtonStyle.primary, row=0)
    async def btn_bloquear(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        view = _BloquearMensagensView(self.bot, self.owner_id, self.module_slug, self.idx)
        embed = view._build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Remover Instagram", style=discord.ButtonStyle.danger, row=1)
    async def btn_remover(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        cfg = _cfg(self.bot, interaction.guild.id)
        instagrams: list[dict] = cfg.get("instagrams", [])
        if 0 <= self.idx < len(instagrams):
            removed = instagrams.pop(self.idx)
            _save(self.bot)
            await interaction.response.send_message(
                f"Instagram **@{removed['username']}** removido.", ephemeral=True
            )
        embed = _build_lista_instagrams_embed(interaction.guild, self.bot)
        view = _GerenciarInstagramView(self.bot, self.owner_id, self.module_slug, interaction.guild)
        await interaction.edit_original_response(embed=embed, view=view)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=2)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        embed = _build_lista_instagrams_embed(interaction.guild, self.bot)
        view = _GerenciarInstagramView(self.bot, self.owner_id, self.module_slug, interaction.guild)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Inicio", style=discord.ButtonStyle.secondary, row=2)
    async def btn_inicio(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        from bot.utils.panels import build_hub_panel, HubView
        embed = await build_hub_panel(interaction.guild, self.bot, owner_id=self.owner_id)
        view = HubView(self.bot, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)


# ---------------------------------------------------------------------------
# Painel Gerenciar Instagram — lista com dropdown
# ---------------------------------------------------------------------------


class _InstagramSelect(discord.ui.Select):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, instagrams: list[dict], guild: discord.Guild) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug
        self.instagrams = instagrams
        self.guild = guild

        if instagrams:
            options = []
            for i, entry in enumerate(instagrams):
                ch = guild.get_channel(entry.get("channel_id", 0))
                ch_name = ch.name if ch else str(entry.get("channel_id", "?"))
                options.append(
                    discord.SelectOption(
                        label=f"@{entry['username']}",
                        description=f"#{ch_name}",
                        value=str(i),
                    )
                )
        else:
            options = [discord.SelectOption(label="Nenhum Instagram configurado", value="none")]

        super().__init__(
            placeholder="Selecione o Instagram para gerenciar",
            options=options,
            disabled=not bool(instagrams),
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        if self.values[0] == "none":
            await interaction.response.defer()
            return
        idx = int(self.values[0])
        embed = _build_instagram_detail_embed(interaction.guild, self.bot, idx)
        view = _InstagramDetailView(self.bot, self.owner_id, self.module_slug, idx)
        await interaction.response.edit_message(embed=embed, view=view)


class _GerenciarInstagramView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str, guild: discord.Guild) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug

        cfg = _cfg(bot, guild.id)
        instagrams: list[dict] = cfg.get("instagrams", [])
        self.add_item(_InstagramSelect(bot, owner_id, module_slug, instagrams, guild))

    async def _perm_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary, row=2)
    async def btn_voltar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        embed = _build_main_embed(interaction.guild)
        view = ConfigView(self.bot, self.owner_id, self.module_slug)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Inicio", style=discord.ButtonStyle.secondary, row=2)
    async def btn_inicio(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        from bot.utils.panels import build_hub_panel, HubView
        embed = await build_hub_panel(interaction.guild, self.bot, owner_id=self.owner_id)
        view = HubView(self.bot, self.owner_id)
        await interaction.response.edit_message(embed=embed, view=view)


# ---------------------------------------------------------------------------
# Fluxo Criar Instagram (conversa no chat)
# ---------------------------------------------------------------------------


class _CancelarView(discord.ui.View):
    def __init__(self, bot: Any, owner_id: int, module_slug: str) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.module_slug = module_slug

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.danger, row=0)
    async def btn_cancelar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return
        embed = _build_main_embed(interaction.guild)
        view = ConfigView(self.bot, self.owner_id, self.module_slug)
        await interaction.response.edit_message(embed=embed, view=view)


async def _run_criar_flow(
    bot: Any,
    interaction: discord.Interaction,
    owner_id: int,
    module_slug: str,
) -> None:
    guild = interaction.guild
    channel = interaction.channel

    def is_owner(m: discord.Message) -> bool:
        return m.author.id == owner_id and m.channel.id == channel.id

    # Passo 1: canal
    embed_step1 = discord.Embed(
        title="Criar Instagram — Passo 1/2",
        description=(
            "Em que canal queres criar o Instagram?\n"
            "Menciona o canal ou envia o ID no chat."
        ),
        color=0xFFFFFF,
    )
    view_cancelar = _CancelarView(bot, owner_id, module_slug)
    await interaction.response.edit_message(embed=embed_step1, view=view_cancelar)

    try:
        msg_canal = await bot.wait_for("message", check=is_owner, timeout=60.0)
    except asyncio.TimeoutError:
        await interaction.edit_original_response(
            embed=discord.Embed(title="Tempo esgotado", description="Fluxo cancelado por inatividade.", color=0xFFFFFF),
            view=ConfigView(bot, owner_id, module_slug),
        )
        return

    try:
        await msg_canal.delete()
    except Exception:
        pass

    target_channel = _parse_channel(guild, msg_canal.content)
    if not target_channel:
        await interaction.edit_original_response(
            embed=discord.Embed(title="Canal invalido", description="Nao consegui encontrar esse canal. Tenta novamente.", color=0xFFFFFF),
            view=ConfigView(bot, owner_id, module_slug),
        )
        return

    # Passo 2: nome do Instagram
    embed_step2 = discord.Embed(
        title="Criar Instagram — Passo 2/2",
        description=(
            f"Canal definido: {target_channel.mention}\n\n"
            "Agora envia o nome do Instagram (sem o @)."
        ),
        color=0xFFFFFF,
    )
    await interaction.edit_original_response(embed=embed_step2, view=view_cancelar)

    try:
        msg_nome = await bot.wait_for("message", check=is_owner, timeout=60.0)
    except asyncio.TimeoutError:
        await interaction.edit_original_response(
            embed=discord.Embed(title="Tempo esgotado", description="Fluxo cancelado por inatividade.", color=0xFFFFFF),
            view=ConfigView(bot, owner_id, module_slug),
        )
        return

    try:
        await msg_nome.delete()
    except Exception:
        pass

    username = msg_nome.content.strip().lstrip("@")
    if not username:
        await interaction.edit_original_response(
            embed=discord.Embed(title="Nome invalido", description="O nome do Instagram nao pode estar vazio.", color=0xFFFFFF),
            view=ConfigView(bot, owner_id, module_slug),
        )
        return

    # Guardar
    cfg = _cfg(bot, guild.id)
    instagrams: list[dict] = cfg.setdefault("instagrams", [])
    instagrams.append({
        "channel_id": target_channel.id,
        "username": username,
        "ficha_channel_id": None,
        "cargo_ids": [],
        "bloquear_msgs": False,
    })
    _save(bot)

    embed_ok = discord.Embed(
        title="Instagram criado",
        description=(
            f"**@{username}** foi configurado com sucesso.\n"
            f"Canal: {target_channel.mention}\n\n"
            "Usa **Gerenciar Instagram** para configurar o canal de ficha, cargos e mais."
        ),
        color=0xFFFFFF,
    )
    await interaction.edit_original_response(embed=embed_ok, view=ConfigView(bot, owner_id, module_slug))


# ---------------------------------------------------------------------------
# Config view  (painel principal do modulo)
# ---------------------------------------------------------------------------


class ConfigView(SectionConfigView):
    def __init__(self, bot: Any, owner_id: int, module_slug: str) -> None:
        super().__init__(
            bot,
            owner_id,
            module_slug,
            section=SECTION,
            title=TITLE,
            description=DESCRIPTION,
            defaults=DEFAULTS,
        )

    async def _perm_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Gerenciar Instagram", style=discord.ButtonStyle.primary, row=1)
    async def btn_gerenciar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        embed = _build_lista_instagrams_embed(interaction.guild, self.bot)
        view = _GerenciarInstagramView(self.bot, self.owner_id, self.module_slug, interaction.guild)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Criar Instagram", style=discord.ButtonStyle.primary, row=1)
    async def btn_criar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._perm_check(interaction):
            return
        asyncio.create_task(
            _run_criar_flow(self.bot, interaction, self.owner_id, self.module_slug)
        )


# ---------------------------------------------------------------------------
# Listener Cog — bloquear mensagens + reencaminhar fotos para ficha
# ---------------------------------------------------------------------------


class SistemaDeInstagramListener(commands.Cog):
    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return

        cfg = _cfg(self.bot, message.guild.id)
        instagrams: list[dict] = cfg.get("instagrams", [])

        for entry in instagrams:
            if message.channel.id != entry.get("channel_id"):
                continue

            bloquear = entry.get("bloquear_msgs", False)
            ficha_channel_id = entry.get("ficha_channel_id")
            username = entry.get("username", "?")

            # Verificar se tem anexos validos (foto ou video)
            tem_media = any(_is_media(a) for a in message.attachments)

            if not tem_media:
                # Nao e foto/video — apagar se bloquear estiver ativo
                if bloquear:
                    try:
                        await message.delete()
                    except Exception:
                        pass
                return

            # E media valida — fazer download antes de apagar
            ficha_ch = message.guild.get_channel(ficha_channel_id) if ficha_channel_id else None
            autor = message.author
            media_attachments = [a for a in message.attachments if _is_media(a)]

            # Download dos bytes de cada imagem enquanto a mensagem ainda existe
            media_files: list[tuple[bytes, str]] = []  # (bytes, filename)
            for a in media_attachments:
                try:
                    data = await a.read()
                    media_files.append((data, a.filename))
                except Exception:
                    pass

            try:
                await message.delete()
            except Exception:
                pass

            # Enviar DM de confirmacao ao autor
            asyncio.create_task(_enviar_dm_post_enviado(autor))

            if not ficha_ch or not media_files:
                return

            cargo_ids: list[int] = entry.get("cargo_ids", [])
            mencoes = " ".join(f"<@&{rid}>" for rid in cargo_ids) if cargo_ids else ""

            for i, (data, filename) in enumerate(media_files):
                file = discord.File(io.BytesIO(data), filename=filename)

                embed_ficha = discord.Embed(
                    title=f"Nova foto — @{username}",
                    color=0xFFFFFF,
                )
                embed_ficha.set_author(
                    name=str(autor),
                    icon_url=autor.display_avatar.url,
                )
                embed_ficha.description = (
                    f"Enviada por {autor.mention} (`{autor}`)\n"
                    f"Canal de origem: <#{entry.get('channel_id')}>"
                )
                embed_ficha.set_image(url=f"attachment://{filename}")
                embed_ficha.set_thumbnail(url=autor.display_avatar.url)
                embed_ficha.set_footer(text=f"Instagram: @{username} \u2022 Hoje")

                if i == 0:
                    view_revisao = _RevisaoView(
                        self.bot,
                        autor_id=autor.id,
                        autor_name=autor.display_name,
                        autor_avatar_url=str(autor.display_avatar.url),
                        channel_origin_id=entry.get("channel_id"),
                        username=username,
                        media_files=media_files,
                    )
                    await ficha_ch.send(
                        content=mencoes or None,
                        embed=embed_ficha,
                        file=file,
                        view=view_revisao,
                    )
                else:
                    await ficha_ch.send(embed=embed_ficha, file=file)

            break


# ---------------------------------------------------------------------------
# View de revisao no canal de ficha
# ---------------------------------------------------------------------------


class _RevisaoView(discord.ui.View):
    """Botoes Aprovar / Reprovar no canal de ficha para os cargos responsaveis."""

    def __init__(
        self,
        bot: Any,
        autor_id: int,
        autor_name: str,
        autor_avatar_url: str,
        channel_origin_id: int,
        username: str,
        media_files: list[tuple[bytes, str]],  # (bytes, filename)
    ) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.autor_id = autor_id
        self.autor_name = autor_name
        self.autor_avatar_url = autor_avatar_url
        self.channel_origin_id = channel_origin_id
        self.username = username
        self.media_files = media_files

    async def _has_permission(self, interaction: discord.Interaction, entry: dict) -> bool:
        cargo_ids: list[int] = entry.get("cargo_ids", [])
        if not cargo_ids:
            return interaction.user.guild_permissions.manage_messages
        member_role_ids = {r.id for r in interaction.user.roles}
        return bool(member_role_ids & set(cargo_ids))

    def _find_entry(self, guild: discord.Guild) -> dict | None:
        cfg = _cfg(self.bot, guild.id)
        for entry in cfg.get("instagrams", []):
            if entry.get("channel_id") == self.channel_origin_id:
                return entry
        return None

    @discord.ui.button(label="Aprovar", style=discord.ButtonStyle.success, row=0)
    async def btn_aprovar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        entry = self._find_entry(interaction.guild)
        if not entry or not await self._has_permission(interaction, entry):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        # Desativar botoes imediatamente
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(view=self)

        origin_ch = interaction.guild.get_channel(self.channel_origin_id)

        # ----------------------------------------------------------------
        # Publicar cada ficheiro no canal de Instagram usando SocialPostAprovado
        # (Components V2 — identico ao bot social do arquivo 2)
        # ----------------------------------------------------------------
        if origin_ch and self.media_files:
            for data, filename in self.media_files:
                # Determina os bytes e nome do ficheiro a enviar.
                # Para imagens podemos manter o ficheiro original; o layout
                # ja apresenta a imagem completa dentro do MediaGallery.
                send_data = data
                send_filename = filename

                discord_file = discord.File(io.BytesIO(send_data), filename=send_filename)

                post_view = SocialPostAprovado(
                    filename=send_filename,
                    author_id=self.autor_id,
                    author_name=self.autor_name,
                    author_avatar_url=self.autor_avatar_url,
                    guild_id=interaction.guild.id,
                    instagram_username=self.username,
                    curtidas=0,
                    instagram_url=None,
                    bot=self.bot,
                )

                await origin_ch.send(file=discord_file, view=post_view)

        # Log global
        cfg = _cfg(self.bot, interaction.guild.id)
        log_ch_id = cfg.get("log_channel_id")
        autor_mention = f"<@{self.autor_id}>"
        if log_ch_id:
            log_ch = interaction.guild.get_channel(log_ch_id)
            if log_ch:
                embed_log = discord.Embed(
                    title="Foto Aprovada",
                    description=(
                        f"Instagram: @{self.username}\n"
                        f"Autor: {autor_mention}\n"
                        f"Aprovado por: {interaction.user.mention}"
                    ),
                    color=0xFFFFFF,
                )
                await log_ch.send(embed=embed_log)

        await interaction.followup.send("Foto aprovada e enviada para o canal.", ephemeral=True)

    @discord.ui.button(label="Reprovar", style=discord.ButtonStyle.danger, row=0)
    async def btn_reprovar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        entry = self._find_entry(interaction.guild)
        if not entry or not await self._has_permission(interaction, entry):
            await interaction.response.send_message("Sem permissao.", ephemeral=True)
            return

        # Desativar botoes imediatamente
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(view=self)

        autor = interaction.guild.get_member(self.autor_id)
        autor_mention = autor.mention if autor else f"<@{self.autor_id}>"

        # Notificar o autor por DM
        if autor:
            try:
                await autor.send(
                    f"A tua foto para **@{self.username}** foi reprovada pelo staff."
                )
            except Exception:
                pass

        # Log global
        cfg = _cfg(self.bot, interaction.guild.id)
        log_ch_id = cfg.get("log_channel_id")
        if log_ch_id:
            log_ch = interaction.guild.get_channel(log_ch_id)
            if log_ch:
                embed_log = discord.Embed(
                    title="Foto Reprovada",
                    description=(
                        f"Instagram: @{self.username}\n"
                        f"Autor: {autor_mention}\n"
                        f"Reprovado por: {interaction.user.mention}"
                    ),
                    color=0xFFFFFF,
                )
                await log_ch.send(embed=embed_log)

        await interaction.followup.send("Foto reprovada. O autor foi notificado.", ephemeral=True)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------


async def setup(bot: Any) -> None:
    await bot.add_cog(SistemaDeInstagramListener(bot))